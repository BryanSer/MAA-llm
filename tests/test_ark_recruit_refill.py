import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ark_recruit_refill as r


class RefillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "pool.json"
        rows = [(6, "琴柳", [r.TOP, "支援"]), (5, "桑葚", [r.SENIOR, "医疗干员"]),
                (5, "可颂", [r.SENIOR, "重装干员", "位移"]),
                (4, "罗比菈塔", ["支援", "辅助干员"]),
                (4, "阿消", ["位移"]), (3, "米格鲁", ["重装干员", "防护"]),
                (3, "安赛尔", ["医疗干员", "治疗"]),
                (1, "机器人", [r.ROBOT, "重装干员", "防护"]),
                (2, "黑角", ["重装干员", "防护"])]
        rows.extend((3, f"合成{i}", ["辅助干员"]) for i in range(25))
        self.raw = {"operators": [{"rarity": x, "name": name, "id": f"fixture{i}", "tags": tags}
                                  for i, (x, name, tags) in enumerate(rows)]}
        self.path.write_text(json.dumps(self.raw, ensure_ascii=False), encoding="utf8")
        self.pool = r.read_pool(self.path)
        self.tags = ["重装干员", "防护", "医疗干员", "位移", r.ROBOT]

    def decide(self, tags=None, count=4):
        return r.decide(self.tags if tags is None else tags, count, self.pool, r.POLICY)

    def test_five_beats_four_and_excludes_robot(self):
        p = self.decide()
        self.assertEqual(p["minimum_stars_if_tags_hold"], 5)
        self.assertEqual(p["selected_tags"], ["重装干员", "位移"])
        self.assertEqual(p["candidates"], ["可颂"])
        self.assertFalse(p["expedite"] or p["refresh"])

    def test_five_direct_senior(self):
        p = self.decide([r.SENIOR, "防护", "医疗干员", "辅助干员", r.ROBOT])
        self.assertEqual((p["minimum_stars_if_tags_hold"], p["selected_tags"]), (5, [r.SENIOR]))

    def test_six_takes_precedence_even_with_five_or_zero_budget(self):
        for permits in (0, 4):
            p = self.decide([r.TOP, r.SENIOR, "重装干员", "位移", r.ROBOT], permits)
            self.assertEqual(p["action"], "hold-six-star")
            self.assertNotIn("selected_tags", p)

    def test_four_and_three_paths_and_budget(self):
        self.assertEqual(self.decide(["重装干员", "防护", "医疗干员", "治疗", "支援"])["selected_tags"], ["支援"])
        p = self.decide(["重装干员", "防护", "医疗干员", "治疗", r.ROBOT])
        self.assertEqual((p["minimum_stars_if_tags_hold"], p["selected_tags"]), (3, []))
        self.assertEqual(self.decide(count=0)["action"], "hold-no-permit")

    def test_rejects_ocr_duplicates_unknown_or_fake_counts(self):
        for tags, permits in ((["重装干员"] * 5, 4), (self.tags[:-1] + ["识别失败"], 4), (self.tags, True)):
            with self.subTest(tags=tags, permits=permits), self.assertRaises(r.Blocked):
                self.decide(tags, permits)

    def test_refresh_only_when_below_four_and_current_free_attempt_exists(self):
        plain = ["重装干员", "防护", "医疗干员", "治疗", r.ROBOT]
        for count in (0, None):
            self.assertEqual(r.decide(plain, 4, self.pool, r.POLICY, refresh_count=count)["action"], "start")
        result = r.decide(plain, 4, self.pool, r.POLICY, refresh_count=3)
        self.assertEqual(result["action"], "refresh-once-and-review")
        self.assertEqual(result["refresh_cost"], 1)
        self.assertNotIn("selected_tags", result)
        self.assertEqual(r.decide(plain, 0, self.pool, r.POLICY, refresh_count=3)["action"], "hold-no-permit")
        self.assertEqual(r.decide(self.tags, 4, self.pool, r.POLICY, refresh_count=3)["action"], "start")
        self.assertEqual(r.decide(self.tags[:-1] + [r.TOP], 4, self.pool, r.POLICY, refresh_count=3)["action"],
                         "hold-six-star")
        with self.assertRaises(r.Blocked):
            r.decide(plain, 4, self.pool, r.POLICY, refresh_count=True)

    def test_hire_every_ready_slot_before_any_selection(self):
        self.assertEqual(r.next_slots(["running", "running", "candidate_ready", "candidate_ready"]),
                         {"phase": "hire", "slots": [3, 4]})
        self.assertEqual(r.next_slots(["empty", "running", "locked", "candidate_ready"]),
                         {"phase": "hire", "slots": [4]})
        self.assertEqual(r.next_slots(["running", "running", "empty", "empty"]),
                         {"phase": "refill", "slots": [3, 4]})
        self.assertEqual(r.next_slots(["running"] * 4), {"phase": "no_work", "slots": []})
        for invalid in (["running"] * 3, ["running"] * 3 + ["unknown"]):
            with self.assertRaises(r.Blocked):
                r.next_slots(invalid)

    def test_six_star_hold_is_slot_local(self):
        self.assertEqual(r.next_slots(["six_star_hold", "empty", "running", "candidate_ready"]),
                         {"phase": "hire", "slots": [4]})
        self.assertEqual(r.next_slots(["six_star_hold", "empty", "running", "empty"]),
                         {"phase": "refill", "slots": [2, 4]})
        self.assertEqual(r.next_slots(["six_star_hold", "running", "running", "running"]),
                         {"phase": "no_work", "slots": []})

    def test_maa_uses_hire_and_refill_without_expedite_or_six(self):
        task = r.maa_recruit_task()
        self.assertEqual(task["type"], "Recruit")
        self.assertEqual(task["params"], {
            "select": [4, 5], "confirm": [3, 4, 5], "times": 4, "refresh": True,
            "force_refresh": False, "expedite": False, "set_time": True,
            "recruitment_time": {"3": 540, "4": 540, "5": 540}, "preserve_tags": [r.TOP],
            "report_to_penguin": False, "report_to_yituliu": False, "server": "CN",
        })
        with self.assertRaises(r.Blocked):
            r.maa_recruit_task({**r.POLICY, "expedite": True})

    def test_rejects_stale_or_wrong_pool(self):
        self.raw["operators"][0]["name"] = "旧表"
        self.path.write_text(json.dumps(self.raw, ensure_ascii=False), encoding="utf8")
        with self.assertRaises(r.Blocked):
            r.read_pool(self.path)

    def test_config_cannot_enable_expedite_or_six(self):
        for edit in ({"expedite": True}, {"stars": [3, 4, 5, 6]}, {"refresh": 0}, {"slots": 5}):
            cfg = self.path.parent / "policy.json"
            cfg.write_text(json.dumps({**r.POLICY, **edit}), encoding="utf8")
            with patch.object(r, "config_path", return_value=cfg), self.assertRaises(r.Blocked):
                r.read_policy()

    def test_reserve_and_verify_evidence(self):
        facts = {"slot": 1, "slot_state": "empty", "paid_prompt": False,
                 "tags": self.tags, "permit_count": 9, "selected_tags": ["重装干员", "位移"],
                 "duration_minutes": 540, "permit_cost": 1, "lmd": 100, "quoted_lmd": 0}
        before = {"facts": facts, "screens": {"overview": {}, "confirm": {}}}
        kwargs = {"get_pool": lambda: self.pool, "get_policy": lambda: r.POLICY}
        for invalid in ({"slot": 2}, {"duration_minutes": 60}, {"paid_prompt": True},
                        {"selected_tags": ["位移"]}, {"slot_state": "candidate_ready"},
                        {"permit_count": 0}, {"tags": self.tags[:-1] + [r.TOP]}):
            with self.subTest(invalid=invalid), self.assertRaises(r.Blocked):
                r.review_slot(1, "reserve", {**before, "facts": {**facts, **invalid}}, None, **kwargs)
        for legacy_phase in ({}, {"expedite_phase_ended": False}, {"expedite_phase_ended": True}):
            with self.subTest(legacy_phase=legacy_phase):
                r.review_slot(1, "reserve", {**before, "facts": facts | legacy_phase}, None, **kwargs)
        r.review_slot(1, "reserve", before, None, **kwargs)
        self.assertEqual(facts["refill_plan"]["minimum_stars_if_tags_hold"], 5)
        f = {"slot": 1, "slot_state": "running", "selected_tags": facts["selected_tags"],
             "remaining_seconds": 32389, "permit_count": 8, "lmd": 100, "refresh_or_expedite_used": False}
        after = {"facts": f, "screens": {"overview": {}}}
        with self.assertRaises(r.Blocked):
            r.review_slot(1, "verify", {**after, "facts": {**f, "permit_count": 7}}, {"before": before})
        with self.assertRaises(r.Blocked):
            r.review_slot(1, "verify", {**after, "facts": {**f, "remaining_seconds": 0}}, {"before": before})
        r.review_slot(1, "verify", after, {"before": before})

    def test_cli_is_read_only_and_reproducible(self):
        cmd = [sys.executable, str(ROOT / "scripts/ark_recruit_refill.py"), "--pool", str(self.path),
               "--permits", "4", "--tags", *self.tags]
        output = subprocess.check_output(cmd, encoding="utf8", env={**os.environ, "PYTHONUTF8": "1"})
        self.assertEqual(json.loads(output), self.decide())
        result = subprocess.check_output(
            cmd[:2] + ["--slot-states", "running", "running", "candidate_ready", "candidate_ready"],
            encoding="utf8", env={**os.environ, "PYTHONUTF8": "1"})
        self.assertEqual(json.loads(result), {"phase": "hire", "slots": [3, 4]})
