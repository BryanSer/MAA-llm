"""Supervised scheduled batch: require verified idle clients before any handoff."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess

from project_paths import PROJECT, config_path, runtime_root
from runner import atomic_json, exclusive_lock, game_day

ORDER = ("arknights", "gf2", "endfield", "azur")
ROUTES = (("mumu", 0), ("mumu", 1), ("cloudweb", None), ("cloudshell", None))
PLAN = {
    "arknights": "python scripts/mumu_daily.py plan --game arknights",
    "gf2": "python scripts/workflow.py plan --game gf2 --gf2-profile autonomous",
    "endfield": "python scripts/workflow.py plan --game endfield",
    "azur": "python scripts/azur_workflow.py plan",
}
MANUAL_CHECKLIST = {
    "azur": ("大地图找奇波蛋：手动巡查，独立记录已查区域、未覆盖区域和确认拾取数。",),
}
CLOSE = {
    "arknights": "Review the configured Arknights guest, pending submissions and workers; use its verified close path (finish-game.ps1 for a complete receipt) and stop only reviewed idle MuMu #0.",
    "gf2": "Review a fresh guest frame; use gf2_locked.py close-guest with valid probe proof and, if incomplete, an authorized partial reason.",
    "endfield": "Use the existing reviewed CloudWeb close step (workflow.py plan --game endfield); never interrupt MaaEnd or a pending submission.",
    "azur": "Close only the verified idle CloudShell window with its own close path; preserve exploration STOP and pending sightings, never close shared Chrome."
}
HOST = {
    "endfield": "endfield", "maaend-cloud": "endfield", "go-service": "endfield",
    "cpp-algo": "endfield", "azp-cloud": "azur", "blue-browser-window": "azur",
    "maa": "arknights", "managed-worker": "worker",
}


def options():
    data = json.loads(config_path("scheduled-daily.json").read_text(encoding="utf-8-sig"))
    games = data["games"]
    if (data["schema"] != 1 or data["schedule"] != "05:00 Asia/Shanghai" or tuple(g["game"] for g in games) != ORDER
            or tuple((g["transport"], g.get("instance")) for g in games) != ROUTES
            or any(not isinstance(g.get("label"), str) or not g["label"].strip()
                   for g in games)
            or type(data["max_attempts"]) is not int or not 1 <= data["max_attempts"] <= 3):
        raise ValueError("Scheduled policy does not match the four dedicated transports or retry limit")
    return data


def inventories(session, shell_pid):
    """Observe only; no command line, path or account information leaves the process."""
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    guard = str(PROJECT / "scripts/game-worker-guard.ps1").replace("'", "''")
    root = str(runtime_root()).replace("'", "''")
    query = fr"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
. '{guard}'
$all=@(Get-Process)
$shell=@($all | Where-Object {{ $_.Id -eq {shell_pid:d} -and $_.SessionId -eq {session:d} }})
$cim=Get-CimInstance Win32_Process -Filter ('ProcessId='+{shell_pid:d})
$owner=Invoke-CimMethod -InputObject $cim -MethodName GetOwnerSid
if($shell.Count -ne 1 -or $owner.ReturnValue -ne 0 -or $owner.Sid -ne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value) {{ throw 'Cannot verify interactive desktop owner' }}
$names=@('endfield','maaend-cloud','go-service','cpp-algo','azp-cloud','maa','maaend')
$hits=@(foreach($p in $all) {{
  $name=$p.ProcessName.ToLowerInvariant()
  if($name -in $names) {{ @{{name=$name;pid=$p.Id;session=$p.SessionId}} }}
  if($name -in @('chrome','msedge') -and $p.MainWindowTitle -like '*{chr(34013)+chr(33394)+chr(26143)+chr(21407)}*') {{ @{{name='blue-browser-window';pid=$p.Id;session=$p.SessionId}} }}
}})
$projectScripts=Split-Path -Parent '{guard}'
foreach($p in Get-CimInstance Win32_Process) {{
  if($p.Name -notmatch '^python(w)?\.exe$') {{ continue }}
  $cmd=$p.CommandLine
  $extended=$cmd -match '(?i)(?:[\\/]|\s)(?:azp|azur_[\w]+|endfield_cloud[\w]*|gf2_[\w]+|mumu_guest|workflow|mumu_daily)\.py(?:"|\s)' -and $cmd -match '(?:^|\s)--execute(?:\s|$)'
  $standard=(Test-DailyGameWorker -ProcessName $p.Name -CommandLine $cmd -ProjectRoot $projectScripts) -or (Test-DailyGameWorker -ProcessName $p.Name -CommandLine $cmd -ProjectRoot '{root}')
  if($extended -or $standard -or ($p.SessionId -eq {session:d} -and -not $cmd)) {{ $hits+=@{{name='managed-worker';pid=$p.ProcessId;session=$p.SessionId}} }}
}}
ConvertTo-Json -InputObject $hits -Compress
"""
    # Transmit UTF-8 JSON from the Windows inventory.
    raw = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", query],
                         capture_output=True, text=True, encoding="utf-8", check=True, timeout=25)
    data = json.loads(raw.stdout)
    if not isinstance(data, list) or any(
            r.get("name") not in {*HOST, "maaend"} or type(r.get("pid")) is not int
            or type(r.get("session")) is not int for r in data):
        raise ValueError("Unexpected desktop inventory")
    return data


