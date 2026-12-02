"""Plan, inspect or request one supervised Endfield PC startup step.

Never clicks the launcher, starts Endfield.exe, elevates, or certifies login.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import time

from endfield_mxu_basic import FRAMEWORK, VERSION, day, digest, validate_app
from endfield_mxu_port import discover, localhost_json, netstat_snapshot, owner_ports
from project_paths import configured_path, install_path, require_execution, runtime_root
from runner import exclusive_lock, atomic_json

MAAEND_EXE_HASH = "68f6d088048c2613202d9ed32ff3ee4b5dc863ce86a960962ef37366ff1adcea"
PRETASK_HASH = "ec9f0b86c3d913159762ecfcf1ef49d5dc15cc2bd5f0dc770b177faaf6c177c9"
LOG_MARKERS = ["launcher window already exists, reuse it", "launcher pipeline succeeded",
               "game window is ready","game launched","Pretask succeeded"]
PUBLISHER = "Shanghai Hypergryph Network Technology Co., Ltd."
NAMES = {"launcher": "Games", "maaend": "MaaEnd", "game": "Endfield"}


def ps(command, env=None):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command],
                            env=env, timeout=15, check=True, capture_output=True)
    return json.loads(result.stdout.decode("utf-8-sig"))


def processes():
    rows = ps("ConvertTo-Json -InputObject @(Get-Process -Name Games,MaaEnd,Endfield -ErrorAction SilentlyContinue | "
              "Select-Object ProcessName,Id,SessionId,Path,MainWindowTitle,"
              "@{n='hwnd';e={$_.MainWindowHandle.ToInt64()}}) -Compress")
    for row in rows:
        if not row.get("Path"):
            row["Path"] = image_path(row["Id"])
    return rows


def image_path(pid):
    # Get-Process.Path can be blank across integrity levels; request only limited query.
    from ctypes import wintypes as w
    from endfield_mxu_close import process_api
    k = process_api()
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        buf, n = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return None
        return buf.value
    finally:
        k.CloseHandle(h)


def current_session():
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    u = ctypes.WinDLL("user32", use_last_error=True)
    k.ProcessIdToSessionId.argtypes = (w.DWORD, ctypes.POINTER(w.DWORD))
    k.ProcessIdToSessionId.restype = w.BOOL
    session = w.DWORD()
    if not k.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) or session.value == 0:
        raise RuntimeError("Expected an interactive Windows user session")
    u.OpenInputDesktop.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    u.OpenInputDesktop.restype = w.HANDLE
    u.GetUserObjectInformationW.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD))
    u.GetUserObjectInformationW.restype = w.BOOL
    u.CloseDesktop.argtypes = (w.HANDLE,)
    u.CloseDesktop.restype = w.BOOL
    h = u.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS only
    if not h:
        raise RuntimeError("Windows input desktop is unavailable, locked, or awaiting consent")
    try:
        name, n = ctypes.create_unicode_buffer(128), w.DWORD()
        if not u.GetUserObjectInformationW(h, 2, name, ctypes.sizeof(name), ctypes.byref(n)) or name.value != "Default":
            raise RuntimeError("Windows input desktop is not the normal unlocked desktop")
    finally:
        u.CloseDesktop(h)
    # OpenInputDesktop alone can open the desktop that will become active on reconnect.
    k.WTSGetActiveConsoleSessionId.restype = w.DWORD
    if k.WTSGetActiveConsoleSessionId() != session.value:
        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        ptr, size = ctypes.c_void_p(), w.DWORD()
        wts.WTSQuerySessionInformationW.argtypes = (w.HANDLE,w.DWORD,ctypes.c_int,ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(w.DWORD))
        wts.WTSQuerySessionInformationW.restype = w.BOOL
        wts.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
        if not wts.WTSQuerySessionInformationW(None, session.value, 8, ctypes.byref(ptr), ctypes.byref(size)):
            raise RuntimeError("Could not verify active Windows session")
        try:
            if not ptr.value or size.value < 4 or ctypes.cast(ptr, ctypes.POINTER(ctypes.c_int))[0] != 0:
                raise RuntimeError("Windows user session is not active")
        finally:
            wts.WTSFreeMemory(ptr)
    return session.value


def owned(rows, name, session, path=None):
    found = [p for p in rows if p.get("ProcessName", "").casefold() == name.casefold()]
    if not found:
        return None
    if len(found) != 1 or found[0].get("SessionId") != session or not found[0].get("Path"):
        raise RuntimeError(f"Cannot bind a unique {name} process to the active session")
    item = found[0]
    if path is not None and Path(item["Path"]).resolve() != path:
        raise RuntimeError(f"{name} is not the selected executable")
    return item


def describe(rows, session, launcher, app):
    def view(name, path=None):
        item = owned(rows, NAMES[name], session, path)
        if item is None:
            return {"state": "not_running"}
        return {"state": "window_present" if item.get("hwnd") and item.get("MainWindowTitle")
                else "process_only", "pid":item["Id"], "hwnd":item.get("hwnd")}
    return {name: view(name, path) for name, path in
            [("launcher", launcher), ("maaend", app/"MaaEnd.exe"), ("game", None)]}


def validate_target(action, target):
    if not target.is_file():
        raise FileNotFoundError(target)
    if target.suffix.casefold() != ".exe":
        raise RuntimeError("Expected an executable")
    if action == "maaend":
        validate_app(target.parent)
        if digest(target) != MAAEND_EXE_HASH:
            raise RuntimeError("MaaEnd executable hash differs from the reviewed v3.3.0 binary")
    else:
        if target.name.casefold() != "games.exe":
            raise RuntimeError("Use the official Games.exe launcher")
        env = {**os.environ, "MAA_LAUNCH_VERIFY_EXE": str(target)}
        proof = ps("$a=Get-AuthenticodeSignature -LiteralPath $env:MAA_LAUNCH_VERIFY_EXE; "
                   "@{status=$a.Status.ToString();name=$a.SignerCertificate.GetNameInfo('SimpleName',$false)} "
                   "| ConvertTo-Json -Compress", env)
        if proof != {"status":"Valid","name":PUBLISHER}:
            raise RuntimeError("Official game launcher signature could not be verified")


def execute(action, root, launcher, app, inspect=processes, session_check=current_session,
            validate=validate_target, start=subprocess.Popen, wait=time.sleep):
    today = day()
    state = root / "state"
    with exclusive_lock(state/"pipeline.lock"):
        if (root/"STOP").exists():
            raise RuntimeError("STOP requested")
        session = session_check()
        before = describe(inspect(), session, launcher, app)
        if before[action]["state"] != "not_running" or (action == "launcher" and before["game"]["state"] != "not_running"):
            return {"status":"already_running_review_window", **before, "launch_requested":False}
        if action == "maaend" and "window_present" not in (before["game"]["state"], before["launcher"]["state"]):
            raise RuntimeError("Open the visible official launcher first")
        ledger = state/f"endfield-v330-{today}-launch-{action}.json"
        if ledger.exists():
            raise RuntimeError("A startup request already exists today; inspect the current window/approval, do not retry")
        target = launcher if action == "launcher" else app/"MaaEnd.exe"
        validate(action, target)
        if ((root/"STOP").exists() or day()!=today or session_check()!=session
                or describe(inspect(), session, launcher, app)!=before):
            raise RuntimeError("Session or task state changed during startup review")
        result = {"status":"launch_requested_unverified", "game_day":today, "step":action, "session":session,
                  "login_verified": False, "game_action_performed":False}
        # Exclusive creation before Popen: an interrupted/ambiguous request is never retried.
        with ledger.open("x", encoding="utf8") as stream:
            json.dump(result, stream)
        try:
            child = start([str(target)], cwd=target.parent, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            result.update(launch_requested=True, requested_pid=child.pid)
            for _ in range(8):
                wait(1)
                if (root/"STOP").exists() or day()!=today or session_check()!=session:
                    break
                rows = describe(inspect(), session, launcher, app)
                result.update(rows)
                if rows[action]["state"] == "window_present":
                    result["status"] = "window_present_reviewer_required"
                    break
        except OSError as e:
            result["status"] = "user_elevation_required" if getattr(e,"winerror",None)==740 else "launch_request_error"
            result["reason"] = str(e)
        except RuntimeError as e:
            result["reason"] = str(e)
        atomic_json(ledger,result)
        return result


def pretask_body(app):
    return {"program":str(app/"agent"/"go-service.exe"),
            "args":["--pretask","LaunchGamePC",json.dumps({
                "LaunchGamePCRegion":"CN","LaunchGamePCLauncherPath":"Auto",
                "LaunchGamePCGameSetting":"No"})], "cwd":str(app)}


def log_checkpoint(log):
    if not log.is_file():
        return None
    st=log.stat()
    return st.st_dev,st.st_ino,st.st_size


def launch_log_events(log, checkpoint, since):
    if not log.is_file():
        return []
    from datetime import datetime
    positions = log_checkpoint(log)
    if checkpoint is not None and (positions[:2]!=checkpoint[:2] or positions[2]<checkpoint[2]):
        return []  # A rotation/truncation before a receipt makes the segment ambiguous.
    with log.open("rb") as handle:
        handle.seek(checkpoint[2] if checkpoint is not None else 0)
        rows = handle.read(2_000_001)
    if len(rows)>2_000_000:
        return []
    messages=[]
    for line in rows.splitlines():
        try:
            row=json.loads(line)
            stamp=datetime.fromisoformat(row.get("time",""))
            if stamp.tzinfo is None or stamp.timestamp()<since:
                continue
        except (ValueError,AttributeError,TypeError):
            continue
        if row.get("level")!="info":
            continue
        msg=row.get("message","")
        if row.get("component")=="launchgamepc" and msg in (
                "launcher window already exists, reuse it", "launcher pipeline succeeded",
                "game window is ready", "game launched"):
            messages.append(msg)
        if row.get("task")=="LaunchGamePC" and msg=="Pretask succeeded":
            messages.append(msg)
    return messages


def native_game_window(row):
    from ctypes import wintypes as w
    u=ctypes.WinDLL("user32",use_last_error=True)
    h=w.HWND(row["hwnd"])
    pid=w.DWORD()
    klass=ctypes.create_unicode_buffer(256)
    u.GetWindowThreadProcessId.argtypes=(w.HWND,ctypes.POINTER(w.DWORD))
    u.GetWindowThreadProcessId(h,ctypes.byref(pid))
    u.GetClassNameW.argtypes=(w.HWND,w.LPWSTR,ctypes.c_int)
    u.IsWindowVisible.argtypes=(w.HWND,)
    return (row.get("MainWindowTitle")=="Endfield" and pid.value==row["Id"]
            and u.IsWindowVisible(h) and u.GetClassNameW(h,klass,len(klass))
            and klass.value=="UnityWndClass")


def pretask(root, launcher, app, *, launcher_reviewed=False, inspect=processes,
            session_check=current_session, validate=validate_target, request=localhost_json,
            netstat=netstat_snapshot, wait=time.sleep, verify_window=native_game_window,
            deadline_seconds=90):
    from datetime import datetime
    today = day()
    state = root/"state"
    ledger = state/f"endfield-v330-{today}-launch-game.json"
    with exclusive_lock(state/"pipeline.lock"):
        def current():
            if (root/"STOP").exists() or day()!=today:
                raise RuntimeError("STOP requested or game day changed")
            return session_check()
        session=current()
        rows=inspect()
        known=owned(rows,NAMES["game"],session)
        if known is not None:
            if known.get("hwnd") and verify_window(known):
                return {"status":"game_window_already_present","pid":known["Id"],
                        "hwnd":known["hwnd"],"submission_attempted":False,"login_verified":False}
            raise RuntimeError("An Endfield process already exists but its game window is unverified")
        if not launcher_reviewed:
            raise ValueError("Fresh visible official launcher review required; no updates, prompts or sign-in")
        existing=owned(rows,NAMES["launcher"],session,launcher)
        if not existing or not existing.get("hwnd") or existing.get("MainWindowTitle")!="鹰角启动器":
            raise RuntimeError("Need the actual signed official launcher window; Auto discovery alone is not allowed")
        m=owned(rows,NAMES["maaend"],session,app/"MaaEnd.exe")
        if not m:
            raise RuntimeError("MaaEnd is not running; open and review it first")
        if ledger.exists():
            raise RuntimeError("LaunchGamePC was already attempted today; inspect its log/window, never replay")
        validate("launcher",launcher)
        validate("maaend",app/"MaaEnd.exe")
        if digest(app/"tasks"/"pretasks"/"LaunchGamePC.json")!=PRETASK_HASH:
            raise RuntimeError("Unreviewed installed LaunchGamePC definition")
        settings=json.loads((app/"config"/"mxu-MaaEnd.json").read_text(encoding="utf-8-sig"))["settings"]
        if settings.get("webServerEnabled") is not True:
            raise RuntimeError("MaaEnd loopback API is disabled")
        default=int(settings.get("webServerPort",12701))
        peer=discover(netstat(),m["Id"],default,request=request)
        port=peer["port"]
        if peer["framework"]!=FRAMEWORK:
            raise RuntimeError("MaaFramework version mismatch")

        def api(path,body=None,method=None):
            if port not in owner_ports(netstat(),m["Id"],default):
                raise RuntimeError("Original MaaEnd PID no longer owns the listener")
            return request(port,path,body,method)

        states=api("/maa/state")["instances"]
        if any(v.get("is_running") or v.get("pretask_running") for v in states.values()):
            raise RuntimeError("Another MaaEnd operation is active")
        import uuid
        instance="dot-safe-v330-launch-"+uuid.uuid4().hex[:12]
        route="/maa/instances/"+instance
        if instance in states:
            raise RuntimeError("Isolated startup instance already exists")
        api(route,{},method="PUT")
        fresh=inspect()
        if (current()!=session or owned(fresh,NAMES["launcher"],session,launcher)!=existing
                or owned(fresh,NAMES["maaend"],session,app/"MaaEnd.exe")!=m
                or owned(fresh,NAMES["game"],session) is not None
                or any(v.get("is_running") or v.get("pretask_running")
                       for v in api("/maa/state")["instances"].values())):
            raise RuntimeError("Launcher, game, MaaEnd or session changed during preflight")
        log=app/"debug"/"go-service.log"
        checkpoint=log_checkpoint(log)
        since=int(datetime.now().timestamp())
        result={"status":"pretask_submitted_unverified","game_day":today,
                "instance":instance,"maa_pid":m["Id"],"launcher_pid":existing["Id"],
                "log_checkpoint":checkpoint,"log_since":since, "session":session,
                "submission_attempted":True,"game_action_performed":None,"login_verified":False}
        with ledger.open("x",encoding="utf8") as stream:
            json.dump(result,stream)
        deadline=time.monotonic()+deadline_seconds
        try:
            api(route+"/pretask",pretask_body(app))
        except Exception as error:
            result["request_error"]=str(error)  # The original child can still complete.
        atomic_json(ledger,result)
        try:
            while time.monotonic()<deadline:
                if current()!=session:
                    raise RuntimeError("Windows session changed; no further game input")
                current_game=owned(inspect(),NAMES["game"],session)
                events=launch_log_events(log,checkpoint,since)
                if (current_game and current_game.get("hwnd") and verify_window(current_game)
                        and events==LOG_MARKERS):
                    result.update(status="game_window_verified_home_review_required",
                                  pid=current_game["Id"],hwnd=current_game["hwnd"],
                                  launch_log_events=events,game_action_performed=True)
                    break
                wait(2)
        except (RuntimeError,OSError,subprocess.SubprocessError) as error:
            result["observation_error"]=str(error)
        atomic_json(ledger,result)
        # Keep the isolated instance for investigation; no follow-up mutation on ambiguous POST.
        return result


def recover(root, app, *, inspect=processes, session_check=current_session,
            verify_window=native_game_window):
    session=session_check()
    ledger=root/"state"/f"endfield-v330-{day()}-launch-game.json"
    if not ledger.is_file():
        return {"status":"no_current_day_pretask","game_action_performed":False}
    record=json.loads(ledger.read_text(encoding="utf-8-sig"))
    if record.get("session")!=session or record.get("submission_attempted") is not True:
        raise RuntimeError("Launch receipt is not bound to this session")
    rows=inspect()
    maa=owned(rows,NAMES["maaend"],session,app/"MaaEnd.exe")
    game=owned(rows,NAMES["game"],session)
    checkpoint=record.get("log_checkpoint")
    since=record.get("log_since")
    events=launch_log_events(app/"debug"/"go-service.log",
                             tuple(checkpoint) if checkpoint is not None else None,since) if type(since) is int else []
    result={"status":"launch_outcome_still_unverified","new_log_markers":events,
            "game_action_performed":False,"login_verified":False}
    if (maa and maa["Id"]==record.get("maa_pid") and game and game.get("hwnd")
            and verify_window(game) and events==LOG_MARKERS):
        if not record.get("pid") or record["pid"]==game["Id"]:
            result.update(status="game_window_verified_home_review_required",
                          pid=game["Id"],hwnd=game["hwnd"])
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("plan","status","recover","launcher","maaend","game"))
    p.add_argument("--transport", choices=("pc",), required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--runtime", type=Path)
    p.add_argument("--app",type=Path)
    p.add_argument("--launcher",type=Path)
    p.add_argument("--launcher-reviewed",action="store_true")
    a=p.parse_args(argv)
    try:
        if a.execute and a.action not in ("launcher","maaend","game"):
            raise ValueError("Plan and status never execute")
        if not a.execute and a.action not in ("status","recover"):
            print(json.dumps({"status":"plan_only","version":VERSION,
                              "ordered_steps":["launcher","maaend","review official launcher Update/Start",
                                               "game with --launcher-reviewed", "review actual game world"],
                              "game_action_performed":False}))
            return 0
        launcher=(a.launcher or configured_path("endfield_launcher")).resolve()
        app=(a.app or install_path("endfield")).resolve()
        if a.execute:
            require_execution("endfield")
            root=(a.runtime or runtime_root()).resolve(strict=True)
            if a.action=="game":
                result=pretask(root,launcher,app,launcher_reviewed=a.launcher_reviewed)
            else:
                result=execute(a.action,root,launcher,app)
        elif a.action=="status":
            result={"status":"process_evidence_only",**describe(processes(),current_session(),launcher,app)}
        else:
            result=recover((a.runtime or runtime_root()).resolve(strict=True),app)
        print(json.dumps(result,ensure_ascii=False))
        return 0 if not a.execute or result["status"] in (
            "already_running_review_window","window_present_reviewer_required",
            "game_window_already_present","game_window_verified_home_review_required") else 2
    except (OSError,RuntimeError,KeyError,ValueError,subprocess.SubprocessError) as e:
        print(json.dumps({"status":"blocked","reason":str(e),"game_action_performed":False},ensure_ascii=False))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
