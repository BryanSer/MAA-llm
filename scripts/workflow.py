"""Configuration-driven single-step execution for the supervised daily workflows."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from project_paths import PROJECT, config_path, runtime_root

END_NATIVE = frozenset("safe-maintenance visit-friends dijiang-cabins inventory recover-activity-rewards environment-monitoring elastic-sell elastic-buy close".split())
END_EXTRA = frozenset("tail gifts delivery recycle credit-claim credit-buy credit-refresh credit-review".split())
GF_HOST = frozenset(("start-guest", "enter-title", "enter-commission", "close-guest", "resume-guest"))
VALLEY = frozenset(("OriginiumSciencePark", "OriginLodespring", "PowerPlateau"))
KEY = re.compile(r"[A-Za-z0-9_-]{1,100}")


def load_workflows(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    retry = data["retry"]
    if (data["schema"] != 1 or set(data["games"]) != {"endfield","gf2"}
            or type(retry["read_only_retries"]) is not int or not 0 <= retry["read_only_retries"] <= 2
            or type(retry["delay_seconds"]) is not int or not 0 <= retry["delay_seconds"] <= 30
            or retry["write_retry"] != "only_explicit_pre_submission"):
        raise ValueError("Unsupported workflow schema or retry policy")
    for game, transport in (("endfield","pc"),("gf2","mumu")):
        block = data["games"][game]
        steps = block["steps"]
        if block["transport"] != transport or not steps:
            raise ValueError("Unexpected route or empty workflow")
        ids = set()
        for step in steps:
            if (not set(step) <= {"id","adapter","phase","region","unit","cycle"}
                    or not KEY.fullmatch(step["id"]) or step["id"] in ids):
                raise ValueError("Unexpected step data or duplicate step ID")
            ids.add(step["id"])
            step_command(game, step, argparse.Namespace(), "preview")
    return data


def step_command(game, step, args, mode):
    adapter, sid = step["adapter"], step["id"]
    execute = mode == "execute"
    def get(name):
        value = getattr(args, name, None)
        if value is None:
            raise ValueError("This step needs --" + name.replace("_", "-"))
        return str(value)

    if game == "endfield":
        if adapter == "endfield-launch" and sid == "launch":
            cmd = ["endfield_mxu_launch.py","plan","--transport","pc"]
            if mode == "preview":
                return cmd
            if not execute or not getattr(args,"launcher_reviewed",False):
                raise ValueError("Launch requires the reviewed official launcher")
            return ["endfield_mxu_launch.py","game","--transport","pc","--execute","--launcher-reviewed",
                    "--runtime",str(runtime_root()),"--app",get("app"),"--launcher",get("launcher")]
        if adapter == "endfield-audit" and sid == "daily-audit":
            if mode not in {"preview","verify"}: raise ValueError("Endfield audit is read-only")
            return ["endfield_pc_review.py","--runtime-root",str(runtime_root())]

        if adapter == "mxu" and sid in END_NATIVE:
            cmd = ["endfield_mxu_basic.py","--phase",sid]
            if mode == "verify":
                return cmd + ["--runtime", str(runtime_root()), "--verify-native",get("review")]
            if mode == "observe":
                raise ValueError("Use the underlying visual review for this phase")
            if execute:
                cmd += ["--completion-proof",get("review")] if sid == "close" else ["--home-evidence", get("home_evidence")]
        elif adapter == "extra" and step.get("phase") in END_EXTRA:
            phase = step["phase"]
            cmd = ["endfield_extras.py","--mxu","--transport","pc","--phase",phase]
            region, unit, cycle = (step.get(k) for k in ("region","unit","cycle"))
            if (region is not None and region not in {"valleyiv","wuling"}
                    or unit is not None and not KEY.fullmatch(unit)
                    or cycle is not None and (type(cycle) is not int or not 0 <= cycle <= 4)):
                raise ValueError("Invalid Endfield phase parameters")
            for key, value in (("region",region),("unit",unit),("cycle",cycle)):
                if value is not None:
                    cmd.extend(["--"+key,str(value)])
            if mode == "verify":
                result_cmd = ["endfield_extras.py","--mxu","--transport","pc","--runtime",str(runtime_root()),
                              "--verify",get("receipt"),"--outcome",get("outcome"),"--evidence",get("home_evidence")]
                if phase == "recycle" or getattr(args,"review",None):
                    result_cmd += ["--review",get("review")]
                return result_cmd
            if execute or mode == "observe":
                cmd.extend(["--review",get("review")])
            if mode == "observe":
                cmd.extend(["--observe","--runtime",str(runtime_root()),"--app",get("app")])
        elif adapter == "valley" and step.get("unit") in VALLEY:
            cmd = ["endfield_valley_transfer.py","--node",step["unit"]]
            if mode == "preview":
                return cmd + ["--status"]
            if mode not in {"reserve","record-quote","reserve-transfer","verify","observe","observe-blocked"}:
                raise ValueError("Valley transfer is supervised; use the order-specific evidence operation")
            return cmd + ["--"+mode,"--review",get("review"),"--base",get("app"),
                          "--game-exe",get("game_exe")]
        else:
            raise ValueError("Unknown Endfield adapter or phase")
        if execute:
            cmd += ["--execute","--runtime",str(runtime_root()),"--app", get("app")]
            for key in ("hwnd","game_pid","maa_pid"):
                cmd += ["--"+key.replace("_","-"),get(key)]
        return cmd
    if adapter == "gf2-host" and sid in GF_HOST:
        if mode not in {"preview","execute"}:
            raise ValueError("Invalid GF2 host mode")
        cmd = ["gf2_locked.py",sid]
        if execute and sid == "close-guest":
            cmd += ["--probe-proof",get("probe_proof"),"--reviewed-frame","--close-idle-manager"]
            if getattr(args,"partial_close_reason",None):
                cmd += ["--partial-close-reason",get("partial_close_reason")]
        return cmd
    if adapter == "gf2-probe" and sid == "probe":
        if mode not in {"preview","execute"}: raise ValueError("Invalid probe mode")
        return ["mumu_guest.py","probe","--game","gf2"]
    if adapter == "gf2-audit" and sid == "verify-complete":
        if mode not in {"preview","verify"}: raise ValueError("GF2 audit is read-only")
        return ["mumu_daily.py","verify-complete","--game","gf2"]
    if adapter == "gf2-ledger":
        if mode == "execute":
            xy = getattr(args,"xy",None)
            if not xy or len(xy) != 2 or min(xy) < 0:
                raise ValueError("Use a reserved daily item and current reviewed guest operation coordinates (--xy)")
            return ["mumu_guest.py","tap","--game","gf2","--item",sid,"--probe-proof",get("probe_proof"),
                    "--reviewed-frame","--xy",*map(str,xy)]
        action = {"preview":"status","reserve":"reserve","verify":"verify","observe":"observe"}[mode]
        cmd = ["mumu_daily.py",action,"--game","gf2","--item",sid]
        if action != "status": cmd += ["--review",get("review")]
        return cmd
    raise ValueError("Unknown GF2 adapter or phase")


def invoke(command, retry, read_only, call=subprocess.run, sleep=time.sleep):
    """Only retry transport errors on read-only calls, or an explicit adapter no-submit receipt."""
    limit = retry["read_only_retries"] if read_only else 1
    for attempt in range(limit + 1):
        try:
            proc = call(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                        **({"timeout": 30} if read_only else {}))
        except (OSError, subprocess.TimeoutExpired):
            if not read_only or attempt == limit:
                raise
        else:
            try:
                value = json.loads(proc.stdout)
            except ValueError:
                value = {"output":proc.stdout.strip()}
            if not isinstance(value,dict):
                value = {"output":value}
            if (proc.returncode == 0 or attempt == limit or
                    not (value.get("retryable_pre_submission") is True
                         and value.get("game_action_performed") is False
                         and value.get("submission_attempted") is False)):
                return proc.returncode, {"attempts":attempt + 1,"result":value,
                                         **({"stderr":proc.stderr.strip()} if proc.stderr.strip() else {})}
        sleep(retry["delay_seconds"])
    raise AssertionError("unreachable")


def windows_sessions():
    """Return the active console session, caller session, and desktop shell PID."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    active = kernel.WTSGetActiveConsoleSessionId
    active.argtypes, active.restype = [], wintypes.DWORD
    lookup = kernel.ProcessIdToSessionId
    lookup.argtypes, lookup.restype = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL
    current = wintypes.DWORD()
    if not lookup(os.getpid(), ctypes.byref(current)):
        raise ctypes.WinError(ctypes.get_last_error())
    user = ctypes.WinDLL("user32", use_last_error=True)
    shell_window = user.GetShellWindow
    shell_window.argtypes, shell_window.restype = [], wintypes.HWND
    window_pid = user.GetWindowThreadProcessId
    window_pid.argtypes, window_pid.restype = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD
    shell_pid = wintypes.DWORD()
    hwnd = shell_window()
    if hwnd:
        window_pid(hwnd, ctypes.byref(shell_pid))
    return active(), current.value, shell_pid.value


