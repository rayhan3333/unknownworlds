# UnknownWorlds

![Qwen3-VL exploring seed 3](docs/demo.gif)

[Full-quality video](docs/demo_seed3_qwen3vl.mp4): Qwen3-VL 8B exploring a generated world, replayed about 23× faster.

A hover drone is dropped onto a procedurally generated alien planet. It sees through a camera and feels
its body (power, temperature, hull, contamination). It has to discover the planet's **hidden laws**:
what recharges it, what corrodes it, what bends its movement, what only works at night. It has to work
them out before its body fails.

- Laws come from a seeded random rule grammar, not an LLM, so they can't be recalled and they double as
  an exact answer key.
- A deterministic Python simulator drives a Godot 4 low-poly renderer.
- Every world is validated: an oracle survives, random play dies, and hovering in place dies.
- Agents are scored on survival plus a post-episode quiz about what each object does.

```bash
python -m unknownworlds validate --seeds 0-19                                   # check worlds
python -m unknownworlds run --seed 3 --agent ollama --render --steps 150 -v     # local VLM (Ollama)
python -m unknownworlds video runs/<run_dir> --gif                              # render a replay
```

Requires Python 3.10+, [Godot 4](https://godotengine.org), and optionally [Ollama](https://ollama.com)
and ffmpeg. First results: [docs/RESULTS.md](docs/RESULTS.md). MIT licensed.
