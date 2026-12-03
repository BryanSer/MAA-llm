import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CHECKOUT = Path(__file__).resolve().parents[1]
ENTRY = CHECKOUT / "scripts" / "daily.py"


class DailyCommandTests(unittest.TestCase):
    def invoke(self, *args, runtime=None, profile=None):
        env = os.environ.copy()
        for k in ("MAA_RUNTIME_ROOT", "MAA_CONFIG_DIR"):
            env.pop(k, None)
        if runtime is not None:
            env["MAA_RUNTIME_ROOT"] = str(runtime)
        if profile is not None:
            env["MAA_CONFIG_DIR"] = str(profile)
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ENTRY), *map(str, args)],
            cwd=CHECKOUT, env=env, capture_output=True, text=True, encoding="utf8",
            check=False, timeout=15,
        )

    def test_plan_has_fixed_order_and_does_not_create_runtime_dirs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "STOP").touch()
            report = self.invoke("plan", "--runtime-root", root)
            self.assertEqual(report.returncode, 0, report.stderr)
            body = json.loads(report.stdout)
            self.assertEqual(body["order"], ["arknights", "gf2", "endfield"])
            self.assertEqual(body["routes"]["gf2"]["transport"], "mumu")
            self.assertEqual(body["routes"]["endfield"]["transport"], "cloud")
            self.assertTrue(body["runtime"]["stop_present"])
            self.assertEqual([item.name for item in root.iterdir()], ["STOP"])

    def test_relative_or_missing_data_roots_are_not_fallbacks(self):
        report = self.invoke("plan", runtime="not-a-runtime")
        self.assertEqual(report.returncode, 2)
        self.assertEqual(json.loads(report.stdout)["status"], "blocked")
        with tempfile.TemporaryDirectory() as folder:
            report = self.invoke("plan", runtime=Path(folder) / "missing")
            self.assertEqual(report.returncode, 2)

    def test_init_is_preview_unless_explicit_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(self.invoke("init", runtime=root).returncode, 0)
            self.assertFalse((root / "config.local").exists())
            install = self.invoke("init", "--execute", runtime=root)
            self.assertEqual(install.returncode, 0, install.stderr)
            config = root / "config.local" / "runtime.json"
            data = json.loads(config.read_text(encoding="utf8"))
            self.assertTrue(all(not entry["enabled"] for entry in data["execution"].values()))
            config.write_text("user edit", encoding="utf8")
            self.assertEqual(self.invoke("init", "--execute", runtime=root).returncode, 0)
            self.assertEqual(config.read_text(encoding="utf8"), "user edit")
            self.assertFalse((root / "state").exists())

    def test_status_and_verify_share_external_profile_and_missing_receipts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data, config = root / "data", root / "profile"
            data.mkdir()
            config.mkdir()
            source = {"emulators": {"gf2": {
                "enabled": True, "serial": "127.0.0.1:15555", "vm_index": 2
            }}}
            (config / "mumu-supervised.json").write_text(json.dumps(source), encoding="utf8")
            report = self.invoke("status", "--game", "gf2", runtime=data, profile=config)
            self.assertEqual(report.returncode, 0, report.stderr)
            body = json.loads(report.stdout)
            self.assertEqual(Path(body["runtime"]["data"]), data.resolve())
            self.assertEqual(body["games"]["gf2"]["status"], "partial")
            checked = self.invoke("verify-gf2", runtime=data, profile=config)
            self.assertEqual(checked.returncode, 2)
            verdict = json.loads(checked.stdout)
            self.assertFalse(verdict["verified_complete"])
            self.assertIn("daily-rewards", verdict["blocked_items"])
            self.assertFalse((data / "state").exists())

    def test_status_displays_other_games_without_legacy_gf2_override(self):
        with tempfile.TemporaryDirectory() as folder:
            report = self.invoke("status", runtime=folder)
            self.assertEqual(report.returncode, 0, report.stderr)
            body = json.loads(report.stdout)
            self.assertEqual(body["games"]["arknights"]["status"], "legacy_evidence_review")
            self.assertEqual(body["games"]["gf2"]["status"], "blocked")
            self.assertFalse(body["games"]["gf2"]["verified_complete"])
            self.assertEqual(body["games"]["endfield"]["transport"], "cloud")

    def test_two_entry_processes_contend_on_one_runtime_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            env = os.environ.copy()
            env["MAA_RUNTIME_ROOT"] = str(data)
            env["PYTHONPATH"] = str(CHECKOUT / "scripts")
            prefix = (
                "from runner import ROOT, exclusive_lock;"
                "import project_paths, mumu_guest, mumu_daily, gf2_locked;"
                "assert ROOT == project_paths.runtime_root() == "
                "mumu_guest.ROOT == mumu_daily.ROOT == gf2_locked.ROOT;"
            )
            lock = "ROOT/'state'/'pipeline.lock'"
            first = subprocess.Popen(
                [sys.executable, "-B", "-c", prefix
                 + f"guard=exclusive_lock({lock});guard.__enter__();"
                   "print('locked',flush=True);input();guard.__exit__(None,None,None)"],
                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True)
            try:
                self.assertEqual(first.stdout.readline().strip(), "locked")
                second = subprocess.run(
                    [sys.executable, "-B", "-c", prefix + f"exclusive_lock({lock}).__enter__()"],
                    env=env, capture_output=True, text=True, timeout=10, check=False)
                self.assertNotEqual(second.returncode, 0)
                self.assertIn("Another daily pipeline holds the lock", second.stderr)
            finally:
                if first.poll() is None:
                    first.communicate("\\n", timeout=10)
                else:
                    first.communicate(timeout=3)


if __name__ == "__main__":
    unittest.main()
