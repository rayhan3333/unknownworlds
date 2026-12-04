import json
import unittest

from unknownworlds import Sim, generate_world
from unknownworlds.world import BIOMES, SHAPES, SHAPE_HEIGHT, generate_cosmetics, world_from_dict


def _laws(w):
    return json.dumps([r.__dict__ for r in w.rules], sort_keys=True), w.phase_offset


class TestLooks(unittest.TestCase):
    def test_laws_do_not_depend_on_base_or_cosmetics(self):
        for seed in (0, 3, 11):
            meadow, cave = generate_world(seed), generate_world(seed, base="alien_cave")
            self.assertEqual(_laws(meadow), _laws(cave))
            before = _laws(meadow)
            generate_cosmetics(meadow)
            self.assertEqual(before, _laws(meadow))

    def test_meadow_dressing(self):
        w = generate_world(5)
        self.assertIn(w.biome, BIOMES)
        self.assertTrue(w.grass and w.grass["density"] > 0)
        self.assertTrue(w.flora and w.clouds)
        self.assertIsNone(generate_world(5, base="alien_cave").grass)

    def test_every_shape_has_a_height(self):
        self.assertEqual(set(SHAPES), set(SHAPE_HEIGHT))

    def test_old_shape_names_load(self):
        d = generate_world(2).to_dict()
        old = dict(zip(SHAPES, ("cube", "pyramid", "ball", "pillar", "wedge", "ring", "spike")))
        for k in d["kinds"]:
            k["shape"] = old[k["shape"]]
        w = world_from_dict(d)
        self.assertTrue(all(k.shape in SHAPES for k in w.kinds))


class TestFeedback(unittest.TestCase):
    def test_missed_touch_says_how_far(self):
        w = generate_world(6)
        sim = Sim(w)
        if sim.reach_target() is not None:
            self.skipTest("an object starts within reach")
        self.assertIn("m away", sim.step({"interact": "touch"}))


class TestAgentAids(unittest.TestCase):
    def _beside(self, sim, inst):
        sim.x, sim.z = inst.x + 1.0, inst.z

    def test_touch_names_the_object(self):
        w = generate_world(4)
        sim = Sim(w)
        inst = w.instances[0]
        self._beside(sim, inst)
        fb = sim.step({"interact": "touch"})
        self.assertIn(f"You touched the {w.kind(inst.kind).label}.", fb)
        self.assertNotIn(w.kind(inst.kind).shape, w.kind(inst.kind).label.split()[-1:])  # display name, not internal

    def test_experiment_log_attributes_touch(self):
        from unknownworlds.agents import ExperimentLog
        lab = ExperimentLog()
        zero = {"power": 0.0, "hull": 0.0}
        for _ in range(5):
            lab.update({"last_action": {}, "deltas": dict(zero), "feedback": "You moved.",
                        "instruments": {"nearby": []}})
        lab.update({"last_action": {"interact": "touch"}, "deltas": {"power": 0.3, "hull": 0.0},
                    "feedback": "You touched the green flower spike.", "instruments": {"nearby": []}})
        lab.update({"last_action": {}, "deltas": {"power": 0.0, "hull": -0.02}, "feedback": "You moved.",
                    "instruments": {"nearby": [["teal coral tree", 2.0]]}})
        # a touch beside the coral: the coral's ongoing hull loss must not be blamed on the bush
        lab.update({"last_action": {"interact": "touch"}, "deltas": {"power": 0.0, "hull": -0.02},
                    "feedback": "You touched the blue flowering bush.",
                    "instruments": {"nearby": [["blue flowering bush", 1.0], ["teal coral tree", 2.0]]}})
        lab.update({"last_action": {}, "deltas": {"power": 0.0, "hull": -0.02}, "feedback": "You moved.",
                    "instruments": {"nearby": [["blue flowering bush", 1.0], ["teal coral tree", 2.0]]}})
        out = lab.render()
        self.assertIn("green flower spike: touched 1x -> per touch: power +0.300", out)
        self.assertIn("teal coral tree: alone within 4 m of it for 1 steps -> per step: hull -0.020", out)
        self.assertIn("blue flowering bush: touched 1x -> per touch: no clear change", out)
        self.assertIn("1 more steps near it with other objects", out)

    def test_loop_warning_names_retreat(self):
        from unknownworlds.agents import OllamaAgent
        ag = OllamaAgent()
        for _ in range(10):
            ag.actions.append({"forward": -1.0, "turn": 0, "interact": "none"})
        self.assertIn("moved backwards on 10 of your last 10 steps", ag._repeat_warning())


if __name__ == "__main__":
    unittest.main()
