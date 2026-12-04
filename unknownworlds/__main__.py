"""Command line: python -m unknownworlds <command> ..."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from .agents import make_agent
from .runner import run_episode, validate
from .world import generate_world

BASE_HELP = "'none' for an open meadow planet (default) or a hand-made scene in unknownworlds/bases, e.g. alien_cave"


def _base(name: str):
    return None if name.lower() in ("none", "procedural", "") else name


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="unknownworlds", description="Embodied discovery in procedurally generated alien worlds.")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("show", help="print a world's hidden answer key (spoilers)")
    g.add_argument("--seed", type=int, required=True)
    g.add_argument("--base", default="none", help=BASE_HELP)

    v = sub.add_parser("validate", help="check worlds are solvable, non-trivial and need action")
    v.add_argument("--seeds", type=str, default="0-9", help="e.g. 0-9 or 3,7,11")
    v.add_argument("--base", default="none", help=BASE_HELP)
    v.add_argument("--steps", type=int, default=400)

    bl = sub.add_parser("baselines", help="headless oracle / random / hover scores per seed")
    bl.add_argument("--seeds", type=str, default="0-9")
    bl.add_argument("--base", default="none", help=BASE_HELP)
    bl.add_argument("--steps", type=int, default=150)
    bl.add_argument("--random-runs", type=int, default=5)

    vid = sub.add_parser("video", help="render a recorded run to an mp4 (smooth, sped-up replay)")
    vid.add_argument("run_dir")
    vid.add_argument("--out", default=None, help="output .mp4 (default: <run_dir>/replay.mp4)")
    vid.add_argument("--sub", type=int, default=6, help="rendered frames per simulation step")
    vid.add_argument("--fps", type=int, default=30)
    vid.add_argument("--gif", action="store_true", help="also write a small .gif next to the mp4")

    r = sub.add_parser("run", help="run an agent in a world")
    r.add_argument("--seed", type=int, required=True)
    r.add_argument("--base", default="none", help=BASE_HELP)
    r.add_argument("--agent", default="random", help="random | wait | scientist | oracle | ollama")
    r.add_argument("--model", default=None, help="Ollama model (default qwen3-vl:8b-instruct)")
    r.add_argument("--steps", type=int, default=300)
    r.add_argument("--render", action="store_true", help="render camera frames with Godot")
    r.add_argument("--width", type=int, default=384)
    r.add_argument("--height", type=int, default=288)
    r.add_argument("--out", default="runs")
    r.add_argument("--no-quiz", action="store_true")
    r.add_argument("--unlabeled", action="store_true",
                   help="hard mode: body senses are anonymous channels ch0..ch3 (shuffled, some inverted)")
    r.add_argument("--record", action="store_true", help="also save spectator-window frames")
    r.add_argument("-v", "--verbose", action="store_true")

    a = p.parse_args(argv)
    if a.cmd == "show":
        print(generate_world(a.seed, base=_base(a.base)).spoiler())
    elif a.cmd == "validate":
        for seed in _parse_seeds(a.seeds):
            print(json.dumps(validate(generate_world(seed, base=_base(a.base)), steps=a.steps)))
    elif a.cmd == "video":
        from .replay import render_video
        print(render_video(a.run_dir, a.out, sub=a.sub, fps=a.fps, gif=a.gif))
    elif a.cmd == "baselines":
        print("seed  agent    survived  damage  balanced_acc")
        for seed in _parse_seeds(a.seeds):
            w = generate_world(seed, base=_base(a.base))
            rows = [("oracle", [run_episode(w, make_agent("oracle"), a.steps)]),
                    ("hover", [run_episode(w, make_agent("wait"), a.steps)]),
                    ("random", [run_episode(w, make_agent("random", seed=i), a.steps)
                                for i in range(a.random_runs)])]
            for name, rs in rows:
                n = len(rs)
                print(f"{seed:4d}  {name:7s} {sum(r['survived_steps'] for r in rs) / n:8.1f}  "
                      f"{sum(r['damage_taken'] for r in rs) / n:6.3f}  "
                      f"{sum(r['understanding']['balanced_accuracy'] for r in rs) / n:12.3f}")
    elif a.cmd == "run":
        if a.agent == "ollama" and not a.render:
            p.error("the ollama agent needs camera frames: add --render")
        world = generate_world(a.seed, base=_base(a.base))
        agent = make_agent(a.agent, seed=a.seed, model=a.model, labeled=not a.unlabeled)
        tag = agent.name.replace(":", "_").replace("/", "_")
        log_dir = Path(a.out) / f"{time.strftime('%Y%m%d-%H%M%S')}_seed{a.seed}_{tag}"
        log_dir.mkdir(parents=True, exist_ok=True)
        renderer = None
        if a.render:
            from .renderer import GodotRenderer
            renderer = GodotRenderer(a.width, a.height, log_path=log_dir / "godot.log").start()
        try:
            res = run_episode(world, agent, a.steps, renderer=renderer, log_dir=log_dir,
                              quiz=not a.no_quiz, labeled=not a.unlabeled, record=a.record,
                              verbose=a.verbose)
        finally:
            if renderer:
                renderer.close()
        print(json.dumps(res, indent=2))
        print(f"logs: {log_dir}")


def _parse_seeds(spec: str) -> list:
    out = []
    for part in spec.split(","):
        if "-" in part:
            lo, hi = part.split("-")
            out.extend(range(int(lo), int(hi) + 1))
        elif part:
            out.append(int(part))
    return out


if __name__ == "__main__":
    main()