def windows_game_processes(session, shell_pid):
    ps = Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    query = ("$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
             f"$target={session:d}; $shellPid={shell_pid:d}; "
             "$inventory=@(Get-Process | Where-Object SessionId -eq $target); "
             "$shellVisible=@($inventory | Where-Object Id -eq $shellPid).Count -eq 1; "
             "$hits=@($inventory | Where-Object { $_.Name -in "
             "'Endfield','MuMuNxDevice','azp-cloud','go-service','cpp-algo','MaaEnd','MAA','Games' "
             "-or ($_.Name -eq 'chrome' -and $_.MainWindowTitle -like '*\u84dd\u8272\u661f\u539f*')} "
             "| Select-Object Name,MainWindowTitle,Id,SessionId); "
             "ConvertTo-Json -InputObject @{SessionId=$target; ShellVisible=$shellVisible; Processes=$hits} -Compress")
    proc = subprocess.run([str(ps),"-NoProfile","-NonInteractive","-Command",query],
                          capture_output=True,text=True,encoding="utf-8",timeout=8,check=True)
    return json.loads(proc.stdout)


def maaend_idle(pid):
    from endfield_mxu_port import discover, localhost_json, netstat_snapshot
    peer = discover(netstat_snapshot(), pid, 12701)
    instances = localhost_json(peer["port"], "/maa/state")["instances"]
    if not isinstance(instances,dict) or any(
            not isinstance(item,dict) or type(item.get("is_running")) is not bool
            for item in instances.values()):
        raise ValueError("MaaEnd did not provide a readable task state")
    return not any(item["is_running"] for item in instances.values())


