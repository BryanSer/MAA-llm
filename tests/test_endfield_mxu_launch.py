from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import endfield_mxu_launch as launch
import endfield_mxu_basic as basic
import endfield_extras as extras


class EndfieldMXULaunchTests(unittest.TestCase):
    def test_launcher_request_uses_only_configured_exe_and_records_verified_window_not_login(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "Games.exe"
            app = root / "app"
            row = {"ProcessName": "Games", "Id": 123, "Path": str(launcher),
                   "SessionId": 4, "hwnd": 123456, "MainWindowTitle": "Launcher"}
            calls = Mock(side_effect=[[], [], [row]])
            starter = Mock(return_value=SimpleNamespace(pid=123))
            result = launch.execute("launcher", root, launcher, app, inspect=calls,
                                    session_check=lambda:4, validate=Mock(),
                                    start=starter, wait=lambda _:None)
            self.assertEqual(result["status"], "window_present_reviewer_required")
            self.assertIs(result["login_verified"], False)
            self.assertIs(result["game_action_performed"], False)
            starter.assert_called_once()
            self.assertEqual(starter.call_args.args[0], [str(launcher)])
            record, = (root / "state").glob("*launch-launcher.json")
            self.assertEqual(json.loads(record.read_text())["requested_pid"], 123)

    def test_verified_scope_refuses_other_session_duplicate_wrong_path_and_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "Games.exe"
            row = {"ProcessName": "Games", "Id": 123, "Path": str(launcher),
                   "SessionId": 5, "hwnd": 0}
            for group in ([row], [row,row], [dict(row, SessionId=4, Path=str(root/"other.exe"))]):
                with self.assertRaises(RuntimeError):
                    launch.describe(group, 4, launcher, root)
            starter = Mock(return_value=SimpleNamespace(pid=123))
            settings = dict(inspect=lambda:[], session_check=lambda:4, validate=Mock(),
                            start=starter, wait=lambda _:None)
            launch.execute("launcher", root, launcher, root, **settings)
            with self.assertRaisesRegex(RuntimeError, "do not retry"):
                launch.execute("launcher", root, launcher, root, **settings)
            starter.assert_called_once()

    def test_maaend_not_started_before_real_game_window_and_stop_blocks_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            starter = Mock()
            settings = dict(inspect=lambda:[], session_check=lambda:4, validate=Mock(),
                            start=starter, wait=lambda _:None)
            with self.assertRaisesRegex(RuntimeError, "official launcher first"):
                launch.execute("maaend", root, root/"Games.exe", root, **settings)
            (root/"STOP").touch()
            with self.assertRaisesRegex(RuntimeError, "STOP"):
                launch.execute("launcher", root, root/"Games.exe", root, **settings)
            starter.assert_not_called()


class EndfieldMXURecycleTests(unittest.TestCase):
    def test_regions_enable_only_selected_route(self):
        for region, is_valley in (("valleyiv", True), ("wuling", False)):
            plan = extras.mxu_extra_plan("recycle", region, None, 0, None, {})
            task, = plan["tasks"]
            self.assertEqual(task["entry"], "ResourceRecycleStationStart")
            patch = json.loads(task["pipeline_override"])[-1]
            self.assertIs(patch["ResourceRecycleStationValleyIVSub"]["enabled"], is_valley)
            self.assertIs(patch["ResourceRecycleStationWulingSub"]["enabled"], not is_valley)
        self.assertEqual(basic.extra_task_definition("recycle"), ("ResourceRecycleStation.json",
            "609cd3838951b184b6c1aa1c16a875c513f155d239442b796b95931189f11f9c"))

    def test_observation_must_match_exact_empty_region_and_execution_must_have_remote_collection(self):
        review = {"region_screen_reviewed": "wuling", "gathering_reminders_reviewed": True,
                  "recycle_available": False, "outcome": "nothing_collectible"}
        extras.mxu_extra_plan("recycle", "wuling", None, 0, None, review)
        with self.assertRaisesRegex(ValueError, "exact region"):
            extras.mxu_extra_plan("recycle", "valleyiv", None, 0, None, review)
        with self.assertRaisesRegex(ValueError, "availability"):
            extras.mxu_extra_plan("recycle", "wuling", None, 0, None, {**review, "outcome":None})

    def test_callback_or_wrong_region_cannot_prove_collected(self):
        expected = {"phase":"recycle","region":"wuling"}
        after = {"sha256":"current"}
        review = {"visually_confirmed":True, "evidence_sha256":"current", "region_screen_reviewed":"wuling",
                  "recycle_available":False, "gathering_reminders_reviewed":True, "reward_received_reviewed":True}
        extras.verify_mxu_effect(expected,"collected",review,after)
        for patch in ({"region_screen_reviewed":"valleyiv"}, {"recycle_available":True},
                      {"reward_received_reviewed":False}, {"evidence_sha256":"old"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                extras.verify_mxu_effect(expected,"collected",{**review,**patch},after)
        with self.assertRaises(ValueError):
            extras.verify_mxu_effect(expected,"nothing_collectible",review,after)

    def test_only_known_pre_submission_timeouts_eligible(self):
        self.assertTrue(basic.retryable_failure(basic.ControllerNotReady(),"wait_controller"))
        self.assertTrue(basic.retryable_failure(URLError(TimeoutError()),"snapshot"))
        self.assertFalse(basic.retryable_failure(TimeoutError(),"create"))
        self.assertFalse(basic.retryable_failure(TimeoutError(),"validate_review"))
        self.assertFalse(basic.retryable_failure(RuntimeError(),"snapshot"))

class EndfieldMXUPretaskTests(unittest.TestCase):
    def test_request_once_even_if_post_timeout_and_success_requires_fresh_log_and_window(self):
        from datetime import datetime
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); app = root/"app"; launcher = root/"Games.exe"
            conf=app/"config"; conf.mkdir(parents=True)
            (conf/"mxu-MaaEnd.json").write_text(json.dumps({"settings":{"webServerEnabled":True}}))
            (app/"debug").mkdir()
            supervisor={"ProcessName":"MaaEnd","Id":22,"Path":str(app/"MaaEnd.exe"),"SessionId":4,"hwnd":501}
            launcher_row={"ProcessName":"Games","Id":21,"Path":str(launcher),"SessionId":4,
                          "hwnd":500,"MainWindowTitle":"\u9e70\u89d2\u542f\u52a8\u5668"}
            active={"ProcessName":"Endfield","Id":23,"Path":str(app/"Endfield.exe"),"SessionId":4,"hwnd":502}
            standby=[launcher_row,supervisor]
            pending=[]
            def conn(port,path,body=None,method=None):
                if path=="/maa/initialized": return {"version":basic.FRAMEWORK,"initialized":True}
                if path=="/maa/state": return {"instances":{}}
                if path.endswith("/pretask"):
                    pending.append(body)
                    stamp=datetime.now().astimezone().isoformat()
                    events=[{"component":"launchgamepc","message":x} for x in
                           ("launcher window already exists, reuse it","launcher pipeline succeeded",
                            "game window is ready","game launched")]
                    events.append({"task":"LaunchGamePC","message":"Pretask succeeded"})
                    (app/"debug"/"go-service.log").write_text("\n".join(json.dumps(dict(item,time=stamp,level="info"))
                                                for item in events))
                    raise TimeoutError("reply timed out")
                return {}
            def get_rows():
                return [*standby,active] if pending else standby
            args=dict(launcher_reviewed=True,inspect=get_rows,session_check=lambda:4,validate=Mock(),
                      request=conn,netstat=lambda:"TCP 127.0.0.1:12701 0.0.0.0:0 LISTENING 22",
                      verify_window=lambda p:p==active,wait=lambda _:None)
            with patch.object(launch,"digest",return_value=launch.PRETASK_HASH):
                first=launch.pretask(root,launcher,app,**args)
                self.assertEqual(first["status"],"game_window_verified_home_review_required")
                self.assertIn("timed out",first["request_error"])
                self.assertFalse(first["login_verified"])
                second=launch.pretask(root,launcher,app,**args)
                self.assertEqual(second["status"],"game_window_already_present")
                with self.assertRaisesRegex(RuntimeError,"never replay"):
                    launch.pretask(root,launcher,app,**{**args,"inspect":lambda:standby})
            self.assertEqual(len(pending),1)
            self.assertEqual(pending[0]["args"][:2],["--pretask","LaunchGamePC"])
            self.assertEqual(json.loads(pending[0]["args"][2]),{"LaunchGamePCRegion":"CN",
                         "LaunchGamePCLauncherPath":"Auto","LaunchGamePCGameSetting":"No"})
