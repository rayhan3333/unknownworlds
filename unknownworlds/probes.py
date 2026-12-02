"""Understanding probes: after an episode, the agent predicts what each kind of
object does. Answers are checked against the hidden laws."""
from __future__ import annotations

from .world import BODY_VARS, SENSOR_LABELS, World

SIGN = {1: "up", -1: "down", 0: "none"}


def _move_truth(m: float) -> str:
    if m == 1.0:
        return "none"
    if m < 0:
        return "reversed"
    return "faster" if m > 1 else "slower"


def sensor_names(world: World, labeled: bool) -> list:
    """[(display name, body var, inverted)] in display order."""
    if labeled:
        return [(SENSOR_LABELS[v], v, False) for v in BODY_VARS]
    return [(f"ch{i}", BODY_VARS[vi], flip)
            for i, (vi, flip) in enumerate(zip(world.channel_order, world.channel_flip))]


def make_probes(world: World, labeled: bool = True) -> list:
    qs = []

    def add(text, options, truth):
        qs.append({"id": f"q{len(qs)}", "text": text, "options": options, "truth": truth})

    for k in world.kinds:
        for trig, verb in (("touch", "touch"), ("near", "stay near")):
            for name, var, flip in sensor_names(world, labeled):
                total = sum(r.amount for r in world.rules
                            if r.kind == k.id and r.trigger == trig and r.effect == var)
                s = 0 if abs(total) < 1e-9 else (1 if total > 0 else -1)
                add(f"When you {verb} the {k.label}, what happens to {name}?",
                    ["up", "down", "none"], SIGN[-s if flip else s])
        m = 1.0
        for r in world.rules:
            if r.kind == k.id and r.effect == "move":
                m *= r.amount
        add(f"When you move near the {k.label}, how does your movement change?",
            ["none", "slower", "faster", "reversed"], _move_truth(m))
        add(f"Can the {k.label} be picked up and carried?", ["yes", "no"], "yes" if k.movable else "no")
    return qs


def public(probes: list) -> list:
    """Probes without the answers, safe to show an agent."""
    return [{k: v for k, v in q.items() if k != "truth"} for q in probes]


def score(probes: list, answers: dict) -> dict:
    """Plain accuracy is inflated by the many 'none' answers, so the headline
    number is balanced accuracy (mean recall over the true answer classes)."""
    correct = 0
    per_class: dict[str, list] = {}
    for q in probes:
        a = str(answers.get(q["id"], "")).strip().lower()
        ok = a == q["truth"]
        correct += ok
        per_class.setdefault(q["truth"], []).append(ok)
    recalls = {c: sum(v) / len(v) for c, v in per_class.items()}
    effect_qs = [q for q in probes if q["truth"] not in ("none", "yes", "no")]
    return {
        "n": len(probes),
        "accuracy": round(correct / len(probes), 3),
        "balanced_accuracy": round(sum(recalls.values()) / len(recalls), 3),
        "effect_recall": round(sum(str(answers.get(q["id"], "")).lower() == q["truth"] for q in effect_qs)
                               / max(1, len(effect_qs)), 3),
        "per_class_recall": {c: round(v, 3) for c, v in recalls.items()},
    }
