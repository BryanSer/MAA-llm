"""One source-backed GF2 action for the existing reviewed MuMu daily-reward reservation."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from maa_source import PINS, definition, verify

ENTRY = "claimDailyActiveCommissionReward"
PIPELINE = Path("assets/resource/base/pipeline/public/ClaimRewardTasks/commission.json")


def reward_plan(src):
    manifest = definition(src / "assets/interface.json")
    controller = next(c for c in manifest["controller"] if c["type"] == "Adb")
    resource = next(r for r in manifest["resource"] if r["name"] == "中文资源(模拟器)")
    nodes = definition(src / PIPELINE)
    target = nodes[ENTRY]
    if (target.get("recognition"), target.get("action"), target.get("expected")) != ("OCR", "Click", "领取全部"):
        raise ValueError("The reviewed GF2 daily reward node changed")
    # Require the CN daily-orders header and the upstream claim control in the same
    # frame. Its source click is kept, while other commissions and tabs are excluded.
    return {"entry":"ReviewedDailyReward", "source_entry":ENTRY, "controller":controller["name"],
            "resources":resource["path"],
            "override":{"ReviewedDailyReward":{"next":[ENTRY], "timeout":1500},
                        ENTRY:{"recognition":"And", "all_of":[
                            {"recognition":"OCR", "expected":["^每日订单$"]},
                            {"recognition":"OCR", "expected":[target["expected"]]}],
                               "box_index":1, "next":[], "on_error":[], "max_hit":1}}}


def prepare_reward(guest):
    """Connect the exact already-identified guest; no task is posted during preparation."""
    src = verify("gf2")
    install = src / "install"
    if Path(sys.executable).resolve() != (install / "python/python.exe").resolve():
        raise RuntimeError("Use the Python in the pinned GF2 source build")
    if definition(install / "interface.json")["version"] != PINS["gf2"][1]:
        raise RuntimeError("GF2 source runtime version mismatch")
    plan = reward_plan(src)
    # maa.__init__ loads its native library on first import.
    os.environ["MAAFW_BINARY_PATH"] = str(install / "maafw")
    from maa.controller import AdbController
    from maa.define import MaaAdbInputMethodEnum as Input, MaaAdbScreencapMethodEnum as Capture
    from maa.library import Library
    from maa.resource import Resource
    from maa.tasker import Tasker
    from maa.toolkit import Toolkit
    from gf2_safe import wait_job

    if Path(Library.framework_libpath).resolve().parent != (install / "maafw").resolve():
        raise RuntimeError("GF2 did not load the framework from its source installation")
    if not Toolkit.init_option(guest.root / "cache/gf2-source"):
        raise RuntimeError("Could not initialize the GF2 source runtime")
    resource = Resource()
    for path in plan["resources"]:
        wait_job(resource.post_bundle(src / "assets" / path), guest.root, time.monotonic() + 60)
    ctl = AdbController(guest.cfg["adb_path"], guest.cfg["serial"], Capture.Encode, Input.AdbShell,
                        agent_path=install / "maafw/MaaAgentBinary")
    wait_job(ctl.post_connection(), guest.root, time.monotonic() + 30)
    tasker = Tasker()
    if not tasker.bind(resource, ctl) or not tasker.inited:
        raise RuntimeError("GF2 source resources and MuMu controller did not bind")

    def submit():
        job = tasker.post_task(plan["entry"], plan["override"])
        try:
            wait_job(job, guest.root, time.monotonic() + 15)
        finally:
            if not job.done:
                tasker.post_stop().wait()

    return submit, {"commit": PINS["gf2"][2], "entry": ENTRY, "wrapper": plan["entry"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan",))
    parser.parse_args()
    try:
        print(json.dumps(reward_plan(verify("gf2")), ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"blocked", "reason":str(exc)}, ensure_ascii=False))
        raise SystemExit(2)
