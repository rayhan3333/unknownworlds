import json
import unittest

from unknownworlds import OracleAgent, RandomAgent, Sim, generate_world, make_probes, run_episode, score
from unknownworlds.sim import normalize_action


class TestWorld(unittest.TestCase):
    def test_deterministic(self):
        a, b = generate_world(42), generate_world(42)
        self.assertEqual(json.dumps(a.to_dict()), json.dumps(b.to_dict()))
        self.assertNotEqual(json.dumps(a.to_dict()), json.dumps(generate_world(43).to_dict()))

    def test_height_matches_grid(self):
        w = generate_world(1)
        cell = w.size / (w.res - 1)
        for i, j in [(0, 0), (5, 7), (w.res - 2, 3)]:
            self.assertAlmostEqual(w.height_at(i * cell, j * cell), w.heights[j * w.res + i], places=6)

    def test_episode_reproducible(self):
        w = generate_world(7)
        r1 = run_episode(w, RandomAgent(3), 150, quiz=False)
        r2 = run_episode(w, RandomAgent(3), 150, quiz=False)
        self.assertEqual(r1["final_body"], r2["final_body"])
        self.assertEqual(r1["survived_steps"], r2["survived_steps"])


class TestSim(unittest.TestCase):
    def test_action_clamping(self):
        a = normalize_action({"forward": 99, "turn": -999, "up": "x", "interact": "dance"})
        self.assertEqual(a["forward"], 3.0)
        self.assertEqual(a["turn"], -180.0)
        self.assertEqual(a["up"], 0.0)
        self.assertEqual(a["interact"], "none")

    def test_grab_and_carry(self):
        w = generate_world(3)
        movable = next(i for i in w.instances if w.kind(i.kind).movable)
        s = Sim(w)
        s.x, s.z = movable.x + 0.5, movable.z
        s.step({"interact": "grab"})
        self.assertEqual(s.carried, movable.id)
        s.step({"forward": 3})
        self.assertAlmostEqual(s.pos[movable.id][0], s.x)
        s.step({"interact": "drop"})
        self.assertIsNone(s.carried)

    def test_immovable(self):
        w = generate_world(3)
        fixed = next(i for i in w.instances if not w.kind(i.kind).movable)
        s = Sim(w)
        s.x, s.z = fixed.x + 0.5, fixed.z
        self.assertIn("will not budge", s.step({"interact": "grab"}))
        self.assertIsNone(s.carried)


class TestProbes(unittest.TestCase):
    def test_oracle_scores_perfectly(self):
        w = generate_world(5)
        res = run_episode(w, OracleAgent(), 50, quiz=True)
        self.assertEqual(res["understanding"]["accuracy"], 1.0)
        res = run_episode(w, OracleAgent(), 50, quiz=True, labeled=False)
        self.assertEqual(res["understanding"]["accuracy"], 1.0)

    def test_all_none_is_not_rewarded(self):
        w = generate_world(5)
        probes = make_probes(w)
        s = score(probes, {q["id"]: "none" for q in probes})
        self.assertLess(s["balanced_accuracy"], 0.5)


if __name__ == "__main__":
    unittest.main()
