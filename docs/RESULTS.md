# First results: Qwen3-VL 8B (local, via Ollama)

Model `qwen3-vl:8b-instruct`, labeled body senses, 150-step budget, one camera frame per step
(384×288), on an RTX 4080 Super at about 3 s per step. These are single episodes, so treat them as
anecdotes, not benchmark numbers.

▶ **Replay video (seed 3, with rangefinder):** [demo_seed3_qwen3vl.mp4](demo_seed3_qwen3vl.mp4)
(144 steps, sped up about 23×). Render your own with `python -m unknownworlds video runs/<run>`.

| Run | Survived | Hull damage | Touches | Grabs | Probe balanced acc. | Effect recall |
|---|---|---|---|---|---|---|
| seed 3, no rangefinder | **died at 105** | 0.665 | 2 | 1 | 0.324 | 0.20 |
| seed 6, no rangefinder | 150 / 150 | 0.000 | **0 (115 attempts)** | 0 | 0.333 | 0.00 |
| seed 3, with rangefinder | **died at 144** | 0.282 | 42 | 0 | 0.317 | 0.20 |
| *oracle (knows the laws)* | *150* | *0.000* | – | – | *1.000* | *1.00* |
| *random (mean of 5)* | *130–133* | *0.37–0.51* | – | – | *0.36–0.45* | – |

Survival alone doesn't separate the agents within 150 steps: hovering in place also survives that long,
because with these world parameters it takes about 330 steps to die. Damage and the understanding
probe are more informative at this length.

## What happened

**It cannot judge distance from a single image.** On seed 6 without a rangefinder, Qwen pressed `touch`
115 times and never once was within reach. It kept writing notes such as "touch attempts failed, try
from directly above". Adding a rangefinder (distance and bearing to the nearest object ahead, plus a
"within reach" flag) took touches on seed 3 from 2 to 42.

**It noticed the right correlation and drew the wrong causal conclusion.** On seed 3 the red ring is a
contamination hazard that works by *proximity* (within 3.8 m), and it glows when the drone is near.
Qwen correctly wrote "pink ring emits light and correlates with contamination rise". It then:
- in the first run, **picked the ring up and carried it**, bringing the hazard along;
- in the second run, decided the damage came from *contact* and hovered next to the ring "at -20 tilt
  to avoid contact" while contamination climbed to 1.0 and the hull failed.

**It froze at night in a world that cools you.** In the first seed 3 run, the magenta cubes cool the
drone. That helps during the hot day, but Qwen lingered near them after dark and its temperature fell
to 0.11. That is a conditional law (useful by day, harmful by night) that it never isolated.

