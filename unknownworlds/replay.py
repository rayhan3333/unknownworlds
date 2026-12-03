"""Render a recorded episode to video.

The run's logged actions are re-simulated (the simulator is deterministic), and the
drone's pose is interpolated between steps so motion is smooth. Frames come from the
Godot spectator window (chase camera, HUD and agent-camera inset) and are encoded
with ffmpeg.
"""
from __future__ import annotations

import glob
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .renderer import GodotRenderer
from .runner import _hud
from .sim import Sim
from .world import generate_cosmetics, generate_world, world_from_dict


def find_ffmpeg() -> str:
    found = shutil.which("ffmpeg") or os.environ.get("UW_FFMPEG")
    local = os.environ.get("LOCALAPPDATA")
    if not found and local:
        hits = glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "**", "ffmpeg.exe"),
                         recursive=True)
        found = hits[0] if hits else None
    if not found:
        raise FileNotFoundError("ffmpeg not found: install it or set UW_FFMPEG")
    return found


class _Stub:
    def __init__(self, name):
        self.name = name
        self.last_note = None


def _lerp_angle(a: float, b: float, f: float) -> float:
    d = (b - a + math.pi) % math.tau - math.pi
    return a + d * f


def render_video(run_dir: str | Path, out: str | Path | None = None, sub: int = 6, fps: int = 30,
                 gif: bool = False, window=(1280, 720)) -> Path:
    run_dir = Path(run_dir)
    summary_path = run_dir / "summary.json"
    records = [json.loads(line) for line in open(run_dir / "log.jsonl", encoding="utf-8") if line.strip()]
    # Rebuild the exact stored world (terrain, objects, laws) so the replay can't diverge,
    # but restyle it with the current generator's purely cosmetic palette and dressing.
    world = world_from_dict(json.loads((run_dir / "world.json").read_text()))
    fresh = generate_world(world.seed, base=world.base)
    for attr in ("terrain_low", "terrain_high", "sky_day", "sky_night", "sun_tint", "moon_tint"):
        setattr(world, attr, getattr(fresh, attr))
    generate_cosmetics(world)
    name = json.loads(summary_path.read_text())["agent"] if summary_path.exists() else run_dir.name
    out = Path(out) if out else run_dir / "replay.mp4"

    sim = Sim(world)
    stub = _Stub(name)
    tmp = Path(tempfile.mkdtemp(prefix="uw_replay_"))
    n = 0

    def frame(png: bytes, repeat: int = 1):
        nonlocal n
        for _ in range(repeat):
            (tmp / f"{n:06d}.png").write_bytes(png)
            n += 1

    with GodotRenderer(window=window) as r:
        r.load_world(world)
        _, png = r.render(sim, hud=_hud(sim, stub, None, "Systems online."), spectator=True, cam=0.0)
        frame(png, fps)  # hold the opening shot for a second
        drift = 0.0
        for rec in records:
            a = (sim.x, sim.z, sim.alt, sim.heading, sim.pitch)
            feedback = sim.step(rec["action"])
            b = (sim.x, sim.z, sim.alt, sim.heading, sim.pitch)
            drift = max(drift, math.hypot(sim.x - rec["pos"][0], sim.z - rec["pos"][1]))
            stub.last_note = rec.get("note")
            hud = _hud(sim, stub, rec["action"], feedback)
            for k in range(1, sub + 1):
                f = k / sub
                sim.x, sim.z = a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
                sim.alt = a[2] + (b[2] - a[2]) * f
                sim.heading = _lerp_angle(a[3], b[3], f)
                sim.pitch = a[4] + (b[4] - a[4]) * f
                _, png = r.render(sim, hud=hud, spectator=True, cam=n / fps)
                frame(png)
            sim.x, sim.z, sim.alt, sim.heading, sim.pitch = b
        frame(png, fps * 2)  # hold the final frame
    if drift > 0.05:
        print(f"warning: replay drifted up to {drift:.2f} m from the log")

    ffmpeg = find_ffmpeg()
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(tmp / "%06d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-preset", "slow",
                    "-movflags", "+faststart", str(out)], check=True)
    if gif:
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(out), "-vf",
                        "fps=12,scale=640:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];"
                        "[b][p]paletteuse=dither=bayer:bayer_scale=4",
                        str(out.with_suffix(".gif"))], check=True)
    shutil.rmtree(tmp, ignore_errors=True)
    return out
