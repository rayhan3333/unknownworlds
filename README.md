# UnknownWorlds

**Can an agent figure out a world it has never seen — and keep itself alive while doing it?**

UnknownWorlds drops an embodied agent (a small hover drone) onto a procedurally generated, low-poly
alien planet. The agent sees through a camera and feels its own body (power, temperature, hull,
contamination). Every planet has **hidden laws** — what recharges you, what corrodes you, what bends
movement, what only works at night — and the agent has to discover them by exploring and experimenting
before its body fails.

![Qwen3-VL exploring seed 3](docs/demo.gif)

*Qwen3-VL 8B exploring world seed 3, replayed about 23× faster
([full-quality mp4](docs/demo_seed3_qwen3vl.mp4)). It correctly links the glowing red ring to its
rising contamination, but decides that only contact is the danger. It hovers beside the ring until
its hull fails.*

## Why it is built this way

| Design choice | Reason |
|---|---|
| Laws come from a **random rule grammar**, not an LLM | Laws can't be recalled from training data or sci-fi tropes, and the hidden rules are an exact answer key. |
| Appearance is **randomly assigned** to behaviour | "Red = danger" never works as a shortcut. |
| **Python is the single source of truth**; Godot only renders | Deterministic and reproducible per seed, engine-independent, fast headless validation. |
| Every world is **validated** | An oracle that knows the laws must survive (solvable), random play must die early (not trivial), and hovering in place must die (requires action). |
| Scored on **survival and understanding** | A post-episode probe asks what each object does; scored with balanced accuracy so "nothing does anything" earns no credit. |

## The world

- **Terrain:** seeded value-noise heightmap with a mountain rim, flat-shaded low-poly, random alien palette.
- **Sky:** a day/night cycle of random length, with an alien sun and moon tint.
- **Six object kinds**, each with a random shape, colour and size, and one hidden role:
  - energy source
  - repair
  - thermal regulator
  - contamination hazard
  - touch hazard (often tempting: it pays power at a hull cost)
  - movement field (slows, speeds up or *reverses* motion)
- **Laws:**
  - triggers: `touch`, or `near` (a per-step field)
  - conditions: day/night, holding still, being landed
  - side effects
  - depletion cooldowns
  - an altitude temperature gradient whose sign is random
  - optional visual cues (objects glow while a law is active)
- **Movable objects:** about half the kinds can be grabbed and carried. A carried object brings its fields
  with it, so the agent could, for example, carry a cooling object along with it.

```
python -m unknownworlds show --seed 3      # print a world's answer key (spoilers)
```

## The agent's body

**Senses**
- First-person camera image (default 384×288). At night the drone's headlight switches on.
- Body senses, labeled by default: `power`, `temperature`, `hull`, `contamination`, each 0–1, plus how
  each changed in the last step.
- Rangefinder: distance and bearing to the nearest object ahead, and whether anything is within reach.
- Instruments: altitude, compass heading, camera tilt, odometry relative to the start point, and whether
  it is carrying something.
- `--unlabeled` (hard mode) replaces the body senses with anonymous channels `ch0..ch3`, in shuffled order
  and some inverted. The agent must work out what its own body is telling it.

**Actions** (free drone movement, one action per step):

| Field | Range | Meaning |
|---|---|---|
| `turn` | -180..180° | rotate before moving (+ = left) |
| `forward` | -3..3 m | fly forward / backward |
| `right` | -3..3 m | strafe |
| `up` | -2..2 m | climb / descend (altitude 0.3–15 m; ≤0.45 m counts as landed) |
| `tilt` | -80..30° | camera pitch |
| `interact` | `none` `touch` `grab` `drop` | touch the nearest object within ~2 m, pick it up, or set it down |

Moving, climbing, hovering and carrying all cost power. Overheating, freezing, an empty battery and
heavy contamination damage the hull. When the hull reaches 0, the episode ends.

## Quick start

Requirements: Python 3.10+ (no third-party packages), [Godot 4.x](https://godotengine.org) for rendering,
and [Ollama](https://ollama.com) for the local vision-language agent.

```bash
# headless: validate worlds with the oracle / random / hover baselines
python -m unknownworlds validate --seeds 0-19

# watch the oracle (it knows the laws) in the rendered world
python -m unknownworlds run --seed 3 --agent oracle --render --steps 200

# a local vision-language model exploring blind
ollama pull qwen3-vl:8b-instruct
python -m unknownworlds run --seed 3 --agent ollama --render --steps 120 -v --record

# render a recorded run as a smooth, sped-up replay video (needs ffmpeg)
python -m unknownworlds video runs/<run_dir> --gif

# unit tests
python -m unittest discover -s tests
```

Godot is found via `UW_GODOT`, then `godot` on `PATH`, then the default winget install location.

Each run writes `runs/<time>_seed<N>_<agent>/` containing:

| File | Contents |
|---|---|
| `log.jsonl` | every step: action, feedback, senses, hidden body state, pose, the agent's notes |
| `frames/` | the agent's camera frames |
| `spectator/` | the spectator window frames (with `--record`) |
| `summary.json` | survival, damage, distance, interactions, understanding score |
| `probes.json` | every probe question with its true answer and the agent's answer |
| `answer_key.txt`, `world.json` | the hidden laws and the full world specification |

## Writing your own agent

```python
from unknownworlds import generate_world, run_episode
from unknownworlds.renderer import GodotRenderer

class MyAgent:
    name = "mine"
    def act(self, obs):
        # obs: step, image (PNG bytes), senses, deltas, instruments, feedback, last_action
        return {"turn": 30, "forward": 2.0, "interact": "none"}
    def answer(self, probes):
        # probes: [{"id", "text", "options"}] -> {"q0": "up", ...}
        return {q["id"]: q["options"][0] for q in probes}

with GodotRenderer() as r:
    print(run_episode(generate_world(3), MyAgent(), max_steps=200, renderer=r, log_dir="runs/mine"))
```

## Layout

```
unknownworlds/
  world.py     seeded world + rule-grammar generator (the hidden laws)
  sim.py       deterministic simulator: drone physics, body, laws, carrying
  probes.py    understanding questions + scoring
  agents.py    random / hover / oracle baselines, Ollama vision-language agent
  runner.py    episode loop, logging, world validation
  renderer.py  client for the Godot renderer (length-prefixed JSON over TCP)
  replay.py    re-simulate a logged run and render an interpolated mp4/gif
godot/         low-poly renderer: terrain, objects, sky, bloom, drone, spectator HUD
tests/
```

## First results

See [docs/RESULTS.md](docs/RESULTS.md).

## Roadmap

- More law types: carrying-dependent effects, object–object interactions (placing A next to B), and
  laws that change over time.
- Human play mode (keyboard control in the Godot window) for human baselines.
- Multi-episode memory: the same agent on many planets, to test learning to learn.
- A leaderboard across models.

## License

MIT