**Its post-episode understanding was near chance.** Balanced accuracy on the probes was 0.32–0.33,
below the random answerer (0.36–0.45). Its notebook held observations ("blue cone base is smooth and
stationary") rather than tested rules.

## Takeaways for the benchmark

1. **Perception gaps can dominate reasoning gaps.** Without a rangefinder the episode measures
   depth estimation, not discovery. The basic instruments now included (rangefinder, reach flag,
   odometry, compass) make reasoning the bottleneck again.
2. **Proximity versus contact versus condition is a sharp discriminator.** Agents spot correlations
   but don't run the controlled experiment ("back away, wait, compare") that would separate them.
3. **Longer episodes (400+ steps) are needed** for survival to discriminate, or a harsher energy budget.

## Hand-made base world (alien basin), 2026-12-02

The default terrain is now a hand-made scene ("Polygonal Alien Cave Nature Asset Package", CC-BY) baked to a
heightfield. On it, 18/20 seeds validate (invalid: 7, 9). Laws per seed are identical to the procedural terrain.

- **Agent fix:** long notebooks pushed Qwen's reply past the 700-token limit, so every reply after about step 80 was
  truncated JSON and the drone just hovered (56 errors in 150 steps). Action fields now come before the notebook in
  the schema, the budget is 1200 tokens, and truncated replies keep their action.
- **Seed 3, 150 steps after the fix:** survived with no damage, 0 agent errors, moved 19 m, never touched an object.
  Probe balanced accuracy was 0.41, around chance.

## Meadow planets and the explorer, 2026-12-03

Default worlds are now open planets in four biomes with an explorer avatar (walks, jetpack, telekinesis);
the cave basin is `--base alien_cave`. 18/20 seeds validate on each (meadow invalid: 1, 14; cave: 7, 9).
Qwen3-VL 8B, 150 steps, labeled senses:

| Run | Harness | Survived | Touches | Probe bal. acc. | What happened |
|---|---|---|---|---|---|
| seed 6 | before | 120 | 0 | 0.33 | Circled (turn -30, forward 0.5 every step); 41 touches out of reach; wrote "all structures are non-interactive" |
| seed 11 | before | 50 | 1 | 0.32 | Brushed a violet coral (heat +0.29) on a hot day; hull fell 0.027/step for 25 steps while it wrote "no hull degradation" |
| seed 11 | after | 50 | 1 | 0.37 | Noticed "hull continues to degrade (-0.018/step)" and tested altitude, never linked it to temperature 0.86 |
| seed 6 | after | 150 | 0 | 0.33 | Survived; still never approached an object to within reach |
| seed 2 | + approach prompt | 91 | 4 | 0.44 | Reached and touched a green totem (power +). Then lingered beside a teal coral (contamination +0.027/step within 4.5 m) for 50 steps, inching forward 0.1 m at a time. It wrote the right hypothesis ("contamination rises with proximity to structures") but never moved away |

Harness changes between the runs: a missed touch/grab says how far the nearest object is; a note appears
after 4 identical actions; a "BODY ALERTS" line names any sense changing by 0.01+/step (interoception, like
pain). The safe temperature range is still not revealed.

**Takeaways.** The alerts fixed perception (it now sees the damage) but not inference: it tests the variable it
controls (altitude) instead of the one that is visibly abnormal (temperature), and seed 11's fix, finding the
cooling cyan vent within ~35 steps, needs exploration it never does. Approaching objects to within 2 m remains the
main bottleneck: in four runs it made one (accidental) contact.

**Approach prompt (seed 2).** Telling it how to approach (turn to bearing 0, walk up to 3 m per step until
"within reach" says YES) produced its first deliberate touches. The failure moved downstream: it formed the
right hypothesis but acted on it with 0.1 m steps (49 of 91 actions), so it never left the hazard. Qwen also
treats a step as cheap per metre. Days last 80-140 steps, but it covers about 0.3 m per step against a 3 m limit, so
a whole day passes within a few metres. The prompt now says that time passes per step and that open ground
should be crossed in 2-3 m strides.

**Stride and "stop what hurts" prompts (seed 3).** With the stride line alone, it walked 2 m strides
straight to a red arch on step 4. It then touched it 9 times while each touch cost 0.096 hull, and died at
step 15. With the "stop repeating harmful actions" line, it touched the arch once, wrote "avoid touching again",
and retreated. It then kept walking backwards (forward -1 on 132 of 150 steps, 112 m), ignoring the
repeated-action note. It survived all 150 steps but ended with power 0.16 and hull 0.18, never found a charger,
and scored 0.31 probe balanced accuracy. Each prompt fixes the last failure, and the model then locks onto
the newest instruction.

**Specimens restyled (2026-12-03).** The seven specimen kinds are now drawn with Stylized Nature MegaKit models,
recoloured in their kind colour, instead of procedural shapes. They are also about 35% taller, so they stand out of
the grass. Height feeds the simulator (carry offset, rangefinder centre), so validation shifted: 19/20 meadow seeds
now validate (invalid: 1). Runs above predate this change.

## Agent aids and a scripted scientist, 2026-12-04

Three harness changes, all built from what the agent itself perceives:

- **Named objects.** Objects are named by what is drawn, e.g. "teal coral tree". The name appears in touch
  and grab feedback, on the rangefinder, and in a new list of objects within 6 m. This fixed a quiz bug: the
  quiz used internal shape names ("red arch") after the restyle drew arches as blossom trees. Replaying the
  seed 2 Qwen run showed it misattributed its touches: it wrote "touched green pyramid" but had touched a
  blue flowering bush.
- **Experiment log.** For each named object the log shows the sense changes per touch and per step spent
  near it, with two confound controls:
  - Touches are measured against the step just before.
  - Proximity effects come only from steps when that object was the only one within 4 m, compared with
    steps when nothing was within 6 m.
  - Touches made while moving, and steps with several objects close, are flagged with what to do instead.
  - Replaying seed 3 through the log: by step 6 it shows "red blossom tree: touched 2x, hull -0.096 per
    touch". Qwen kept touching it until it died at step 15.
- **Specific loop warnings.** The warning names the pattern, e.g. "moved backwards on 9 of your last
  10 steps", instead of "same action 4 times".

**Scripted scientist** (`--agent scientist`, no LLM, no camera). It reads the same text the LLM gets:
senses, instruments, feedback and the experiment log. It explores in zigzag sweeps and tests each object
cleanly (stand still, touch once). It then uses the log to seek out helpers and flee harm. When
temperature is out of range and no object helps, it runs an altitude experiment.

CPU-only benchmark, 20 seeds, 400 steps:

| Agent | Median survival | Survived 400 | Probe bal. acc. |
|---|---|---|---|
| random | 228 | 1/20 | 0.42 |
| wait | 342 | 0/20 | 0.33 |
| **scientist** | **320** | **6/20** | **0.47** |
| oracle (knows the laws) | 400 | 20/20 | 1.00 |

The aids alone carry enough to survive whole episodes on 6 worlds without any vision. The remaining gap is
mostly power: chargers are found late, or depend on conditions (night only, landed) that a single touch
test misses. The Qwen agent has not been rerun with these aids yet; that needs the GPU.
