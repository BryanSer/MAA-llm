import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import azur_workflow
from azur import DAILY, WORLD
from azur.seeds import offers, seed_name, validate_quote
from azur.session import Sighting, Watch, connect
from azur.state import Journal, status, stops
from azur.world import explore, reach_scan_waypoint, visit
from azur.daily_tasks import free_gift


class AzurWorkflowTest(unittest.TestCase):
    def test_blank_preset_can_be_on_a_different_scroll_page(self):
        import importlib.util
        if not all(importlib.util.find_spec(lib) for lib in ("cv2", "numpy")):
            self.skipTest("requires OpenCV and NumPy")
        import numpy as np
        from azur_flight_trial import roster_list_proof
        rng = np.random.default_rng(8)
        selected = np.zeros((720, 1280, 3), dtype=np.uint8)
        reference = selected.copy()
        for columns, radius, companions in (((103, 258, 414), 14, False), ((169, 324, 480), 12, True)):
            shape = (2*radius+1, 2*radius+1, 3)
            blank = rng.integers(0, 256, shape, dtype=np.uint8)
            for x in columns:
                crop = np.s_[256-radius:257+radius, x-radius:x+radius+1]
                reference[crop] = blank
                selected[crop] = blank if companions else rng.integers(0, 256, shape, dtype=np.uint8)
        def verified():
            return roster_list_proof(selected, 200, 200, reference_rgb=reference, allow_third=True)["ok"]
        self.assertTrue(verified())
        selected[244:269, 157:182] = 0
        self.assertFalse(verified())

    def test_scan_waypoint_uses_world_metres_and_confirms_on_big_map(self):
        from azur_flight_scan import SCENES
        with patch("azur.world.approach", return_value="arrived") as walk, \
                patch("azur.world.position", side_effect=[([19, 20], 50), ([12, 20], 61)]), \
                patch("azur.world.field"):
            result = reach_scan_waypoint(Mock(), Mock(), {"x": 10, "y": 20}, SCENES["101000"], Mock())
            self.assertEqual(result, "arrived")
            self.assertEqual(walk.call_count, 2)
            self.assertAlmostEqual(walk.call_args.kwargs["position_radius_px"], 2*8192/2500)

    def test_preview_and_status_never_connect_or_create_state(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp):
            for action, stages in (("daily", DAILY), ("world", WORLD)):
                for stage in stages:
                    report, code = azur_workflow.main([action, "--stage", stage])
                    self.assertEqual((code, report["input_sent"], report["stages"]), (0, False, [stage]))
            self.assertFalse(azur_workflow.main(["status"])[0]["stopped"])
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_old_stop_precedes_any_live_import(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp):
            marker = stops(Path(tmp))[1]
            marker.parent.mkdir(parents=True)
            marker.write_text("existing pause")
            with self.assertRaisesRegex(RuntimeError, "STOP"), connect(True):
                self.fail("connected")
            self.assertEqual(marker.read_text(), "existing pause")

    def test_airborne_preflight_checks_landing_before_opening_formation(self):
        from azur.rare import verify_pair
        with patch("azur.rare.field"), patch("azur.rare.observed_hud") as hud, \
                patch("azur.rare.position", return_value=([10, 20], 25)), \
                patch("azur.rare.travel", return_value={"position": [40, 55]}) as travel:
            hud.side_effect = [{"is_flying": True, "in_combat": False, "hazard_vignette": False},
                               {"is_flying": True, "in_combat": True, "hazard_vignette": False}]
            client, atlas = Mock(), Mock()
            with self.assertRaisesRegex(RuntimeError, "Safe ground"):
                verify_pair(client, atlas)
            travel.assert_called_once_with(client, atlas, [10, 20])
            client.key.assert_not_called()

    def test_real_cloud_badges_do_not_infer_a_leader_while_all_are_dim(self):
        from azur.rare import badge_leader, parse_max_hp
        self.assertIsNone(badge_leader((70.38, 66.86, 78.91)))
        self.assertEqual(badge_leader((52.88, 159.20, 150.90)), 1)
        self.assertEqual(badge_leader((136.49, 63.52, 158.14)), 2)
        self.assertEqual(badge_leader((126, 62, 0)), 2)
        self.assertEqual(parse_max_hp("234542345"), 2345)
        self.assertEqual(parse_max_hp("1500/2345"), 2345)
        self.assertEqual(parse_max_hp("2345123号5", (2345, 3210)), 2345)
        self.assertIsNone(parse_max_hp("2345123号5"))
        self.assertIsNone(parse_max_hp("234512335", (2345, 3210)))
        self.assertIsNone(parse_max_hp("2345"))
        self.assertIsNone(parse_max_hp("3000/2345"))

    def test_interrupted_purchase_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch("azur.state.frame_file"):
            ledger = Journal("daily-example", Path(tmp))
            with self.assertRaises(OSError):
                ledger.submit("seed/item", object(), Mock(side_effect=OSError("lost window")))
            again = Journal("daily-example", Path(tmp))
            with self.assertRaisesRegex(RuntimeError, "Unresolved"):
                again.submit("seed/item", None, Mock())

    def test_sighting_blocks_during_menu_and_records_same_frame_position(self):
        import types
        # Keep the orchestration test runnable in standard-library-only environments.
        array = types.SimpleNamespace(asarray=lambda im: im)
        frame = Mock()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, numpy=array), \
                patch("azur.session.world", return_value=True), \
                patch("azur.session.frame_file") as save, patch("azur_navigation.minimap_position") as locate:
            root = Path(tmp)
            detector = Mock()
            detector.find.return_value = {"source": "field_exclamation", "bbox": [1, 2, 3, 4]}
            watch = Watch(root, detector)
            atlas = Mock()
            atlas.map = {"Id": "101000"}
            watch.fix(atlas, (40, 50))
            xy = Mock()
            xy.tolist.return_value = [41, 52]
            locate.return_value = (xy, 12, None)
            actions = []
            def menu(im):
                folder = Path(status(root)["latest_sighting"]["evidence"])
                self.assertTrue(stops(root)[1].is_file())
                save.assert_called_once_with(frame, folder / "hit.png")
                self.assertEqual(status(root)["latest_sighting"]["screenshot"], str(folder / "hit.png"))
                with self.assertRaises(Sighting):
                    watch.observe(im, lambda: self.fail(), lambda _: self.fail())
                actions.append("menu")
                return False
            with self.assertRaises(Sighting):
                watch.observe(frame, lambda: actions.append("release"), menu)
            self.assertEqual(actions, ["release", "menu"])
            event = status(root)["latest_sighting"]
            self.assertEqual(event["player_at_sighting"]["atlas_xy"], [41, 52])
            self.assertEqual(event["last_player_fix"]["atlas_xy"], [40, 50])
            self.assertFalse(event["menu_confirmed"])
            save.assert_called_once()

    def test_patrol_does_not_save_a_normal_frame_or_an_icon_on_an_unconfirmed_screen(self):
        import types
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, numpy=types.SimpleNamespace(asarray=lambda im: im)), \
                patch("azur.session.world", return_value=False), patch("azur.session.frame_file") as save:
            detector = Mock()
            detector.find.side_effect = [None, {"source": "field_exclamation"}]
            watch = Watch(Path(tmp), detector)
            release, menu = Mock(), Mock()
            watch.observe(Mock(), release, menu)
            release.assert_not_called()
            with self.assertRaises(Sighting):
                watch.observe(Mock(), release, menu)
            release.assert_called_once()
            menu.assert_not_called()
            save.assert_not_called()

    def test_close_after_share_only_targets_the_same_latest_sighting_once(self):
        from azur.handoff import close_after_share
        from runner import atomic_json
        with tempfile.TemporaryDirectory() as tmp, patch("azur.handoff._close", return_value={"status": "closed"}) as close:
            root = Path(tmp)
            event_id = "a"*32
            folder = root / "evidence/azur/sightings" / event_id
            folder.mkdir(parents=True)
            image = folder / "hit.png"
            image.touch()
            atomic_json(root / "state/azur/latest-sighting.json",
                        {"id": event_id, "screenshot": str(image), "time": "stamp", "window": {"hwnd": 101}})
            self.assertEqual(close_after_share(root, event_id)["status"], "preview")
            with self.assertRaises(RuntimeError):
                close_after_share(root, "b"*32, True)
            stop = stops(root)[1]
            stop.parent.mkdir(parents=True)
            stop.write_text("Rare Kibo candidate at stamp\n", encoding="utf-8")
            close.assert_not_called()
            for _ in range(2):
                self.assertEqual(close_after_share(root, event_id, True)["status"], "closed")
            close.assert_called_once()

    def test_seed_offers_pair_rows_and_reject_non_seed_details(self):
        rows = [("金麦种子*10", (359, 282)), ("本日限购：25", (358, 409)), ("10", (361, 458)),
                ("新月薯种子*10", (538, 282)), ("本日限购：15", (538, 409)), ("40", (540, 458)),
                ("种子礼盒", (715, 282)), ("本日限购：8", (714, 409)), ("50", (718, 458)),
                ("果树种子", (359, 517)), ("50000", (359, 691))]
        a, b = offers(rows)
        self.assertEqual([(x["name"], x["stock"], x["price"]) for x in (a, b)],
                         [("金麦种子", 25, 10), ("新月薯种子", 15, 40)])
        self.assertIsNone(seed_name("种子兑换券"))
        q = {"name": "金麦种子", "quantity": 2, "cost": 20, "balance": 24, "button": (40, 30)}
        self.assertTrue(validate_quote(q, a, 2))
        for field, value in (("quantity", 3), ("name", "新月薯种子"), ("cost", 2), ("balance", 19),
                             ("button", None)):
            self.assertFalse(validate_quote({**q, field: value}, a, 2))

    def test_paid_gift_slot_never_clicked(self):
        frame = object()
        client = Mock()
        client.wait.side_effect = lambda predicate, **kw: frame if predicate(frame) else self.fail()
        def point(_im, group, key, roi=None):
            return (900, 180) if key in ("title", "close", "featured-tab-selected", "limited-tab",
                                         "selected-marker", "price-yuan") else None
        with tempfile.TemporaryDirectory() as tmp, patch("azur.daily_tasks.enter", return_value=frame), \
                patch("azur.daily_tasks.point", side_effect=point), patch("azur.daily_tasks.exit_to_field"):
            result = free_gift(client, Journal("day", Path(tmp)))
        self.assertEqual(result["status"], "nothing_available")
        client.click.assert_not_called()

    def test_explicit_world_run_returns_pause_without_scheduling_other_tasks(self):
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp), \
                patch("azur.session.connect", return_value=nullcontext(Mock())), \
                patch("azur.world.explore", side_effect=Sighting("candidate")) as stage, \
                patch("azur.handoff.close_finished_patrol") as close:
            result, code = azur_workflow.main(["world", "--stage", "rare", "--close-on-finish", "--execute"])
        self.assertEqual((code, result["status"]), (3, "paused"))
        self.assertEqual(stage.call_count, 1)
        close.assert_not_called()

    def test_normal_rare_patrol_can_close_without_a_screenshot(self):
        from contextlib import nullcontext
        with patch("azur.session.connect", return_value=nullcontext(Mock())), \
                patch("azur.world.explore", return_value={"status": "route_traversed"}), \
                patch("azur.handoff.close_finished_patrol", return_value={"status": "closed"}) as close:
            result, code = azur_workflow.main(["world", "--stage", "rare", "--map", "101000",
                                               "--close-on-finish", "--execute"])
        self.assertEqual((code, result["window_close"]["status"]), (0, "closed"))
        close.assert_called_once()

    def test_no_replay_of_unknown_chest_or_unsupported_challenge(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp), \
                patch("azur.world.Atlas"), patch("azur.world.sites") as sites, patch("azur.world.open_map") as open_map:
            sites.return_value = [{"id": "100000/1", "kind": "战斗挑战"}]
            client = Mock()
            report = explore(client, "100000", "challenge")
            self.assertEqual(report["sites"], {"unsupported": 1})
            from runner import game_day
            Journal("world").save(f"chest/{game_day()}/100000/1", status="unknown")
            report = explore(client, "100000", "chest")
            self.assertEqual(report["sites"], {"unknown": 1})
            open_map.assert_not_called()

    def test_wumi_requires_same_region_and_exact_increment(self):
        with tempfile.TemporaryDirectory() as tmp, patch("azur.state.frame_file"), \
                patch("azur_cloud.close_receipt_point", return_value=None), \
                patch("azur.world.prompt", return_value=True), patch("azur.world.approach") as approach, \
                patch("azur.world.panel") as panel:
            approach.side_effect = lambda *a, on_arrival, **kw: (on_arrival(), "hint")[1]
            ledger = Journal("world", Path(tmp))
            def counted(region, n):
                return Mock(), {"region": region, "wumi": {"completed": n, "total": 10}}
            for index, (region, n, expected) in enumerate([("甲地", 4, "verified"), ("乙地", 4, "unknown"),
                                                          ("甲地", 3, "unknown"), ("甲地", 5, "unknown")]):
                panel.side_effect = [counted("甲地", 3), counted(region, n)]
                p = {"id": str(index), "x": 2, "y": 3, "kind": "发现乌咪"}
                self.assertEqual(visit(Mock(), Mock(), "wumi", p, ledger, p["id"])["status"], expected)