def observe_handoff(game, sessions=windows_sessions, enumerate_processes=windows_game_processes,
                    probe_maaend=maaend_idle):
    """A wrong-session, changed-session, or failed observation cannot clear a launch."""
    result = {"status":"unverified","scope":"active-windows-console","enumeration_succeeded":False,
              "desktop_shell_visible":False}
    try:
        target, caller, shell_pid = sessions()
        result.update(target_session=target,caller_session=caller)
        if target in (0, 0xffffffff) or caller != target:
            raise ValueError("This shell is not in the active Windows console session")
        if not shell_pid:
            raise ValueError("Cannot identify the Windows desktop shell")
        payload = enumerate_processes(target,shell_pid)
        # An isolated runner can report the same session ID while seeing only its own processes.
        if payload["ShellVisible"] is not True:
            raise ValueError("Process inventory does not include the Windows desktop shell")
        result["desktop_shell_visible"] = True
        rows = payload["Processes"]
        if payload["SessionId"] != target or not isinstance(rows,list) or any(
                r["SessionId"] != target or not isinstance(r["Name"],str)
                or type(r["Id"]) is not int or not isinstance(r["MainWindowTitle"],str) for r in rows):
            raise ValueError("Process inventory did not match the active Windows session")
        if sessions() != (target,caller,shell_pid):
            raise ValueError("The active Windows session changed during process inventory")
    except (OSError, AttributeError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        return {**result,"reason":str(exc)}
    allowed = {"endfield":{"endfield","maaend","go-service","cpp-algo","games"},"gf2":{"mumunxdevice"}}[game]
    evidence = []
    names = {r["Name"].lower() for r in rows}
    endfield_busy = bool(names & {"endfield","go-service","cpp-algo"})
    for r in rows:
        name = r["Name"].lower()
        conflict = (name not in allowed
                    or (game == "gf2" and name == "mumunxdevice" and r["MainWindowTitle"] != "GF2-CN"))
        note = None
        if game == "gf2" and not endfield_busy:
            if name == "games":
                conflict, note = False, "launcher_only"
            if name == "maaend":
                try:
                    idle = probe_maaend(r["Id"])
                    conflict, note = idle is not True, "idle_verified" if idle is True else "task_running"
                except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError):
                    conflict, note = True, "task_state_unverified"
        evidence.append({"name":r["Name"],"pid":r["Id"],"conflict":conflict,
                         **({"disposition":note} if note else {})})
    conflicts = sorted({r["name"] for r in evidence if r["conflict"]})
    return {**result,"enumeration_succeeded":True,"status":"occupied" if conflicts else "clear",
            "processes":evidence,"conflicts":conflicts}



