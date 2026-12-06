import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scheduled_daily as batch

NOW = dt.datetime.now(dt.timezone.utc)
DAY = batch.game_day(NOW)
CLEAR = {"status": "clear", "occupancy": []}
GAMES = [{"game": key, "label": key} for key in batch.ORDER]
POLICY = {"games": GAMES, "max_attempts": 3}


class ScheduledDailyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.env = patch.dict(os.environ, {"MAA_RUNTIME_ROOT": str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)
        proof = self.root / "proof.json"
        proof.write_text('{"observed":true}', encoding="utf-8")
        os.utime(proof, (NOW.timestamp(), NOW.timestamp()))

    def step(self, action, game=None, receipt=None, execute=False, reviewed_idle=False, observed=CLEAR, cleanup=None):
        args = argparse.Namespace(action=action, game=game, receipt=receipt, execute=execute,
                                  reviewed_idle=reviewed_idle)
        return batch.step(args, self.root, POLICY, observe=lambda: observed, clock=NOW, cleanup=cleanup)

    def review(self, game, **kwargs):
        data = {"schema": 1, "game": game, "game_day": DAY, "reviewed_at": NOW.isoformat(), "status": "complete",
                "attempts": 1, "actions": ["claimed mail"], "progress": "3/3", "progress_evidence": "proof.json",
                "stamina": {"remaining": 0, "max": 240, "unit": "AP", "evidence": "proof.json"},
                "activity_rewards": {"status": "claimed_all", "detail": "all tiers", "evidence": "proof.json"}}
        data.update(kwargs)
        (self.root / "report.json").write_text(json.dumps(data), encoding="utf-8")
        return data

    def test_sequence_requires_close_then_per_game_delivery(self):
        for game in batch.ORDER:
            ready = self.step("next")[0]
            self.assertEqual(ready["game"], game)
            if game == "azur":
                self.assertIn("大地图找奇波蛋", ready["manual_checklist"][0])
                self.assertNotIn("--execute", ready["plan"])
            else:
                self.assertNotIn("manual_checklist", ready)
            self.review(game)
            blocked = self.step("record", game, "report.json", True,
                                observed={"status": "occupied", "occupancy": [{"game": game}]})
            self.assertEqual(blocked[0]["status"], "handoff_blocked")
            with self.assertRaisesRegex(ValueError, "expected game"):
                self.step("record", "not-current", "report.json", True)
            recorded = self.step("record", game, "report.json", True)[0]
            self.assertEqual(recorded["status"], "report_pending")
            self.assertIn("0/240 AP", recorded["report"])
            self.assertEqual(self.step("next")[0], recorded)
            self.step("reported", game, execute=True)
        self.assertEqual(self.step("next")[0]["status"], "batch_complete")

    def test_incomplete_missing_measurements_not_misrepresented(self):
        self.review("arknights", stamina={"remaining": None, "unit": "理智"})
        with self.assertRaisesRegex(ValueError, "Complete requires"):
            self.step("record", "arknights", "report.json", True)
        self.review("arknights", status="partial", stamina={"remaining": None, "unit": "理智"},
                    activity_rewards={"status": "not_claimed_all", "detail": "80/100", "evidence": "proof.json"})
        output = self.step("record", "arknights", "report.json", True)[0]["report"]
        self.assertIn("未核实", output)
        self.assertIn("未领齐", output)

    def test_blocked_requires_attempt_limit_and_unknown_remains_unknown(self):
        kw = {"status": "blocked", "actions": [], "activity_rewards": {"status": "unknown", "detail": "login"},
              "stamina": {"remaining": None, "unit": "体力"}}
        self.review("arknights", **kw)
        with self.assertRaisesRegex(ValueError, "attempt limit"):
            self.step("record", "arknights", "report.json", True)
        self.review("arknights", attempts=3, **kw)
        self.assertIn("3 次尝试", self.step("record", "arknights", "report.json", True)[0]["report"])

    def test_rejects_wrong_day_and_unsafe_path(self):
        self.review("arknights", game_day="2020-01-01")
        with self.assertRaisesRegex(ValueError, "identity/game day"):
            self.step("record", "arknights", "report.json", True)
        with tempfile.NamedTemporaryFile(suffix=".json") as outsider:
            self.review("arknights", progress_evidence=outsider.name)
            with self.assertRaisesRegex(ValueError, "must stay inside"):
                self.step("record", "arknights", "report.json", True)

    def test_old_artifact_cannot_pass_current_review(self):
        self.review("arknights")
        yesterday = (NOW - dt.timedelta(days=1)).timestamp()
        os.utime(self.root / "proof.json", (yesterday, yesterday))
        with self.assertRaisesRegex(ValueError, "Evidence file is not from the current game day"):
            self.step("record", "arknights", "report.json", True)

    def test_stop_and_worker_prevent_even_reviewed_close(self):
        action = lambda *_: self.fail("unexpected close")
        args = ("close-idle", "gf2", "proof.json", True, True)
        rows = {"status": "occupied", "occupancy": [{"game": "gf2"}, {"game": "worker"}]}
        with self.assertRaisesRegex(ValueError, "active automation worker"):
            self.step(*args, observed=rows, cleanup=action)
        (self.root / "STOP").touch()
        with self.assertRaisesRegex(ValueError, "STOP"):
            self.step(*args, cleanup=action)

    def test_close_only_selected_target_and_check_it_disappeared(self):
        occupied = {"status": "occupied", "occupancy": [{"game": "gf2"}, {"game": "azur"}]}
        after = {"status": "occupied", "occupancy": [{"game": "azur"}]}
        observations = iter([occupied, after])
        args = argparse.Namespace(action="close-idle", game="gf2", execute=True,
                                  reviewed_idle=True, receipt="proof.json")
        def perform(*call):
            self.assertEqual(call, (self.root, "gf2", self.root / "proof.json", [{"game": "gf2"}]))
            return {"status": "guest_stopped"}
        result, code = batch.step(args, self.root, POLICY, observe=lambda: next(observations),
                                  clock=NOW, cleanup=perform)
        self.assertEqual((result["status"], code), ("closed", 0))
        unconfirmed, code = self.step("close-idle", "gf2", "proof.json", True, True,
                                      observed=occupied, cleanup=perform)
        self.assertEqual((unconfirmed["status"], code), ("close_unverified", 2))

    def test_inventory_fails_closed_and_ignores_only_verified_idle_maaend(self):
        empty = lambda *_: []
        self.assertEqual(batch.preflight(lambda: (1, 2, 3), empty, empty)["status"], "unverified")
        hit = lambda *_: [{"name": "maaend", "pid": 321, "session": 1}]
        self.assertEqual(batch.preflight(lambda: (1, 1, 3), hit, empty, lambda _: True)["status"], "clear")
        self.assertEqual(batch.preflight(lambda: (1, 1, 3), hit, empty, lambda _: False)["status"], "occupied")
        sessions = iter([(1, 1, 3), (1, 1, 4)])
        self.assertEqual(batch.preflight(lambda: next(sessions), empty, empty)["status"], "unverified")

    def test_cli_entry_rejects_execute_flag_on_preview(self):
        with patch("builtins.print") as print_result:
            self.assertEqual(batch.main(["preflight", "--execute"]), 2)
            self.assertEqual(json.loads(print_result.call_args.args[0])["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
