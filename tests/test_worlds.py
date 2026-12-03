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


if __name__ == "__main__":
    unittest.main()
