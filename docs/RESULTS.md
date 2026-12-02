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
