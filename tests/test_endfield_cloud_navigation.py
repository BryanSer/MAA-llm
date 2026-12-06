import copy
import json
import os
from datetime import datetime
import sys
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import endfield_cloud_navigation as nav
import endfield_cloud as cloud


class NavigationRecoveryTests(unittest.TestCase):
    @staticmethod
    def trace():
        start = "2026-12-04 12:11:51.287"
        end = "2026-12-04 12:12:20.098"
        ident = {"entry": nav.ENTRY, "uuid": "one", "task_id": 1, "hash": "request"}
        records = [[start, 100, "Tasker.Task.Starting", ident]]
        for action_id, (name, action) in enumerate(nav.NAVIGATION.items(), 1):
            detail = {"task_id": 1, "action_id": action_id, "name": name}
            records.append([start, 100, "Node.Action.Starting", detail])
            records.append([start, 100, "Node.Action.Succeeded", {**detail, "action_details": {"action": action}}])
        records.append([end, 100, "Node.PipelineNode.Failed", {
            "task_id": 1, "name": nav.FAILED_NODE, "reason": "recognition_timeout"}])
        records.append([end, 100, "Tasker.Task.Failed", {**ident, "reason": "recognition_timeout"}])
        return records, datetime.fromisoformat(start).timestamp(), datetime.fromisoformat(end).timestamp()

    def test_navigation_only_has_proof(self):
        nav.validate_trace(*self.trace())

    def test_claim_or_incomplete_trace_refuses_recovery(self):
        events, before, after = self.trace()
        variants = (events[:-1], events[:4]+events[5:], copy.deepcopy(events), copy.deepcopy(events))
        variants[2][-3][3]["name"] = "DijiangRewardsFastCollectProduction"
        variants[3][-1][3]["uuid"] = "different"
        for variant in variants:
            with self.subTest(size=len(variant)):
                with self.assertRaises(ValueError):
                    nav.validate_trace(variant, before, after)

    def test_inventory_recovery_requires_no_combat(self):
        _, before, after = self.trace()
        stamp = datetime.fromtimestamp(before).isoformat()
        ident = {"entry": nav.INVENTORY_ENTRY, "uuid": "one", "task_id": 1, "hash": "request"}
        events = [[stamp, 100, "Tasker.Task.Starting", ident]]
        for action_id, (name, action) in enumerate(nav.INVENTORY_NODES.items(), 1):
            details = {"task_id": 1, "name": name, "action_id": action_id}
            events.append([stamp, 100, "Node.Action.Starting", details])
            events.append([stamp, 100, "Node.Action.Succeeded", {**details, "action_details": {"action": action}}])
        last = {"task_id": 1, "action_id": len(nav.INVENTORY_NODES) + 1, "name": "SyncItemDataRunFull"}
        events.extend([
            [stamp, 100, "Node.Action.Starting", last],
            [stamp, 100, "Node.Action.Failed", {**last, "reason": "action_failed", "action_details": {"action": "Custom"}}],
            [stamp, 100, "Node.PipelineNode.Failed", {"task_id": 1, "name": "SyncItemDataInProgressionTab", "reason": "action_failed"}],
            [stamp, 100, "Tasker.Task.Failed", {**ident, "reason": "action_failed"}],
        ])
        nav.validate_trace(events, before, after, nav.INVENTORY)
        events.insert(-1, [stamp, 100, "Node.Action.Starting",
                          {"task_id": 1, "name": "ProtocolSpaceRewardClaim", "action_id": 99}])
        with self.assertRaises(ValueError):
            nav.validate_trace(events, before, after, nav.INVENTORY)

    def test_reconciled_original_is_retained_and_retry_is_single(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "state").mkdir()
            run = root / "runs" / "first"
            run.mkdir(parents=True)
            events, before, after = self.trace()
            day = "2026-12-04"
            original = cloud.attempt_file(root, day, nav.STEP)
            fields = dict(step=nav.STEP, game_day=day, controller="CloudWeb",
                          commit=cloud.PINS["endfield"][2], entry=nav.ENTRY)
            report = dict(fields, status="failed", run=str(run))
            for key, name, stamp in (("before", "before.png", before), ("after", "after.png", after),
                                     ("request", "request.json", before)):
                file = run / name
                file.write_text(json.dumps(fields) if key == "request" else key, encoding="utf8")
                os.utime(file, (stamp, stamp))
                report[key + "_sha256"] = nav.digest(file)
            original.write_text(json.dumps(report), encoding="utf8")
            self.assertEqual(cloud.prior_attempts(root, day, "visit-friends"), [original])
            marker = {"original_sha256": nav.digest(original), "scope": nav.STEPS[nav.STEP][1], "trace": events}
            nav.proof_file(original).write_text(json.dumps(marker), encoding="utf8")
            self.assertEqual(cloud.prior_attempts(root, day, "visit-friends"), [])
            retry = cloud.active_attempt_file(root, day, nav.STEP)
            self.assertNotEqual(retry, original)
            self.assertTrue(original.exists())
            retry.write_text('{"status":"unknown"}', encoding="utf8")
            self.assertEqual(cloud.prior_attempts(root, day, "visit-friends"), [retry])
            self.assertEqual(cloud.prior_attempts(root, day, nav.STEP), [retry])

    def test_credit_recovery_rejects_any_submitted_action(self):
        _, before, after = self.trace()
        stamp = datetime.fromtimestamp(before).isoformat()
        ident = {"entry": "CreditShoppingShopping", "uuid": "x", "task_id": 1, "hash": "h"}
        rows = [[stamp, 42, "Tasker.Task.Starting", ident]]
        for action_id, node in enumerate(("CreditShoppingShopping", "CreditShoppingScanItem", "CreditShoppingNothingToBuy"), 1):
            scope = {"task_id": 1, "name": node, "action_id": action_id}
            rows.extend([[stamp, 42, "Node.Action.Starting", scope],
                         [stamp, 42, "Node.Action.Succeeded", {**scope, "action_details": {"action": "DoNothing"}}]])
        rows.append([stamp, 42, "Tasker.Task.Succeeded", {**ident, "reason": "completed"}])
        nav.validate_trace(rows, before, after, nav.CREDIT_NOOP)
        rows[-2][3]["action_details"]["action"] = "Click"
        with self.assertRaises(ValueError):
            nav.validate_trace(rows, before, after, nav.CREDIT_NOOP)

    def test_currency_patch_checks_stage_price_and_exact_entry(self):
        patch = nav.currency_entry_patch()["ProtocolSpaceEnterSpace"]
        self.assertEqual(patch["box_index"], 2)
        self.assertIn("40", patch["all_of"][1]["expected"][0])
        self.assertEqual(patch["all_of"][2]["expected"], ["^进入协议空间$"])

    def test_no_global_button_threshold_change(self):
        change = nav.teleport_patch()
        self.assertEqual(set(change), {nav.FAILED_NODE, nav.CLOUD_CONFIRM})
        spec = change[nav.CLOUD_CONFIRM]
        self.assertEqual(spec["max_hit"], 1)
        self.assertEqual(spec["all_of"][-1]["expected"], ["^传送$"])
        self.assertIn("__ScenePrivateMapTeleportConfirm", change[nav.FAILED_NODE]["next"])


if __name__ == "__main__":
    unittest.main()
