from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import endfield_mxu_lifecycle as l


class LifecycleTests(unittest.TestCase):
    def test_no_cold_spawn_and_no_reprompt_when_launcher_is_missing(self):
        with patch.object(l,"guard",return_value=[]), patch.object(l,"peer") as peer, \
                patch.object(l,"invoke_launcher") as click, patch.object(l.subprocess,"Popen") as spawn:
            self.assertEqual(l.start(SimpleNamespace(runtime=Path(".")),Path("Endfield.exe"))["status"],
                             "launcher_not_running_no_prompt")
        peer.assert_not_called()
        click.assert_not_called()
        spawn.assert_not_called()

    def test_existing_game_does_not_touch_launcher(self):
        game={"name":"Endfield","pid":7,"session":1,"hwnd":30}
        exe=Path("Endfield.exe")
        with patch.object(l,"guard",return_value=[game]), patch.object(l,"process_image",return_value=exe), \
                patch.object(l.m,"window_check") as check, patch.object(l,"peer") as peer:
            self.assertEqual(l.start(SimpleNamespace(runtime=Path(".")),exe)["status"],"already_running")
        check.assert_called_once_with(30,7)
        peer.assert_not_called()

    def test_existing_launcher_invoked_once_but_success_requires_game_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"state").mkdir()
            path=root/"Games.exe"; path.write_bytes(b"fixture")
            row={"name":"Games","pid":10,"session":1,"hwnd":30}
            args=SimpleNamespace(runtime=root,app=root,games_exe=path,games_sha256=l.m.digest(path))
            with patch.object(l,"guard",return_value=[row]),patch.object(l,"peer",return_value=({"session":1},Mock())), \
                    patch.object(l,"process_image",return_value=path.resolve()), \
                    patch.object(l,"invoke_launcher",return_value="invoked") as click, \
                    patch.object(l,"wait_game",return_value=None):
                self.assertEqual(l.start(args,root/"Endfield.exe")["status"],"launch_uncertain")
                with self.assertRaisesRegex(RuntimeError,"Earlier launch"):
                    l.start(args,root/"Endfield.exe")
                click.assert_called_once_with(row)

    def test_launcher_refuses_identity_or_session_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"Games.exe"; path.write_bytes(b"fixture")
            row={"name":"Games","pid":10,"session":1,"hwnd":30}
            with patch.object(l,"process_image",return_value=path.resolve()):
                with self.assertRaisesRegex(RuntimeError,"path, hash or session"):
                    l.launcher_for_reuse([row],path,l.m.digest(path),2)
                with self.assertRaisesRegex(RuntimeError,"path, hash or session"):
                    l.launcher_for_reuse([row],path,"0"*64,1)
    def test_ambiguous_process_and_wrong_install_refused(self):
        with self.assertRaisesRegex(RuntimeError,"Multiple"):
            l.one([{"name":"Endfield"},{"name":"Endfield"}],"Endfield")
        with patch.object(l,"process_image",return_value=Path("other/Endfield.exe")):
            with self.assertRaisesRegex(RuntimeError,"configured"):
                l.game_process([{"name":"Endfield","pid":7}],Path("trusted/Endfield.exe"))

    def test_visual_matching_only_on_unambiguous_recognized_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            # Synthetic fixtures test the matcher; user images are never shipped.
            icons={}
            for i,(name,(_,boxes)) in enumerate(l.STEPS.items()):
                im=Image.new("L",(1280,720))
                draw=ImageDraw.Draw(im)
                for x1,y1,x2,y2 in boxes:
                    draw.rectangle((x1,y1,x2-1,y2-1),fill=255-i)
                im.save(root/(name+".png"))
                icons[name]=im
            self.assertEqual(l.classify(root/"title.png",root),"title")
            self.assertEqual(l.classify(root/"quit-confirm.png",root),"quit-confirm")
            Image.new("L",(1280,720)).save(root/"unknown.png")
            self.assertIsNone(l.classify(root/"unknown.png",root))
            icons["title"].save(root/"quit-confirm.png")
            # Same file does not necessarily create a second eligible anchor mask; explicit overlapping guard below.
            with patch.object(l,"STEPS",{"title":l.STEPS["title"],"quit-confirm":l.STEPS["title"]}):
                with self.assertRaisesRegex(RuntimeError,"Ambiguous"):
                    l.classify(root/"title.png",root)

    def test_same_exit_stage_not_clicked_twice_and_only_same_pid_exit_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"runs").mkdir()
            for step in l.STEPS: (root/(step+".png")).touch()
            args=SimpleNamespace(runtime=root,app=root,reference_dir=root)
            game={"pid":7,"session":1,"hwnd":30}
            k,api=Mock(),Mock()
            k.WaitForSingleObject.side_effect=[258,258,258,0]
            def call(path,*_a,**_kw):
                if path=="/maa/state":
                    return {"instances":{route:{"connected":True,"is_running":False}}}
                return {}
            route="dot-safe-lifecycle-exit-00000000"
            api.side_effect=call
            identity={"pid":7,"created_filetime":1,"path":"fake/Endfield.exe"}
            with patch.object(l,"guard",return_value=[]),patch.object(l,"game_process",return_value=game), \
                 patch.object(l,"peer",return_value=({"session":1},api)),patch.object(l,"snapshot_process",return_value=identity), \
                 patch.object(l.m,"window_check"),patch.object(l.m,"screenshot"),patch.object(l,"process_api",return_value=k), \
                 patch.object(l,"get_process",return_value=80),patch.object(l.time,"sleep"), \
                 patch.object(l.uuid,"uuid4",return_value=SimpleNamespace(hex="00000000")), \
                 patch.object(l,"classify",side_effect=["title","title","quit-confirm"]):
                self.assertTrue(l.exit_game(args,Path("fake/Endfield.exe"),expected=identity)["game_closed"])
            clicks=[c.args[1] for c in api.call_args_list if c.args[0].endswith("/click")]
            self.assertEqual(clicks,[{"x":27,"y":669},{"x":736,"y":430}])
            k.TerminateProcess.assert_not_called()
