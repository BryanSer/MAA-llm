import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import azur_kibo
import azur_navigation
from azur_map import read_markers, walking_waypoints
from azur_affinity import closest_affinity
from azur_village import local_proof


class KiboTests(unittest.TestCase):
    def test_unreadable_region_does_not_erase_a_snapshot_or_complete_a_map(self):
        atlas = SimpleNamespace(map={"Id":"100000"})
        old = {"previous":{"completed":2,"total":3}}
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            dest = directory/"coverage-100000.json"
            dest.write_text(json.dumps(old), encoding="utf8")
            for observed in ({}, {"region":None}, {"region":{"completed":0,"total":0}}):
                with patch.object(azur_kibo,"map_coverage",return_value=observed):
                    current = azur_kibo.read_coverage_snapshot(None,atlas,directory)
                self.assertFalse(azur_kibo.coverage_complete(current))
                self.assertEqual(json.loads(dest.read_text("utf8")),old)
            done = {"region":{"completed":3,"total":3}}
            with patch.object(azur_kibo,"map_coverage",return_value=done):
                self.assertTrue(azur_kibo.coverage_complete(azur_kibo.read_coverage_snapshot(None,atlas,directory)))
            self.assertEqual(json.loads(dest.read_text("utf8")),done)
    def test_overlapping_nodes_select_exact_item_before_confirming_teleport(self):
        node = {"Name": "弗利斯城·星脉节点", "LandingX": 140, "LandingY": 210, "ArrivalRadius": 15}
        client = Mock()
        observations = iter(("selector", "drawer", "world"))

        def wait_for(test, **_kwargs):
            frame = next(observations)
            self.assertTrue(test(frame))
            return frame

        def text(frame, area):
            if frame == "selector" and area[0] == 120:
                return [{"text": "奇波对决", "center": (350, 360)},
                        {"text": node["Name"], "center": (350, 315)}]
            if frame == "drawer" and area[0] == 1260:
                return [{"text": node["Name"], "center": (1510, 185)},
                        {"text": "传送", "center": (1650, 990)}]
            return []

        client.wait.side_effect = wait_for
        with patch.object(azur_navigation, "world", side_effect=lambda f: f == "world"), \
             patch.object(azur_navigation, "map_title", return_value=True), \
             patch.object(azur_navigation, "words", side_effect=text), \
             patch.object(azur_navigation.time, "sleep"), \
             patch.object(azur_navigation, "position", return_value=([139, 211], 20)):
            result = azur_navigation.finish_node_selection(client, None, node)
        self.assertEqual([a.args[0] for a in client.click.call_args_list], [(350, 315), (1650, 990)])
        self.assertEqual(result["position"], [139, 211])

    def test_live_hint_with_new_guide_evidence_precedes_unvisited_site(self):
        near = {"id": "map/near", "x": 1, "y": 0}
        known = {"id": "map/prior", "x": 40, "y": 10}
        cast = {known["id"]: {"element": "earth", "position": [42, 10], "second": 12}}
        survey = {known["id"]: {"status": "needs_element"}}
        self.assertIs(azur_kibo.next_site([near, known], survey, (0, 0), cast, False), known)
        for status in ("verified", "pending_verification"):
            survey[known["id"]] = {"status": status}
            self.assertIs(azur_kibo.next_site([near, known], survey, (0, 0), cast, True), near)
        survey[known["id"]] = {"status": "observed_no_increment", "element": "earth"}
        self.assertIsNone(azur_kibo.next_site([known], survey, (0, 0), cast, False))

    def test_guide_casts_refine_existing_sites_with_timestamped_nearby_poses(self):
        import math

        sites = {p["id"]: p for map_id in azur_kibo.SCENES for p in azur_kibo.guide_markers(map_id)}
        for key, cast in azur_kibo.guide_casts().items():
            with self.subTest(key=key):
                site = sites[key]
                self.assertGreaterEqual(cast["second"], 0)
                self.assertLess(math.dist(cast["position"], (site["x"], site["y"])), 65.2)
                if "element" in cast:
                    self.assertIn(cast["element"], azur_kibo.ELEMENTS)
                    self.assertEqual(site["element"], cast["element"])

    def test_survey_defers_empty_site_without_an_altitude_sweep(self):
        atlas = SimpleNamespace(map={"Id": "100000"})
        marker = {"id": "100000/test", "x": 0, "y": 0}
        with (
            patch.dict(sys.modules, {"azp": SimpleNamespace(minimap=Mock()), "numpy": Mock()}),
            patch.object(azur_navigation, "position", return_value=([5, 0], 30)),
            patch.object(azur_navigation, "field"),
            patch.object(azur_navigation, "stable_field"),
            patch.object(azur_navigation, "minimap_position", return_value=None),
            patch.object(azur_navigation, "observed_hud", return_value={"is_flying": True}),
            patch.object(azur_navigation, "face_puzzle", return_value=False),
            patch.object(azur_navigation, "visible_puzzle_symbols", return_value=[]) as symbols,
            patch.object(azur_navigation, "probe_height") as height,
            patch.object(azur_navigation, "output"),
        ):
            status = azur_navigation.approach(Mock(), atlas, marker, hint=lambda _: False,
                                               survey_pass=True)
            self.assertEqual(status, "no_symbol_at_site")
            self.assertEqual(symbols.call_count, 2)
            height.assert_not_called()

    def test_investigation_keeps_submitted_or_changed_region_unattributed(self):
        client = Mock()
        marker = {"id": "100000/p1-1"}
        record = {"status": "observed_no_increment", "before": {"completed": 3, "total": 9},
                  "region": "甲区", "cast": {"cast_dispatched": True}, "investigated": True}
        with tempfile.TemporaryDirectory() as folder, patch.object(
            azur_kibo, "runtime_root", return_value=Path(folder)
        ):
            path = Path(folder) / "state/azur-kibo/100000-p1-1.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(azur_kibo.investigate(client, None, marker), record)
            del record["investigated"]
            path.write_text(json.dumps(record), encoding="utf-8")
            counter = {"region": "甲区", "kibo_puzzles": {"completed": 4, "total": 9}}
            with patch.object(azur_kibo, "panel", return_value=(None, counter)):
                with self.assertRaisesRegex(RuntimeError, "unchanged counter"):
                    azur_kibo.investigate(client, None, marker)
            self.assertEqual(json.loads(path.read_text("utf-8")), record)
            client.key.assert_not_called()

    def test_teleport_falls_back_only_before_submission(self):
        nodes = [
            {"Name": name, "ArrivalMapId": "A", "LandingX": x, "LandingY": 0}
            for name, x in (("near", 2), ("far", 20))
        ]
        atlas = SimpleNamespace(map={"Id": "A", "Teleports": nodes})
        client = Mock()
        with patch.object(azur_navigation, "output"), patch.object(
            azur_navigation, "travel_to_node",
            side_effect=[azur_navigation.WaypointUnavailable("icon missing"), {"node": "far"}],
        ) as travel:
            self.assertEqual(azur_navigation.travel(client, atlas, (0, 0)), {"node": "far"})
            self.assertEqual([call.args[2] for call in travel.call_args_list], nodes)
        with patch.object(azur_navigation, "travel_to_node", side_effect=RuntimeError("landing unknown")) as travel:
            with self.assertRaisesRegex(RuntimeError, "landing unknown"):
                azur_navigation.travel(client, atlas, (0, 0))
            self.assertEqual(travel.call_count, 1)

    def test_flight_oscillation_stops_without_backwards_input(self):
        client = Mock()
        atlas = SimpleNamespace(map={"Id": "100000"})
        marker = {"id": "100000/test", "x": 0, "y": 0}
        modules = {
            "azp": SimpleNamespace(minimap=Mock(estimate_player_heading=lambda _: 0)),
            "numpy": Mock(),
        }
        poses = [([distance, 0], 40) for distance in (50, 54, 50, 54)]
        with (
            patch.dict(sys.modules, modules),
            patch.object(azur_navigation, "position", side_effect=poses),
            patch.object(azur_navigation, "minimap_position", return_value=None),
            patch.object(azur_navigation, "field"),
            patch.object(azur_navigation, "stable_field"),
            patch.object(azur_navigation, "observed_hud", return_value={"is_flying": True}),
            patch.object(azur_navigation, "rise", return_value=False),
            patch.object(azur_navigation, "record_blocked_direction") as record,
            patch.object(azur_navigation, "open_map"),
            patch.object(azur_navigation, "terrain_waypoints", return_value=[]),
            patch.object(azur_navigation, "output"),
            patch.object(azur_navigation.time, "sleep"),
        ):
            self.assertEqual(azur_navigation.approach(client, atlas, marker), "approach_stalled")
        self.assertEqual(client.backend.hold_keys.call_count, 3)
        record.assert_called_once_with("100000", [54, 0], (0, 0))
        for call in client.backend.hold_keys.call_args_list:
            keys, duration = call.args
            self.assertEqual(keys, ["w"])
            self.assertLessEqual(duration, 0.65)

    def test_cloud_rechecks_client_size_before_sending_coordinates(self):
        client = azur_kibo.Cloud.__new__(azur_kibo.Cloud)
        client.guard = None
        client.backend = Mock()
        client.window = SimpleNamespace(hwnd=11, pid=12, width=1280, height=720)
        current = SimpleNamespace(hwnd=11, pid=12, width=0, height=0)
        client.backend.find_window.return_value = current
        with self.assertRaisesRegex(RuntimeError, "client area"):
            client.click((960, 540))
        client.backend.click.assert_not_called()
        current.width, current.height = 1920, 1080
        client.click((960, 540))
        client.backend.click.assert_called_once_with(960, 540, gw=current)

    def test_village_accepts_new_pickup_only_with_same_pose_and_cleared_hint(self):
        before = {"position": [921, 735], "q_hint": True}
        after = {"position": [923, 735], "q_hint": False}
        self.assertTrue(local_proof(before, after, ["测试道具×1"], False, 2))
        self.assertFalse(local_proof(before, after, [], False, 4))
        self.assertFalse(local_proof(before, after, ["测试道具×1"], False, 1))
        self.assertFalse(local_proof(before, {**after, "q_hint": True}, [], True, 2))
        self.assertFalse(
            local_proof(before, {**after, "position": [990, 735]}, [], True, 3)
        )
        self.assertFalse(local_proof({**before, "q_hint": False}, after, [], True, 3))

    def test_village_recorded_walk_uses_corners_in_both_directions(self):
        walks = [[[0, 0], [0, 100], [100, 100], [100, 0]]]
        self.assertEqual(
            walking_waypoints((0, 0), (100, 0), walks), [[0, 100], [100, 100]]
        )
        self.assertEqual(
            walking_waypoints((100, 0), (0, 0), walks), [[100, 100], [0, 100]]
        )

    def test_tall_nearby_mechanism_and_ambiguous_elemental_badges(self):
        tall = ({"diameter": 19, "x": 608, "y": 115, "element": "light"}, 1, None)
        distant = ({"diameter": 12, "x": 650, "y": 380, "element": "grass"}, 0, None)
        self.assertEqual(closest_affinity([distant, tall]), tall)
        other_near = ({**distant[0], "diameter": 19}, 0, None)
        self.assertIsNone(closest_affinity([other_near, tall]))

    def test_sweep_preview_needs_no_cloud_or_assets(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
        ):
            self.assertEqual(azur_kibo.main(["sweep"]), 0)
        self.assertIs(json.loads(stdout.getvalue())["input_sent"], False)

    def test_count_requires_same_region_same_total_and_exactly_one_more(self):
        def panel(region, completed, total):
            return {
                "ok": True,
                "region": region,
                "kibo_puzzles": {"completed": completed, "total": total},
            }

        old = panel("甲区", 8, 20)
        self.assertTrue(azur_kibo.verified_increment(old, panel("甲区", 9, 20)))
        for after in [
            old,
            panel("乙区", 9, 20),
            panel("甲区", 9, 21),
            panel("甲区", 10, 20),
            {"ok": False},
        ]:
            with self.subTest(after=after):
                self.assertFalse(azur_kibo.verified_increment(old, after))

    def test_only_world_kibo_points_have_persistent_scene_scoped_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "markers_200.json"
            marker = {"t": 7, "sub": 2, "id": 5, "x": 3, "y": 7, "n": "花苞"}
            path.write_text(
                json.dumps([marker, {**marker, "sub": 1}]), encoding="utf-8"
            )
            points = read_markers(folder, "200000")
            self.assertEqual([p["id"] for p in points], ["200000/5"])
            for rows in (
                [marker, marker],
                [{**marker, "id": "../5"}],
                [{**marker, "x": 9000}],
            ):
                path.write_text(json.dumps(rows), encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_markers(folder, "200000")

    def test_stored_cast_survives_failed_after_panel_and_is_not_replayed(self):
        before = {
            "ok": True,
            "region": "甲区",
            "kibo_puzzles": {"completed": 2, "total": 14},
        }
        dispatch = Mock(return_value={"ok": True, "cast_dispatched": True})
        azp = SimpleNamespace(
            actions=SimpleNamespace(kibo_puzzle=dispatch),
            ocr_tpl=SimpleNamespace(read_interact_prompt=lambda frame: {"options": []}),
        )
        modules = {
            "azp": azp,
            "azp.vision": SimpleNamespace(mask_uid_image=lambda *args: None),
            "azp.kibo_wheel": SimpleNamespace(
                inspect_wheel=lambda f: {"ok": True, "elements": {"grass": (1, 2)}}
            ),
        }

        def approach(client, atlas, marker, on_arrival, survey_pass=False):
            on_arrival()
            return "hint"

        marker = {"id": "101000/q82", "kind": "攻略奇波点"}
        client = Mock()
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, modules))
            stack.enter_context(
                patch.object(azur_kibo, "runtime_root", return_value=Path(folder))
            )
            stack.enter_context(
                patch.object(azur_kibo, "approach", side_effect=approach)
            )
            stack.enter_context(
                patch.object(
                    azur_kibo,
                    "panel",
                    side_effect=[(object(), before), RuntimeError("offline")],
                )
            )
            stack.enter_context(patch.object(azur_kibo, "world", return_value=True))
            stack.enter_context(patch.object(azur_kibo, "kibo_hint", return_value=True))
            stack.enter_context(patch.object(azur_kibo, "words", return_value=[]))
            stack.enter_context(
                patch.object(azur_kibo, "close_receipt_point", return_value=None)
            )
            stack.enter_context(patch.object(azur_kibo.time, "sleep"))
            with self.assertRaisesRegex(RuntimeError, "offline"):
                azur_kibo.solve(client, None, marker, "grass")
            record = json.loads(
                (Path(folder) / "state/azur-kibo/101000-q82.json").read_text()
            )
            self.assertTrue(record["cast"]["cast_dispatched"])
            self.assertEqual(record["status"], "pending_verification")
            next_run = azur_kibo.solve(client, None, marker, "grass")
            self.assertTrue(next_run["previous_attempt"])
            dispatch.assert_called_once()

    def test_later_regional_increase_stays_unattributed_on_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder) / "site.json"
            record.write_text(
                json.dumps(
                    {
                        "status": "pending_verification",
                        "region": "甲区",
                        "before": {"completed": 0, "total": 14},
                        "evidence": folder,
                    }
                )
            )
            panel = {"region": "甲区", "kibo_puzzles": {"completed": 1, "total": 14}}
            with (
                patch.dict(
                    sys.modules,
                    {"azp.vision": SimpleNamespace(mask_uid_image=lambda *args: None)},
                ),
                patch.object(azur_kibo, "panel", return_value=(None, panel)),
            ):
                result = azur_kibo.reconcile(None, record)
            self.assertEqual(result["status"], "pending_verification")
            self.assertEqual(result["after"]["completed"], 1)

    def test_guide_ids_are_unique_within_each_map(self):
        for scene in azur_kibo.SCENES:
            rows = azur_kibo.guide_markers(scene)
            ids = [p["id"] for p in rows]
            self.assertEqual(len(ids), len(set(ids)))
            for row in rows:
                self.assertTrue(row["id"].startswith(scene + "/"))
                self.assertTrue(
                    all(
                        0 <= row[c] < (2048 if scene == "200000" else 8192)
                        for c in ("x", "y")
                    )
                )


if __name__ == "__main__":
    unittest.main()
