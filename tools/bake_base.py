"""Bake a hand-made glTF scene into a heightfield the simulator can use.

The simulator only needs ground height under the drone and where objects may be placed.
This script reads the scene's terrain meshes (ground / cliff / cave pieces; plants are
skipped, so they stay pass-through as before), rasterises their triangles top-down onto
a 1 m grid and keeps the highest surface per cell. Cells the scene doesn't cover become
a high rim so the drone can't leave the map. Cells whose top surface is a ground piece
and nearly flat are marked as the "floor", where objects and the start may go.

    python tools/bake_base.py godot/assets/worlds/alien_cave unknownworlds/bases/alien_cave.json
"""
from __future__ import annotations

import base64
import json
import math
import re
import sys
from pathlib import Path

import numpy as np

TERRAIN = re.compile(r"^(ground|cliff|cave)", re.I)
FLOOR = re.compile(r"^ground", re.I)
COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _node_matrix(n: dict) -> np.ndarray:
    if "matrix" in n:
        return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(n.get("translation", [0, 0, 0]), dtype=np.float64)
    x, y, z, w = n.get("rotation", [0, 0, 0, 1])
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    s = np.array(n.get("scale", [1, 1, 1]), dtype=np.float64)
    m = np.eye(4)
    m[:3, :3] = r * s
    m[:3, 3] = t
    return m


def load_triangles(scene_dir: Path):
    """Yield (top-level piece name, Nx3x3 world-space triangles) for every mesh."""
    g = json.loads((scene_dir / "scene.gltf").read_text(encoding="utf-8"))
    bufs = []
    for b in g["buffers"]:
        uri = b["uri"]
        bufs.append(base64.b64decode(uri.split(",", 1)[1]) if uri.startswith("data:")
                    else (scene_dir / uri).read_bytes())

    def accessor(i):
        a = g["accessors"][i]
        v = g["bufferViews"][a["bufferView"]]
        dt = np.dtype(COMP[a["componentType"]])
        n = NCOMP[a["type"]]
        off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = v.get("byteStride", 0)
        raw = bufs[v["buffer"]]
        if stride and stride != dt.itemsize * n:
            arr = np.ndarray((a["count"], n), dtype=dt, buffer=raw, offset=off, strides=(stride, dt.itemsize))
        else:
            arr = np.frombuffer(raw, dtype=dt, count=a["count"] * n, offset=off).reshape(a["count"], n)
        return arr.astype(np.float64) if n > 1 else arr.reshape(-1)

    def walk(i, parent, piece):
        n = g["nodes"][i]
        m = parent @ _node_matrix(n)
        name = n.get("name", "")
        if piece is None and TERRAIN.match(name or "") or piece is None and re.match(r"^(plant|tree|bush|crystal)", name or "", re.I):
            piece = name
        if "mesh" in n:
            for p in g["meshes"][n["mesh"]]["primitives"]:
                if p.get("mode", 4) != 4:
                    continue
                pos = accessor(p["attributes"]["POSITION"])
                pos = (np.c_[pos, np.ones(len(pos))] @ m.T)[:, :3]
                idx = accessor(p["indices"]) if "indices" in p else np.arange(len(pos))
                yield piece or name, pos[idx.reshape(-1, 3)]
        for c in n.get("children", []):
            yield from walk(c, m, piece)

    for r in g["scenes"][g.get("scene", 0)]["nodes"]:
        yield from walk(r, np.eye(4), None)


def bake(scene_dir: Path, cell: float = 1.0, pad: float = 2.0, rim_extra: float = 6.0) -> dict:
    pieces = [(name, tris) for name, tris in load_triangles(scene_dir) if TERRAIN.match(name or "")]
    allv = np.concatenate([t.reshape(-1, 3) for _, t in pieces])
    lo, hi = allv.min(0), allv.max(0)
    size = math.ceil(max(hi[0] - lo[0], hi[2] - lo[2]) + 2 * pad)
    res = int(size / cell) + 1
    # scene point p maps to world (p.x + ox, p.y + oy, p.z + oz); world x,z in [0, size]
    ox = -(lo[0] + hi[0]) / 2 + size / 2
    oz = -(lo[2] + hi[2]) / 2 + size / 2
    top = np.full((res, res), -np.inf)
    floor = np.zeros((res, res), dtype=bool)
    gx = np.arange(res) * cell
    for name, tris in pieces:
        is_floor = bool(FLOOR.match(name))
        for tri in tris:
            x = tri[:, 0] + ox
            z = tri[:, 2] + oz
            y = tri[:, 1]
            i0, i1 = max(int(math.ceil(x.min() / cell)), 0), min(int(math.floor(x.max() / cell)), res - 1)
            j0, j1 = max(int(math.ceil(z.min() / cell)), 0), min(int(math.floor(z.max() / cell)), res - 1)
            if i0 > i1 or j0 > j1:
                continue
            d = (z[1] - z[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (z[0] - z[2])
            if abs(d) < 1e-9:
                continue
            px, pz = np.meshgrid(gx[i0:i1 + 1], gx[j0:j1 + 1])
            a = ((z[1] - z[2]) * (px - x[2]) + (x[2] - x[1]) * (pz - z[2])) / d
            b = ((z[2] - z[0]) * (px - x[2]) + (x[0] - x[2]) * (pz - z[2])) / d
            c = 1 - a - b
            inside = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
            if not inside.any():
                continue
            h = a * y[0] + b * y[1] + c * y[2]
            sub = top[j0:j1 + 1, i0:i1 + 1]
            better = inside & (h > sub)
            sub[better] = h[better]
            floor[j0:j1 + 1, i0:i1 + 1][better] = is_floor
    covered = np.isfinite(top)
    rim = top[covered].max() + rim_extra
    top[~covered] = rim
    oy = -float(np.median(top[floor])) if floor.any() else 0.0
    top += oy
    # walkable floor: ground on top and gentle slope
    gy, gx2 = np.gradient(top, cell)
    slope = np.hypot(gx2, gy)
    floor &= slope < 0.35
    return {
        "name": scene_dir.name, "size": float(size), "res": res,
        "offset": [round(float(ox), 4), round(float(oy), 4), round(float(oz), 4)],
        "heights": [round(float(v), 3) for v in top.reshape(-1)],
        "floor": [int(v) for v in floor.reshape(-1)],
    }


if __name__ == "__main__":
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    d = bake(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, separators=(",", ":")))
    f = np.array(d["floor"]).reshape(d["res"], d["res"])
    h = np.array(d["heights"]).reshape(d["res"], d["res"])
    print(f"{out}: size {d['size']} m, res {d['res']}, offset {d['offset']}, floor cells {f.sum()}, "
          f"height {h.min():.1f}..{h.max():.1f}")