def guest_inventory():
    from gf2_locked import vm_info
    from mumu_guest import Guest, config
    rows = []
    for game, (_, index) in zip(ORDER[:2], ROUTES[:2]):
        cfg = config(game)
        if cfg["vm_index"] != index:
            raise ValueError("Configured MuMu guest no longer matches scheduled instance")
        vm = vm_info(Guest(runtime_root(), game, cfg))
        if any(type(vm.get(key)) is not bool for key in ("is_android_started", "is_process_started")):
            raise ValueError("MuMu omitted instance/process state")
        if (vm["is_android_started"] and
                (not vm["is_process_started"] or f'{vm.get("adb_host_ip")}:{vm.get("adb_port")}' != cfg["serial"])):
            raise ValueError("MuMu Android and process state or serial disagree")
        if vm["is_process_started"]:
            if type(vm.get("pid")) is not int or vm["pid"] <= 0:
                raise ValueError("Missing dedicated MuMu process identity")
            rows.append({"name": f"mumu-vm-{index}", "game": game, "vm_index": index, "pid": vm["pid"],
                         "created_timestamp": vm["created_timestamp"], "serial": cfg["serial"]})
    return rows


def preflight(sessions=None, enumerate_host=inventories, guests=guest_inventory, idle=None):
    from workflow import cloud_windows_sessions, maaend_idle
    sessions = sessions or cloud_windows_sessions
    idle = idle or maaend_idle
    try:
        session, caller, shell = sessions()
        if session in (0, 0xffffffff) or caller != session or not shell:
            raise ValueError("Cannot verify the interactive desktop session")
        rows = guests()
        for hit in enumerate_host(session, shell):
            name = hit["name"]
            if name == "maaend":
                try:
                    if hit["session"] == session and idle(hit["pid"]) is True:
                        continue
                except (ValueError, RuntimeError, OSError, KeyError, subprocess.SubprocessError):
                    pass
            rows.append({**hit, "game": HOST.get(name, "endfield")})
        if sessions() != (session, caller, shell):
            raise ValueError("Desktop changed during inventory")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError,
            ImportError, subprocess.SubprocessError) as exc:
        return {"status": "unverified", "reason": str(exc)}
    return {"status": "occupied" if rows else "clear", "occupancy": rows,
            "close_routes": {g: CLOSE[g] for g in ORDER if any(r["game"] == g for r in rows)}}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def local_file(root, value):
    path = (root / value).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Review/evidence must stay inside MAA_RUNTIME_ROOT")
    return path


