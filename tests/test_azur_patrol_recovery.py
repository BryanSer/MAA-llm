import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import azur_workflow
from azur.rare import Refresh, open_formation
from azur.session import Watch, connect
from azur.state import patrol_status, read, stops
from azur.world import search_lanes
from azur_cloud import InputPaused, ScreenTimeout, check_input_pause
from azur_flight_scan import Patrol, ScanRoute, SCENES
from azur_navigation import finish_node_selection
from runner import atomic_json


class PatrolRecoveryTests(unittest.TestCase):
    def test_slow_teleport_observes_without_resubmitting(self):
        client = Mock()
        node = {"Name": "城邦·简易节点", "LandingX": 100, "LandingY": 200, "ArrivalRadius": 15}
        labels = [{"text": "城邦", "center": (1510, 185)}, {"text": "传送", "center": (1650, 990)}]
        client.wait.side_effect = ["drawer", ScreenTimeout("world"), "world"]
        with patch("azur_navigation.words", return_value=labels), patch("azur_navigation.time.sleep"), \
                patch("azur_navigation.position", return_value=([102, 202], 50)):
            self.assertEqual(finish_node_selection(client, None, node)["position"], [102, 202])
        client.click.assert_called_once_with((1650, 990))

    def test_formation_reuses_the_verified_landing(self):
        client, atlas = Mock(), Mock()
        clear = {"is_flying": True, "in_combat": False, "hazard_vignette": False}
        with patch("azur.rare.field"), patch("azur.rare.observed_hud", side_effect=[clear, dict(clear, is_flying=False)]), \
                patch("azur.rare.travel") as transfer, patch("azur.rare.position") as locate:
            open_formation(client, atlas, landing={"position": [19, 29]}, destination=[100, 110])
        transfer.assert_not_called()
        locate.assert_not_called()
        client.watch.fix.assert_called_once_with(atlas, [19, 29])
        client.key.assert_called_once_with("l")

    def test_transient_hud_and_delayed_ack_send_only_one_switch(self):
        refresh = Refresh.__new__(Refresh)
        refresh.client = Mock()
        refresh.confirmed_switches = 0
        refresh.patrol = Patrol(0)
        refresh.leader = lambda frame: {"clear": 1, "ack": 2}[frame]
        clear = {"in_world_hud": True, "is_flying": True, "loading": False,
                 "confirm_dialog": False, "in_combat": False, "hazard_vignette": False}
        def hud(frame):
            return dict(clear, loading=frame == "transition")
        sequences = iter([("transition", "clear"), ("transition", "clear", "ack")])
        def wait(predicate, **kwargs):
            return next(f for f in next(sequences) if predicate(f))
        refresh.client.wait.side_effect = wait
        with patch("azur.rare.observed_hud", side_effect=hud):
            result = refresh.observe("transition", Mock(), [2, 3])
        self.assertEqual(result, "ack")
        refresh.client.key.assert_called_once_with("2")
        self.assertEqual(refresh.confirmed_switches, 1)
        self.assertIsNone(refresh.patrol.expected_leader)

    def test_transient_hud_does_not_mask_operator_takeover(self):
        refresh = Refresh.__new__(Refresh)
        refresh.client = Mock()
        refresh.client.wait.side_effect = InputPaused("operator_takeover")
        with self.assertRaisesRegex(InputPaused, "operator_takeover"):
            refresh.flight_sample(expected=2)
        refresh.client.key.assert_not_called()

    def test_mount_control_can_confirm_flight_but_not_override_combat(self):
        refresh = Refresh.__new__(Refresh)
        refresh.client = Mock()
        refresh.leader = Mock(return_value=2)
        clear = {"in_world_hud": True, "is_flying": False, "loading": False, "confirm_dialog": False,
                 "in_combat": False, "hazard_vignette": False}
        flight = ModuleType("azp.flight")
        flight.detect_mount_state = Mock(return_value="flying")
        with patch.dict(sys.modules, {"azp.flight": flight}), patch("azur.rare.observed_hud") as hud:
            hud.return_value = clear
            _, sample = refresh.flight_sample("mounted")
            self.assertEqual((sample["flying"], sample["leader"]), (True, 2))
            hud.return_value = dict(clear, in_combat=True)
            refresh.client.wait.side_effect = ScreenTimeout("still in combat")
            with self.assertRaisesRegex(ScreenTimeout, "'combat': True"):
                refresh.flight_sample("hostile")
        flight.detect_mount_state.assert_called_once()
        refresh.client.key.assert_not_called()

    def test_each_waypoint_is_visited_once_in_a_completed_pass(self):
        route = ScanRoute(SCENES["200000"])
        for start in (0, route.steps//2, route.steps):
            cursor = {"pass": 1, "start_lane": 2, "start_waypoint": start, "segments_done": 0,
                      "waypoint": start, "gaps": []}
            seen = set()
            while site := route.current(cursor):
                self.assertNotIn(site["id"], seen)
                seen.add(site["id"])
                route.advance(cursor, site, "arrived")
            self.assertEqual(len(seen), len(route.lines)*(route.steps+1))

    def test_isolated_miss_keeps_the_lane_and_persistent_misses_record_the_remaining_gap(self):
        route = ScanRoute(SCENES["101000"])
        cursor = {"pass": 1, "start_lane": 7, "start_waypoint": 62, "segments_done": 0,
                  "waypoint": 62, "gaps": []}
        route.advance(cursor, route.current(cursor), "approach_stalled")
        self.assertEqual(route.current(cursor)["id"], "lane-7/63")
        route.advance(cursor, route.current(cursor), "arrived")
        for _ in range(5):
            route.advance(cursor, route.current(cursor), "approach_stalled")
        self.assertEqual(route.current(cursor)["id"], "lane-8/0")
        self.assertEqual(cursor["gaps"][-1]["unvisited_waypoints"], [69, route.steps])

    def test_paused_approach_resumes_the_same_target_and_only_commits_verified_arrival(self):
        atlas, client = Mock(), Mock()
        atlas.map = {"Id": "101000"}
        initial = {"pass": 1, "start_lane": 7, "start_waypoint": 62, "segments_done": 0,
                   "waypoint": 62, "gaps": []}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp), \
                patch("azur.world.map_fit", return_value=None), patch("azur.world.open_map"), \
                patch("azur.world.travel", return_value={"node": "A", "position": [5, 6]}) as travel, \
                patch("azur.rare.Refresh") as prepare, patch("azur.world.position", return_value=([5, 6], 40)), \
                patch("azur.world.reach_scan_waypoint") as reach:
            root = Path(tmp)
            path = root / "state/azur/rare-route-101000-80m.json"
            atomic_json(path, initial)
            client.watch = Watch(root, Mock())
            prepare.return_value.confirmed_switches = 2
            reach.side_effect = InputPaused("azur_STOP")
            with self.assertRaises(InputPaused):
                search_lanes(client, atlas, 1)
            self.assertEqual(read(path, None), initial)
            report = patrol_status(root)["101000"]["last_attempt"]
            self.assertEqual((report["status"], report["phase"], report["verified"]), ("paused", "approach", 0))
            self.assertEqual(report["target"]["id"], "lane-7/62")
            self.assertEqual(report["last_fix"]["atlas_xy"], [5., 6.])
            def arrive(client, atlas, site, scene, refresh):
                client.watch.fix(atlas, (site["x"], site["y"]))
                return "arrived"
            reach.side_effect = arrive
            result = search_lanes(client, atlas, 1)
            view = patrol_status(root)["101000"]
            self.assertEqual(view["next_waypoint"]["id"], "lane-7/63")
            self.assertEqual(view["last_verified"]["id"], "lane-7/62")
            self.assertEqual(result["verified_waypoints_this_run"], 1)
            self.assertEqual(len(list((root/"runs/azur/rare/101000").glob("*.json"))), 2)
            destination = (report["target"]["x"], report["target"]["y"])
            travel.assert_called_with(client, atlas, destination)
            prepare.assert_called_with(client, atlas, landing=travel.return_value, destination=destination)

    def test_start_preview_and_stop_do_not_launch_or_import_the_sdk(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp):
            root = Path(tmp)
            args = ["world", "--stage", "rare", "--map", "101000", "--start"]
            preview, _ = azur_workflow.main(args)
            self.assertTrue(preview["start_requested"])
            self.assertFalse(preview["input_sent"])
            self.assertEqual(list(root.iterdir()), [])
            shared, game = stops(root)
            game.parent.mkdir(parents=True)
            game.touch()
            self.assertEqual(azur_workflow.main(args+["--execute"]), ({"status":"paused","reason":"azur_STOP"}, 3))
            shared.touch()
            self.assertEqual(azur_workflow.main(args+["--execute"])[0]["reason"], "shared_STOP")
            shared.unlink()
            game.unlink()
            guard = Mock()
            guard.is_interrupted.return_value = True
            with self.assertRaisesRegex(InputPaused, "operator_takeover"):
                check_input_pause(shared, game, guard)

    def test_started_session_uses_guarded_backend_and_releases_it_if_login_stops(self):
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fork = root / "upstream"
            (fork / "azp").mkdir(parents=True)
            for name in ("cloud_session.py", "kibo_wheel.py"):
                (fork / "azp" / name).touch()
            azp = ModuleType("azp")
            azp.cloud = Mock()
            azp.coop = Mock()
            azp.coop.PhysicalInputMonitor.return_value = nullcontext(Mock())
            original = azp.cloud.get_active_cloud_backend.return_value
            with patch.dict(os.environ, MAA_RUNTIME_ROOT=tmp, AZP_ROOT=str(fork)), \
                    patch.dict(sys.modules, {"azp":azp}), patch("azur.session.Session") as session, \
                    patch("azur_flight_scan.FlightIcons"), patch("azur.session.entrance") as login:
                login.side_effect = InputPaused("operator_takeover")
                with self.assertRaises(InputPaused), connect(True, start=True):
                    self.fail("Login was interrupted")
                client = session.return_value
                login.assert_called_once_with(client)
                self.assertTrue(session.call_args.kwargs["start"])
                client.release.assert_called_once()
                self.assertEqual([c.args[0] for c in azp.cloud.set_active_cloud_backend.call_args_list],
                                 [client.backend, original])
                self.assertNotIn(str(fork), sys.path)
