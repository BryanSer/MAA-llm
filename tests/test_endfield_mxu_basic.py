import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import endfield_mxu_basic as m


class TestMXUBasic(unittest.TestCase):
    def test_two_allowlisted_tasks_and_disabled_resource_actions(self):
        collect, reward = m.tasks()
        self.assertEqual([collect["entry"], reward["entry"]], ["DijiangRewards", "DailyRewardStart"])
        c, r = map(lambda task: json.loads(task["pipeline_override"]), (collect, reward))
        for key in ("RecoveryEmotionMain","ReceptionRoomMain","MFGCabinMain","GrowthChamberMain",
                    "ReceptionRoomStartExchange","ReceptionRoomSetCluesQuickAdd"):
            self.assertIs(c[key]["enabled"], False)
        for key in ("DailyTaskUpgradeWeapon","DailyTaskCreation","DailyTaskAssemble","DailyTaskLevelUpOperator"):
            self.assertIs(r[key]["enabled"], False)

    def test_no_replay_after_other_or_ambiguous_current_day_attempt(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            state = root / "state"
            state.mkdir()
            (state / "endfield-2026-11-28-rewards.attempt.json.rejected").write_text("{}")
            with self.assertRaises(RuntimeError):
                m.guard(root, "2026-11-28")
            self.assertEqual(m.guard(root, "2026-11-29").parent, state)
            (root / "STOP").touch()
            with self.assertRaises(RuntimeError):
                m.guard(root, "2026-11-29")

    def test_native_scope_blocks_own_and_legacy_receipts(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            day = "2026-12-02"
            phase = "environment-monitoring"
            own, legacy = m.native_paths(root, day, phase)
            own.parent.mkdir()
            self.assertEqual(m.native_ledger(root, day, phase), legacy)
            for receipt in (own.with_suffix(".json.interrupted"), legacy):
                receipt.touch()
                with self.assertRaisesRegex(RuntimeError, "no automatic replay"):
                    m.native_ledger(root, day, phase)
                receipt.unlink()

    def test_refuses_unknown_release(self):
        with tempfile.TemporaryDirectory() as path:
            p = Path(path)
            (p / "interface.json").write_text('{"version":"v3.4.0"}')
            with self.assertRaisesRegex(RuntimeError, "Unknown MaaEnd"):
                m.validate_app(p)
            (p / "interface.json").write_text('{"version":"v3.3.0"}')
            with self.assertRaisesRegex(RuntimeError, "Unreviewed installed file"):
                m.validate_app(p)

    def test_wrong_task_ids_do_not_pass(self):
        tasks = m.tasks()
        ids = [1001, 1002]
        state = {"is_running": False, "task_run_state": {
            "pending_task_ids": ids, "overall_status": "Succeeded",
            "mappings": {str(i): t["selected_task_id"] for i,t in zip(ids,tasks)},
            "statuses": {t["selected_task_id"]: "succeeded" for t in tasks},
        }}
        self.assertTrue(m.validate_response(state, {"taskIds": ids}, tasks))
        self.assertFalse(m.validate_response(state, {"taskIds": ids[::-1]}, tasks))
        self.assertFalse(m.validate_response(state, {"taskIds": [True, 1002]}, tasks))


    def test_inventory_requires_exact_successful_own_maintenance(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            s = root / "state"; s.mkdir()
            day = "2026-11-28"
            ledger = s / f"endfield-{day}-safe-maintenance.attempt.json"
            run = root / "runs" / "run"; run.mkdir(parents=True)
            ledger.write_text(json.dumps({"run_dir":str(run)}))
            r = {"game":"endfield","phase":m.PHASE,"game_day":day,"maa_version":m.VERSION,
                 "framework_version":m.FRAMEWORK,"automation_succeeded":False,"safety_errors":[]}
            summary = run / "summary.json"
            summary.write_text(json.dumps(r))
            with self.assertRaises(RuntimeError):
                m.guard(root,day,m.INVENTORY)
            r["automation_succeeded"] = True
            summary.write_text(json.dumps(r))
            self.assertEqual(m.guard(root,day,m.INVENTORY).name,f"endfield-{day}-inventory.attempt.json")
            (s / f"endfield-stock-{day}-buy.attempt.json").touch()
            with self.assertRaises(RuntimeError):
                m.guard(root,day,m.INVENTORY)

    def test_inventory_allows_only_exact_digest_bound_settled_noncombat(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            today = "2026-12-02"
            state = root / "state"
            state.mkdir()
            runs = root / "runs"
            base = runs / "maintenance"
            base.mkdir(parents=True)
            (state / f"endfield-{today}-safe-maintenance.attempt.json").write_text(json.dumps({"run_dir":str(base)}))
            (base / "summary.json").write_text(json.dumps({
                "game":"endfield","phase":m.PHASE,"game_day":today,"maa_version":m.VERSION,
                "framework_version":m.FRAMEWORK,"automation_succeeded":True,"safety_errors":[]}))
            phase = "environment-monitoring"
            receipt = m.native_paths(root, today, phase)[-1]
            result = runs / "monitor"
            result.mkdir()
            summary = result / "summary.json"
            key = "daily-environment-monitoring"
            summary.write_text(json.dumps({
                "game":"endfield","phase":phase,"game_day":today,"maa_version":m.VERSION,
                "framework_version":m.FRAMEWORK,"status":"awaiting_visual_verification",
                "automation_succeeded":True,"safety_errors":[],"response":{"taskIds":[123]},
                "state":{"is_running":False,"task_run_state":{"overall_status":"Succeeded",
                    "pending_task_ids":[123],"mappings":{"123":key},"statuses":{key:"succeeded"}}}}))
            link = {"run_dir":str(result),"phase":phase,"game_day":today,
                    "status":"awaiting_visual_verification","summary_sha256":m.digest(summary)}
            receipt.write_text(json.dumps(link))
            self.assertEqual(m.guard(root, today, m.INVENTORY).name, f"endfield-{today}-inventory.attempt.json")
            unknown = state / f"endfield-{today}-inventory.attempt.json.rejected"
            unknown.touch()
            with self.assertRaises(RuntimeError):
                m.guard(root, today, m.INVENTORY)
            unknown.unlink()
            receipt.write_text(json.dumps(dict(link, status="submitting")))
            with self.assertRaises(RuntimeError):
                m.guard(root, today, m.INVENTORY)
            receipt.write_text(json.dumps(link))
            summary.write_text(summary.read_text() + " ")
            with self.assertRaises(RuntimeError):
                m.guard(root, today, m.INVENTORY)


    def test_world_hud_allows_only_optional_region_shortcut_to_be_absent(self):
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            ref = folder / "reviewed.png"
            actual = folder / "live.png"
            im = Image.new("RGB", (1280,720))
            draw = ImageDraw.Draw(im)
            for x,y in ((181,22),(224,26),(927,31),(976,32),(1028,31),(1118,30),(1218,20)):
                draw.rectangle((x,y,x+9,y+9), fill="white")
            im.save(ref)
            im.save(actual)
            m.match_world(actual, ref)
            im2 = im.copy()
            ImageDraw.Draw(im2).rectangle((273,27,282,36), fill="white")
            im2.save(actual)
            with self.assertRaisesRegex(RuntimeError, "World HUD"):
                m.match_world(actual, ref)
            ImageDraw.Draw(im).rectangle((181,22,190,31), fill="black")
            im.save(actual)
            with self.assertRaisesRegex(RuntimeError, "World HUD"):
                m.match_world(actual, ref)


    def test_combat_removes_stale_nodes_and_turns_off_spending(self):
        from unittest.mock import patch
        old = {"entry":"ProtocolSpaceSchedule","options":{"ProtocolSpaceMode":"TargetInventory",
               "ProtocolSpaceObtainModeClaim":"ObtainScaling1","ProtocolSpaceUseSpMedication":"EndTask"},
               "pipeline_override":json.dumps([{"ProtocolSpaceTouchExitTouchRetry":{"key":70},
                   "ProtocolSpaceTouchExitTouch":{"key":70}}])}
        with patch.object(m, "digest",side_effect=[m.INVENTORY_POLICY_HASH,m.INVENTORY_DEFINITION_HASH]), \
             patch.object(m, "config",return_value=old):
            f, r = m.inventory_tasks(Path("example"),Path("example"))
        parts = json.loads(f["pipeline_override"])
        self.assertFalse(any("ProtocolSpaceTouchExitTouchRetry" in p for p in parts))
        self.assertIs(parts[-1]["ProtocolSpaceRewardUsePermit"]["enabled"],False)
        self.assertIs(parts[-1]["AutoUseSpMedicationInPrepareWithAnchor"]["enabled"],False)
        self.assertIs(json.loads(r["pipeline_override"])["DailyEventRewardSub"]["enabled"],False)