def text_value(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or "\n" in value or "\r" in value:
        raise ValueError("Report text must be a nonempty single line (maximum 300 characters)")
    return value.strip()


def facts(root, record, game, day, timestamp, max_attempts):
    if record["game"] != game or record["game_day"] != day or record["schema"] != 1:
        raise ValueError("Report identity/game day mismatch")
    reviewed = dt.datetime.fromisoformat(record["reviewed_at"])
    if reviewed.tzinfo is None or game_day(reviewed) != day or not 0 <= (timestamp - reviewed).total_seconds() <= 1800:
        raise ValueError("Review must be from the current game day and not older than 30 minutes")
    status, activity, stamina, attempts = (record[k] for k in ("status", "activity_rewards", "stamina", "attempts"))
    if status not in ("complete", "partial", "blocked") or type(attempts) is not int or not 1 <= attempts <= max_attempts:
        raise ValueError("Unknown outcome or attempt count")
    if status == "blocked" and attempts != max_attempts:
        raise ValueError("Blocked skip requires the configured attempt limit")
    actions = record["actions"]
    if not isinstance(actions, list) or len(actions) > 30:
        raise ValueError("Actions must be a list")
    actions = [text_value(line) for line in actions]
    progress = text_value(record["progress"])
    if activity["status"] not in ("claimed_all", "not_claimed_all", "unknown"):
        raise ValueError("Missing daily activity reward disposition")

    def proof(value):
        path = local_file(root, value)
        if path.suffix.lower() not in (".json", ".png") or not 0 < path.stat().st_size <= 20 * 1024 * 1024:
            raise ValueError("Evidence must be an existing local JSON or PNG artifact")
        changed = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)
        if game_day(changed) != day or (changed - timestamp).total_seconds() > 5:
            raise ValueError("Evidence file is not from the current game day")
        raw = path.read_bytes()
        if path.suffix.lower() == ".json":
            if not isinstance(json.loads(raw.decode("utf-8-sig")), dict):
                raise ValueError("Evidence JSON must be an object")
        elif not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Evidence is not a PNG artifact")
        return {"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(raw).hexdigest()}

    stable_activity = {"status": activity["status"], "detail": text_value(activity["detail"])}
    if activity["status"] != "unknown":
        stable_activity["evidence"] = proof(activity["evidence"])
    elif activity.get("evidence"):
        raise ValueError("Unknown reward status cannot be represented as verified")
    stamina_value = stamina["remaining"]
    if stamina_value is not None and (type(stamina_value) is not int or stamina_value < 0):
        raise ValueError("Stamina must be a nonnegative observed integer or null")
    capacity = stamina.get("max")
    if capacity is not None and (type(capacity) is not int or capacity < 1):
        raise ValueError("Stamina max must be a positive observed integer or null")
    if capacity is not None and stamina_value is None:
        raise ValueError("Report an observed capacity only with a matching stamina reading")
    stable_stamina = {"remaining": stamina_value, "max": capacity, "unit": text_value(stamina["unit"])}
    if stamina_value is not None:
        stable_stamina["evidence"] = proof(stamina["evidence"])
    elif stamina.get("evidence"):
        raise ValueError("Unknown stamina cannot be represented as verified")
    if status == "complete" and (activity["status"] != "claimed_all" or stamina_value is None or not actions):
        raise ValueError("Complete requires actions, observed stamina and claimed daily activity rewards")
    progress_proof = proof(record["progress_evidence"]) if actions or status != "blocked" else None
    return {"status": status, "attempts": attempts, "actions": actions, "progress": progress,
            "progress_evidence": progress_proof, "activity_rewards": stable_activity,
            "stamina": stable_stamina, "reviewed_at": reviewed.isoformat()}


def report(label, evidence):
    stamina = evidence["stamina"]
    capacity = f'/{stamina["max"]}' if stamina["max"] is not None else ""
    value = "未核实" if stamina["remaining"] is None else f'{stamina["remaining"]}{capacity} {stamina["unit"]}'
    rewards = {"claimed_all": "已领齐", "not_claimed_all": "未领齐", "unknown": "未核实"}
    statuses = {"complete": "完成", "partial": "部分完成", "blocked": "阻塞跳过"}
    activity = evidence["activity_rewards"]
    actions = "；".join(evidence["actions"]) or "没有已确认的操作"
    return (f'{label}｜{statuses[evidence["status"]]}（{evidence["attempts"]} 次尝试）\n'
            f'已做：{actions}\n进度：{evidence["progress"]}\n剩余体力：{value}\n'
            f'每日活跃奖励：{rewards[activity["status"]]}（{activity["detail"]}）\n游戏：已核实退出')


def step(args, root, policy, *, observe=preflight, clock=None, cleanup=None):
    if args.action == "preflight":
        result = observe()
        return result, 0 if result["status"] == "clear" else 2
    if not os.environ.get("MAA_RUNTIME_ROOT"):
        raise ValueError("Set an explicit MAA_RUNTIME_ROOT before coordinating the batch")
    now = clock or dt.datetime.now(dt.timezone.utc)
    day = game_day(now)
    state = root / "state" / "scheduled-daily" / (day + ".json")
    if args.action == "status":
        return (read(state) if state.exists() else {"game_day": day, "results": {}}), 0
    if (root / "STOP").exists():
        raise ValueError("STOP prevents scheduled transitions")
    with exclusive_lock(state.with_suffix(".lock")):
        if args.action == "close-idle":
            if not (args.game and args.receipt and args.execute and args.reviewed_idle):
                raise ValueError("close-idle requires --game, --receipt, --reviewed-idle and --execute")
            review = local_file(root, args.receipt)
            if not 0 < review.stat().st_size <= 20 * 1024 * 1024:
                raise ValueError("Invalid size for idle review")
            observed = observe()
            if observed["status"] not in ("occupied", "clear"):
                return {"status": "handoff_blocked", "preflight": observed}, 2
            rows = observed["occupancy"]
            hits = [r for r in rows if r["game"] == args.game]
            if any(r["game"] == "worker" for r in rows) or (root / "STOP").exists():
                raise ValueError("An active automation worker or STOP blocks reviewed cleanup")
            if not hits:
                return {"status": "already_closed", "game": args.game, "preflight": observed}, 0
            if cleanup is None:
                from scheduled_cleanup import close_reviewed as cleanup
            detail = cleanup(root, args.game, review, hits)
            observed = observe()
            closed = observed["status"] in ("occupied", "clear") and not any(
                r["game"] in (args.game, "worker") for r in observed["occupancy"])
            return {"status": "closed" if closed else "close_unverified", "detail": detail,
                    "game": args.game, "preflight": observed}, 0 if closed else 2
        data = read(state) if state.exists() else {"game_day": day, "results": {}}
        results = data["results"]
        idx = len(results)
        if data["game_day"] != day or tuple(results) != ORDER[:idx]:
            raise ValueError("Invalid batch journal order")
        pending = next((g for g, r in results.items() if not r["reported"]), None)
        game = ORDER[idx] if idx < len(ORDER) else None
        if args.action == "reported":
            if not args.execute or not pending or pending != args.game:
                raise ValueError("Only acknowledge the pending report after confirmed delivery")
            results[pending]["reported"] = True
            atomic_json(state, data)
            return {"status": "report_acknowledged", "game": pending}, 0
        if pending and args.action == "next":
            return {"status": "report_pending", "game": pending, "report": results[pending]["report"]}, 0
        if pending or not game:
            if args.action == "next":
                return {"status": "batch_complete"}, 0
            raise ValueError("Pending report or no game to record")
        observed = observe()
        if observed["status"] != "clear":
            return {"status": "handoff_blocked", "preflight": observed}, 2
        if (root / "STOP").exists() or game_day(clock or dt.datetime.now(dt.timezone.utc)) != day:
            raise ValueError("STOP or game-day change during inventory; do not proceed")
        if args.action == "next":
            ready = {"status": "ready", **policy["games"][idx], "attempt_limit": policy["max_attempts"],
                     "plan": PLAN[game], "close_route": CLOSE[game]}
            if game in MANUAL_CHECKLIST:
                ready["manual_checklist"] = list(MANUAL_CHECKLIST[game])
            return ready, 0
        if not args.execute or args.game != game or not args.receipt:
            raise ValueError("Record only the expected game using --receipt and --execute")
        review = local_file(root, args.receipt)
        if review.suffix.lower() != ".json" or not 0 < review.stat().st_size <= 64 * 1024:
            raise ValueError("Report review must be a local JSON file up to 64 KiB")
        evidence = facts(root, read(review), game, day, now, policy["max_attempts"])
        results[game] = {"reported": False, "evidence": evidence,
                         "report": report(policy["games"][idx]["label"], evidence)}
        atomic_json(state, data)
        return {"status": "report_pending", "game": game, "report": results[game]["report"]}, 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "status", "next", "record", "reported", "close-idle"))
    parser.add_argument("--game", choices=ORDER)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--reviewed-idle", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action not in ("record", "reported", "close-idle") and (args.game or args.receipt or args.execute):
            raise ValueError("Unexpected options for a read-only action")
        if args.action != "close-idle" and args.reviewed_idle:
            raise ValueError("--reviewed-idle is for close-idle only")
        if args.action == "reported" and args.receipt:
            raise ValueError("reported only acknowledges delivery")
        result, code = step(args, runtime_root(), options())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, ImportError, subprocess.SubprocessError) as exc:
        result, code = {"status": "blocked", "reason": str(exc)}, 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