def build_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("plan","step","handoff"))
    p.add_argument("--game",choices=("endfield","gf2"),required=True)
    p.add_argument("--step")
    p.add_argument("--config",type=Path)
    p.add_argument("--mode",choices=("preview","execute","reserve","verify","observe","record-quote","reserve-transfer","observe-blocked"),default="preview")
    for key in ("app","launcher","game-exe","home-evidence","review","receipt","outcome","probe-proof","partial-close-reason"):
        p.add_argument("--"+key)
    for key in ("hwnd","game-pid","maa-pid"):
        p.add_argument("--"+key,type=int)
    p.add_argument("--launcher-reviewed",action="store_true")
    p.add_argument("--xy",nargs=2,type=int)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.action == "handoff":
            if a.step or a.mode != "preview": raise ValueError("Handoff is read-only")
            result = observe_handoff(a.game)
            result.update(game=a.game,game_action_performed=False)
            code = 0 if result["status"] == "clear" else 2
        elif a.action == "plan":
            data = load_workflows(a.config or config_path("daily-workflows.json"))
            game = data["games"][a.game]
            if a.step or a.mode != "preview": raise ValueError("Plan is read-only")
            result = {"game":a.game,"transport":game["transport"],"retry":data["retry"],
                      "steps":[{**s,"command":step_command(a.game,s,a,"preview")} for s in game["steps"]]}
            code = 0
        else:
            data = load_workflows(a.config or config_path("daily-workflows.json"))
            game = data["games"][a.game]
            matches = [s for s in game["steps"] if s["id"] == a.step]
            if not matches: raise ValueError("Unknown step; list it using plan")
            step = matches[0]
            cmd = step_command(a.game,step,a,a.mode)
            if a.mode == "preview":
                code,result = 0,{"mode":"preview","command":cmd,"game_action_performed":False}
            else:
                read_only = step["adapter"] in {"gf2-audit","endfield-audit"}
                if (runtime_root()/"STOP").exists() and not read_only:
                    raise ValueError("STOP is present; no new actions")
                from contextlib import nullcontext
                from runner import exclusive_lock
                live = a.mode == "execute"
                if live and not os.environ.get("MAA_RUNTIME_ROOT"):
                    raise ValueError("Use the existing MAA_RUNTIME_ROOT explicitly")
                with (exclusive_lock(runtime_root()/"state"/"workflow-serial.lock") if live else nullcontext()):
                    handoff = observe_handoff(a.game) if live else None
                    if handoff is not None and handoff["status"] != "clear":
                        code,result = 2,{"status":"blocked","game_action_performed":False,
                                         "reason":handoff.get("reason") or
                                         "Stop other dedicated games or assistants before switching: "
                                         + ", ".join(handoff["conflicts"])}
                    else:
                        code,result = invoke([sys.executable,"-B","-X","utf8",str(PROJECT/"scripts"/cmd[0]),*cmd[1:]],
                                             data["retry"],read_only)
                    if handoff is not None:
                        result["handoff"] = handoff
            result.update(game=a.game,step=a.step)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        code,result = 2,{"status":"blocked","reason":str(exc)}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
