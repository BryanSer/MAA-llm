"""Bounded production lifecycle for the reviewed MaaEnd PC controller.

Default operations are read-only. No direct game launch, force termination,
security settings changes or administrator approval automation.
"""
from __future__ import annotations

import argparse
import ctypes
import functools
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

import endfield_mxu_basic as m
from endfield_mxu_close import get_process, process_api, snapshot_process
from endfield_mxu_port import discover, localhost_json, netstat_snapshot
from runner import exclusive_lock

# Each command is specific to a reviewed screen, not a general-purpose click API.
STEPS = {
    "daily": ((1232,28), ((1218,14,1247,43),(370,146,435,173),(229,550,295,587))),
    "menu": ((67,584), ((45,565,91,605),(1197,13,1230,41))),
    "return-confirm": ((804,467), ((547,342,739,373),(774,450,849,480))),
    "title": ((27,669), ((14,657,41,681),(1140,368,1260,388),(1178,146,1266,174),(516,320,698,360))),
    "quit-confirm": ((736,430), ((573,339,705,360),(705,416,807,445),(480,416,615,445))),
}
# A launcher window, patch screen, or elevation prompt is not a started game.
MAA_BINARY_SHA256 = "68f6d088048c2613202d9ed32ff3ee4b5dc863ce86a960962ef37366ff1adcea"
PROCESS_NAMES = ("Endfield", "MaaEnd", "Games", "Launcher", "consent", "go-service", "cpp-algo")


def list_processes():
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    names = ",".join(f"'{name}'" for name in PROCESS_NAMES)
    command = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
        f"$p=@(Get-Process -Name @({names}) -ErrorAction SilentlyContinue); "
        "ConvertTo-Json -InputObject @($p | ForEach-Object {"
        "[pscustomobject]@{name=$_.ProcessName;pid=$_.Id;session=$_.SessionId;"
        "hwnd=$_.MainWindowHandle.ToInt64();title=$_.MainWindowTitle}}) -Compress")
    data = subprocess.check_output([str(shell), "-NoProfile", "-NonInteractive", "-Command", command], timeout=15)
    return json.loads(data.decode("utf-8-sig"))


