import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import endfield_cloud as cloud
import maa_source
import workflow


class SourceCloudTests(unittest.TestCase):
    def test_cloud_support_comes_from_imported_controller_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tasks.json").write_text('{"task":[{"name":"Sell","entry":"sell","controller":'
                                             '["CloudADB" /* "CloudWeb" */]},'
                                             '{"name":"Reward","entry":"reward","description":"https://example.org"}]}')
            rows, _ = maa_source.interface_tasks(root, {"import": ["tasks.json"]}, "CloudWeb")
            self.assertFalse(rows["Sell"]["supported"])
            self.assertTrue(rows["Reward"]["supported"])

    def test_frozen_source_checkout_must_be_its_own_git_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(maa_source, "checkout", return_value=root), patch.object(
                maa_source, "git", side_effect=[maa_source.PINS["endfield"][2], str(root.parent)]
            ):
                with self.assertRaisesRegex(ValueError, "checkout"):
                    maa_source.verify("endfield")

    def test_claim_recognizes_one_button_and_has_no_successor(self):
        index = {"tasks": {"DailyRewards": {"entry": "DailyRewardStart", "supported": True}}}
        entry, options = cloud.request("recover-activity-rewards", index)
        self.assertEqual(options[entry]["next"], ["DailyTaskClaimSingleReward"])
        self.assertEqual(options["DailyTaskClaimSingleReward"], {"max_hit": 1, "next": []})
        self.assertNotIn("DailyRewardStart", options)

    def test_unknown_sell_entry_and_supervised_transfer_cannot_execute(self):
        with self.assertRaisesRegex(ValueError, "reviewed CloudWeb"):
            cloud.request("elastic-sell", {"tasks": {"AutoSell": {"entry": "OtherSellEntry", "supported": False}}})
        with self.assertRaisesRegex(ValueError, "reviewed CloudWeb"):
            cloud.request("transfer-OriginLodespring", {"tasks": {"DeliveryJobs": {"entry": "DeliveryJobsMain", "supported": True}}})

    def test_all_five_depots_have_cloud_journals_without_automatic_input(self):
        from endfield_valley_transfer import NODES, WULING
        for node in NODES | WULING:
            step = {"id": "transfer-" + node, "adapter": "cloud"}
            cmd = workflow.step_command("endfield", step, argparse.Namespace(review="order.json"), "reserve")
            self.assertIn("cloud", cmd)
            self.assertIn("--reserve", cmd)
            with self.assertRaisesRegex(ValueError, "supervised"):
                workflow.step_command("endfield", step, argparse.Namespace(), "execute")

    def test_same_day_old_and_unresolved_attempts_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            day = "2026-11-24"
            old = state / f"endfield-{day}-daily.attempt.json"
            old.touch()
            other = cloud.attempt_file(root, day, "inventory")
            other.write_text('{"status":"unknown"}')
            self.assertEqual(set(cloud.prior_attempts(root, day, "visit-friends")), {old, other})
            other.write_text('{"status":"visually_verified"}')
            self.assertEqual(cloud.prior_attempts(root, day, "visit-friends"), [old])

    def test_terminal_legacy_native_blocks_only_its_actual_scope(self):
        import endfield_mxu_basic as native
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"state").mkdir()
            day = "2026-12-03"
            old = native.native_paths(root, day, "elastic-buy")[-1]
            old.write_text('{"status":"awaiting_visual_verification"}')
            with patch.object(native, "settled_noncombat_attempt", return_value=True):
                self.assertEqual(cloud.prior_attempts(root, day, "safe-maintenance"), [])
                self.assertEqual(cloud.prior_attempts(root, day, "elastic-buy"), [old])
            with patch.object(native, "settled_noncombat_attempt", return_value=False):
                self.assertEqual(cloud.prior_attempts(root, day, "safe-maintenance"), [old])

    def test_gf2_reward_uses_source_and_preserves_explicit_coordinate_caller(self):
        step = {"id":"daily-rewards", "adapter":"gf2-ledger"}
        a = argparse.Namespace(probe_proof="reviewed.json")
        self.assertEqual(workflow.step_command("gf2",step,a,"preview"), ["gf2_source.py","plan"])
        self.assertIn("source-daily-reward", workflow.step_command("gf2",step,a,"execute"))
        a.xy = [15,30]
        self.assertIn("tap", workflow.step_command("gf2",step,a,"execute"))

    def test_cloud_extra_keeps_per_product_scope_and_excludes_pc_hotkeys(self):
        from endfield_extras import cloud_extra_request
        plan, entry, overrides = cloud_extra_request("gift-breeze_of_kjersch", {})
        self.assertEqual((plan["region"], plan["unit"]), ("valleyiv", "breeze_of_kjersch"))
        self.assertTrue(entry)
        self.assertIn("DotGiftQuantitySelection", overrides)
        self.assertNotIn("EnterCameraModeLongPress", overrides)

    def test_old_pc_workflow_cannot_route_endfield_or_break_gf2(self):
        src = workflow.PROJECT / "config.example/daily-workflows.json"
        old = json.loads(src.read_text("utf8"))
        old["games"]["endfield"]["transport"] = "pc"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "workflow.json"
            path.write_text(json.dumps(old))
            with self.assertRaisesRegex(ValueError, "transport=cloud"):
                workflow.load_workflows(path, "endfield")
            self.assertEqual(workflow.load_workflows(path, "gf2")["games"]["gf2"]["transport"], "mumu")

    def test_gift_cannot_be_submitted_without_item_review(self):
        with self.assertRaisesRegex(ValueError, "review"):
            workflow.step_command("endfield", {"id": "gift-breeze_of_kjersch", "adapter": "cloud"},
                                  argparse.Namespace(home_evidence="fake.png"), "execute")


if __name__ == "__main__":
    unittest.main()
