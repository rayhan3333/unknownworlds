# UnknownWorlds

**Project page: [rayhan3333.github.io/unknownworlds](https://rayhan3333.github.io/unknownworlds/)**

![Qwen3-VL exploring seed 2](docs/demo_seed2_qwen3vl.gif)

[Full video](docs/demo_seed2_qwen3vl.mp4): Qwen3-VL 8B exploring the meadow planet of seed 2 for 91 steps, replayed with the
cinematic camera (chase, orbit, crane and first-person shots; the inset is what the agent sees). It touches
a green totem, then lingers by a contaminating teal coral until its hull fails.

Promo reel (26 s, vertical): [docs/reels/unknown_worlds_reel.mp4](docs/reels/unknown_worlds_reel.mp4). Clips generated with
Wan 2.2 TI2V-5B, voice by Kokoro-82M, cut with `tools/reel/` (illustrative footage, not simulator renders).

A small jetpack explorer is dropped onto a procedurally generated alien planet. It sees through a camera
and feels its body (power, temperature, hull, contamination). It has to discover the planet's **hidden laws**:
what recharges it, what corrodes it, what bends its movement, what only works at night. It has to work
them out before its body fails.

- Laws come from a seeded random rule grammar, not an LLM, so they can't be recalled and they double as
  an exact answer key.
- A deterministic Python simulator drives a Godot 4 low-poly renderer. Each seed is an open planet in one
  of four biomes (meadow, fungal grove, barrens, taiga) with its own vivid palette: dense grass carpets,
  giant recoloured plants, chunky clouds and a faceted nebula sky at night, all under one shared
  stylized lighting model. `--base alien_cave` uses a hand-made alien basin instead.
- The explorer walks, flies on its jetpack and carries objects by telekinesis.
- The objects to experiment on are seven kinds of alien flora drawn from the same art kit as the scenery
  (internally totem, vent, pod, obelisk, coral, arch, urchin: a flower spike, a rosette, a mushroom cluster,
  a crystal, a bare coral tree, a blossom tree and a flowering bush). Scenery never uses these models.
  Each seed gives every kind a colour and a randomly assigned role, so looks never give it away.
- Every world is validated: an oracle survives, random play dies, and hovering in place dies.
- Agents are scored on survival plus a post-episode quiz about what each object does.

![Biomes: meadow, fungal grove, taiga, barrens, fungal grove at night, alien basin](docs/gallery.jpg)

```bash
python -m unknownworlds validate --seeds 0-19                                   # check worlds
python -m unknownworlds run --seed 3 --agent ollama --render --steps 150 -v     # local VLM (Ollama)
python -m unknownworlds video runs/<run_dir> --gif                              # render a replay
```

Requires Python 3.10+, [Godot 4](https://godotengine.org), and optionally [Ollama](https://ollama.com)
and ffmpeg. First results: [docs/RESULTS.md](docs/RESULTS.md). Code is MIT licensed. Art: "Polygonal Alien Cave Nature
Asset Package" by Aligned Games (CC-BY-4.0), plus CC0 models by [Kenney](https://kenney.nl) and
[Quaternius](https://quaternius.com) (Stylized Nature MegaKit); see [credits](godot/assets/CREDITS.md).