def process_image(pid):
    from ctypes import wintypes as w
    kernel = process_api()
    handle = get_process(kernel,pid)
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = w.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(handle,0,buf,ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(buf.value).resolve(strict=True)
    finally:
        kernel.CloseHandle(handle)


def one(rows, name):
    found = [r for r in rows if r["name"].casefold() == name.casefold()]
    if len(found) > 1:
        raise RuntimeError("Multiple candidates: " + name)
    return found[0] if found else None


def game_process(rows, exe):
    game = one(rows,"Endfield")
    if game and process_image(game["pid"]) != exe:
        raise RuntimeError("Running game is not the configured Endfield executable")
    return game


def guard(runtime, session=None):
    if (runtime/"STOP").exists():
        raise RuntimeError("STOP requested")
    rows = list_processes()
    for row in rows:
        if row["name"].lower() in {"consent","go-service","cpp-algo"} and (session is None or row["session"]==session):
            raise RuntimeError("UAC is pending or a MaaEnd worker is active")
    return rows


def peer(app, rows):
    maa = one(rows,"MaaEnd")
    if not maa or process_image(maa["pid"]) != (app/"MaaEnd.exe").resolve(strict=True):
        raise RuntimeError("Start the configured MaaEnd once or reuse its existing user-approved session")
    options = m.config(app/"config"/"mxu-MaaEnd.json")["settings"]
    if options.get("webServerEnabled") is not True:
        raise RuntimeError("MaaEnd local API disabled")
    host = discover(netstat_snapshot(),maa["pid"],int(options.get("webServerPort",12701)))
    if host["framework"] != m.FRAMEWORK:
        raise RuntimeError("MaaFramework version not reviewed")
    api = functools.partial(localhost_json,host["port"])
    idle(api)
    return maa,api


def idle(api):
    if any(x.get("is_running") is not False for x in api("/maa/state")["instances"].values()):
        raise RuntimeError("MaaEnd is still running or state is uncertain")


def wait_game(exe, session, seconds=45):
    deadline=time.monotonic()+seconds
    while True:
        g=game_process(list_processes(),exe)
        if g and g["session"]==session and g["hwnd"] and g["title"]=="Endfield":
            try:
                m.window_check(g["hwnd"],g["pid"])
            except RuntimeError:
                pass
            else:
                return g
        if time.monotonic()>=deadline:
            return None
        time.sleep(1)


def launcher_for_reuse(rows, path, sha256, session):
    row = one(rows, "Games")
    if not row:
        return None
    if not path or not sha256:
        raise RuntimeError("Pin the verified Games.exe path and hash before reusing it")
    path = path.resolve(strict=True)
    if (path.name.casefold() != "games.exe" or process_image(row["pid"]) != path
            or row["session"] != session or m.digest(path) != sha256.lower()):
        raise RuntimeError("Running launcher path, hash or session does not match the approved profile")
    return row


# UI Automation operates on the verified existing window only. No keystrokes,
# coordinates, elevation, process creation of game binaries, or tray fallback.
LAUNCHER_UIA = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$src=@'
using System;
using System.Runtime.InteropServices;
public static class EndfieldDesktop {
  [DllImport("user32.dll")] public static extern IntPtr OpenInputDesktop(uint f, bool inherit, uint rights);
  [DllImport("user32.dll")] public static extern bool CloseDesktop(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern bool GetUserObjectInformation(IntPtr h,int i,System.Text.StringBuilder b,int len,out int needed);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  public static bool IsDefault() {
    IntPtr h=OpenInputDesktop(0,false,1);
    if(h==IntPtr.Zero) return false;
    try { var b=new System.Text.StringBuilder(64); int n;
      return GetUserObjectInformation(h,2,b,128,out n) && b.ToString()=="Default";
    } finally { CloseDesktop(h); }
  }
}
'@
Add-Type -TypeDefinition $src
$h=[IntPtr]__HWND__
if (-not [EndfieldDesktop]::IsDefault() -or -not [EndfieldDesktop]::IsWindowVisible($h) -or [EndfieldDesktop]::IsIconic($h)) { 'desktop_or_window_unavailable'; return }
$root=[Windows.Automation.AutomationElement]::FromHandle($h)
if ($root.Current.ProcessId -ne __PID__) { 'launcher_window_changed'; return }
$begin=''+[char]0x5f00+[char]0x59cb+[char]0x6e38+[char]0x620f
$title=''+[char]0x7ec8+[char]0x672b+[char]0x5730
# Confirm the Endfield product within the same window before an exact-button invoke.
$fullTitle=''+[char]0x660e+[char]0x65e5+[char]0x65b9+[char]0x821f+[char]0xff1a+$title
if ($root.Current.Name -ne $title -and $root.Current.Name -ne $fullTitle) {
  $titleCondition=[Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::NameProperty,$fullTitle)
  $chosen=@($root.FindAll([Windows.Automation.TreeScope]::Descendants,$titleCondition) | Where-Object {
    $selected=$null
    $_.Current.ProcessId -eq __PID__ -and -not $_.Current.IsOffscreen -and
    $_.TryGetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern,[ref]$selected) -and $selected.Current.IsSelected
  })
  if ($chosen.Count -ne 1) { 'endfield_product_not_verified'; return }
}
$byName=[Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::NameProperty,$begin)
$byType=[Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,[Windows.Automation.ControlType]::Button)
$cond=[Windows.Automation.AndCondition]::new($byName,$byType)
$buttons=@($root.FindAll([Windows.Automation.TreeScope]::Descendants,$cond) | Where-Object {
  $_.Current.ProcessId -eq __PID__ -and $_.Current.IsEnabled -and -not $_.Current.IsOffscreen
})
if ($buttons.Count -ne 1) { 'start_button_not_verified'; return }
$invoke=$null
if (-not $buttons[0].TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern,[ref]$invoke)) { 'start_button_not_invokable'; return }
if (-not [EndfieldDesktop]::IsDefault()) { 'desktop_or_window_unavailable'; return }
$invoke.Invoke()
'invoked'
"""


def invoke_launcher(launcher):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = LAUNCHER_UIA.replace("__HWND__", str(int(launcher["hwnd"]))).replace("__PID__", str(int(launcher["pid"])))
    return subprocess.check_output([str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
                                   timeout=18).decode("ascii").strip()


def start(args, exe):
    rows = guard(args.runtime)
    current = game_process(rows, exe)
    if current:
        m.window_check(current["hwnd"], current["pid"])
        return {"status": "already_running", "pid": current["pid"], "home_verified": False}
    if not one(rows, "Games"):
        return {"status": "launcher_not_running_no_prompt", "home_verified": False}
    maa, _ = peer(args.app, rows)
    launcher = launcher_for_reuse(rows, args.games_exe, args.games_sha256, maa["session"])
    if not launcher["hwnd"]:
        return {"status": "launcher_window_unavailable_no_prompt", "home_verified": False}
    status_file = args.runtime / "state" / ("endfield-reuse-start-" + m.day() + ".json")
    if status_file.exists() and m.config(status_file).get("status") in {"launch_requested", "launch_uncertain"}:
        raise RuntimeError("Earlier launch result uncertain; inspect it before another start")
    result = {"status": "launch_requested", "home_verified": False}
    m.summary(status_file, result)
    try:
        outcome = invoke_launcher(launcher)
        if outcome == "invoked":
            game = wait_game(exe, maa["session"])
            if game:
                result.update(status="game_window_verified", pid=game["pid"])
            else:
                result["status"] = "launch_uncertain"
        elif outcome in {"desktop_or_window_unavailable", "launcher_window_changed",
                         "endfield_product_not_verified", "start_button_not_verified",
                         "start_button_not_invokable"}:
            result["status"] = outcome
        else:
            result["status"] = "launch_uncertain"
    except (OSError, subprocess.SubprocessError, RuntimeError):
        result["status"] = "launch_uncertain"
    m.summary(status_file, result)
    return result


def classify(frame, template_dir):
    from PIL import Image, ImageChops
    matched=[]
    with Image.open(frame) as actual:
        a=actual.convert("L")
        if a.size!=(1280,720):
            return None
        for name, (_, boxes) in STEPS.items():
            with Image.open(template_dir/(name+".png")) as ref:
                b=ref.convert("L")
                if b.size!=a.size:
                    raise RuntimeError("Invalid reference size")
                def mask(im, box):
                    return im.crop(box).point(lambda v:255 if v>=200 else 0)
                if all(ImageChops.difference(mask(a,k),mask(b,k)).histogram()[255] <= 38 for k in boxes):
                    matched.append(name)
    if len(matched)>1:
        raise RuntimeError("Ambiguous exit screen")
    return matched[0] if matched else None


def exit_game(args, exe, *, expected=None):
    rows=guard(args.runtime)
    game=game_process(rows,exe)
    if not game:
        return {"status":"already_exited","game_closed":True}
    identity=snapshot_process(game["pid"])
    if expected is not None and identity!=expected:
        raise RuntimeError("Game instance changed since completion check")
    maa,api=peer(args.app,rows)
    if maa["session"]!=game["session"]:
        raise RuntimeError("MaaEnd and game are not in the same interactive session")
    hwnd,pid=game["hwnd"],game["pid"]
    m.window_check(hwnd,pid)
    templates=args.reference_dir.resolve(strict=True)
    if not all((templates/(key+".png")).is_file() for key in STEPS):
        raise RuntimeError("All five locally reviewed exit references are required")
    route="/maa/instances/dot-safe-lifecycle-exit-"+uuid.uuid4().hex[:8]
    directory=args.runtime/"runs"/route.rsplit("/",1)[-1]
    directory.mkdir(parents=True)
    kernel=process_api()
    handle=get_process(kernel,pid)
    log={"status":"closing","game_closed":False,"steps":[],"pid":pid,"run_dir":str(directory)}
    created=False
    try:
        api(route,{},method="PUT"); created=True
        api(route+"/connect",{"type":"Win32","handle":hwnd,"screencap_method":32,"mouse_method":1,"keyboard_method":1})
        for _ in range(20):
            if api("/maa/state")["instances"][route.rsplit("/",1)[-1]].get("connected"):
                break
            time.sleep(.5)
        else:
            raise RuntimeError("MaaEnd could not connect for normal exit")
        deadline=time.monotonic()+95
        index=-1
        while time.monotonic()<deadline:
            if kernel.WaitForSingleObject(handle,0)==0:
                log.update(status="closed",game_closed=True)
                return log
            rows=guard(args.runtime,game["session"]);idle(api)
            current=game_process(rows,exe)
            if not current or current["hwnd"]!=hwnd or snapshot_process(pid)!=identity:
                raise RuntimeError("Game process/window changed during exit")
            frame=directory/"latest.png"
            m.screenshot(api,route,frame)
            label=classify(frame,templates)
            next_index=list(STEPS).index(label) if label else -1
            if next_index<=index:  # loading screen or last button still visible: never click twice
                time.sleep(1)
                continue
            if index>=0 and next_index!=index+1:
                raise RuntimeError("Unexpected exit screen transition")
            x,y=STEPS[label][0]
            m.window_check(hwnd,pid)
            api(route+"/click",{"x":x,"y":y})
            index=next_index
            log["steps"].append(label)
            m.summary(directory/"summary.json",log)
            if label=="quit-confirm":
                if kernel.WaitForSingleObject(handle,20000)==0:
                    log.update(status="closed",game_closed=True)
                    return log
                raise RuntimeError("Exit confirmation sent but process did not end; no forced fallback")
            time.sleep(2)
        raise RuntimeError("No recognized exit screen or transition timed out; no unchecked clicks")
    except (OSError,RuntimeError,ValueError,KeyError) as e:
        log["reason"]=str(e)
        return log
    finally:
        if not log["game_closed"]:
            log["status"]="unconfirmed"
        m.summary(directory/"summary.json",log)
        kernel.CloseHandle(handle)
        if created:
            try:
                api(route,method="DELETE")
            except OSError:
                pass


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("status","start","exit"))
    p.add_argument("--profile",type=Path,default=Path(__file__).resolve().parents[1]/"config.local"/"endfield-lifecycle.json")
    p.add_argument("--app",type=Path)
    p.add_argument("--runtime",type=Path)
    p.add_argument("--game-exe",type=Path)
    p.add_argument("--games-exe",type=Path,help="Verified running official Games.exe for no-prompt reuse")
    p.add_argument("--games-sha256",help="Hash pinned after independent Hypergryph signature verification")
    p.add_argument("--reference-dir",type=Path)
    p.add_argument("--execute",action="store_true")
    args=p.parse_args(argv)
    if args.action!="status" and not args.execute:
        print(json.dumps({"status":"plan_only","action":args.action,"modifies_system_security":False}))
        return 0
    try:
        if args.profile.is_file():
            profile=m.config(args.profile)
            for key in ("app","runtime","game_exe","reference_dir","games_exe"):
                value=profile.get(key)
                if getattr(args,key) is None and value:
                    resolved=Path(value).expanduser()
                    setattr(args,key,resolved if resolved.is_absolute() else args.profile.parent/resolved)
            if args.games_sha256 is None:
                args.games_sha256=profile.get("games_sha256")
        if args.action=="status":
            rows=list_processes()
            game=game_process(rows,args.game_exe.resolve(strict=True)) if args.game_exe else one(rows,"Endfield")
            ready=False
            if game and args.game_exe and game["hwnd"]:
                try:
                    m.window_check(game["hwnd"],game["pid"])
                    ready=True
                except RuntimeError:
                    pass
            print(json.dumps({"status":"game_window_visible" if ready else "inspected",
                              "processes":rows,"game_window_verified":ready,"home_verified":False}))
            return 0
        if not all((args.app,args.runtime,args.game_exe)) or (args.action=="exit" and not args.reference_dir):
            raise ValueError("Need --app, --runtime, --game-exe and for exit --reference-dir")
        if not (args.runtime/"state").is_dir() or not (args.runtime/"runs").is_dir():
            raise ValueError("Need existing trusted runtime with state and runs directories")
        exe=args.game_exe.resolve(strict=True)
        if exe.name.casefold()!="endfield.exe" or not exe.is_file():
            raise ValueError("Expected configured Endfield.exe")
        m.validate_app(args.app)
        if m.digest(args.app/"MaaEnd.exe")!=MAA_BINARY_SHA256:
            raise RuntimeError("MaaEnd executable must match the reviewed release")
        with exclusive_lock(args.runtime/"state"/"pipeline.lock"):
            result=start(args,exe) if args.action=="start" else exit_game(args,exe)
        print(json.dumps(result))
        return 0 if result["status"] in {"game_window_verified","already_running","already_exited","closed"} else 2
    except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError) as e:
        print(json.dumps({"status":"blocked","reason":str(e)}))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
