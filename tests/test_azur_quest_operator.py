import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from azur_quest_operator import decide


class QuestOperatorTests(unittest.TestCase):
    def test_only_selected_objective_interaction(self):
        rows = [{"text": "帮忙上药", "at": [120, 240]}]
        q = {"quest": "林间白影的守护", "prompt": {"has_interact_f": True, "primary": "给尖牙虎上药"}}
        self.assertEqual(decide(q, rows, 0)["action"], "interact")
        q["prompt"]["primary"] = "灌木"
        self.assertNotEqual(decide(q, rows, 0)["action"], "interact")

    def test_ambiguous_ranges_do_not_trigger_movement(self):
        rows = [{"text": "12m", "at": [620, 360]}, {"text": "13m", "at": [720, 330]}]
        q = {"quest": "支线", "target_distance_m": 12, "ranges": [[12,620,360],[13,720,330]]}
        self.assertNotEqual(decide(q, rows, 0)["action"], "approach_range")
        q["ranges"].pop()
        self.assertEqual(decide(q, rows, 0)["action"], "approach_range")
