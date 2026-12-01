"""Supervised GF2 lifecycle on its dedicated MuMu guest, with the host locked."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import json
import time
import uuid

from mumu_guest import Guest, config, guard_replay, proof, record_frame, require_execution, stop, utcnow
from project_paths import runtime_root
from runner import exclusive_lock
from supervised_evidence import Blocked, contained, need, save, sha

ROOT = runtime_root()


def process_session(pid):
    need(hasattr(c, "WinDLL"), "Windows WTS session state is unavailable")
    k = c.WinDLL("kernel32")
    sid = w.DWORD()
    need(type(pid) is int and pid > 0 and k.ProcessIdToSessionId(pid, c.byref(sid))
         and sid.value != 0, "cannot identify the interactive Windows session")
    return sid.value


def locked_session():
    """Read WTS SessionFlags in the same normal Windows session as this process."""
    need(hasattr(c, "WinDLL"), "Windows WTS session state is unavailable")
    k, t = c.WinDLL("kernel32"), c.WinDLL("wtsapi32")
    session_id = process_session(k.GetCurrentProcessId())
    buf, size = c.c_void_p(), w.DWORD()
    t.WTSQuerySessionInformationW.argtypes = [
        w.HANDLE, w.DWORD, c.c_int, c.POINTER(c.c_void_p), c.POINTER(w.DWORD)]
    t.WTSFreeMemory.argtypes = [c.c_void_p]
    need(t.WTSQuerySessionInformationW(None, session_id, 25, c.byref(buf), c.byref(size)),
         "could not query Windows WTSInfoEx")
    try:
        # WTSINFOEXW: DWORD Level, then an 8-aligned union; the level-1
        # prefix is ULONG SessionId, enum SessionState, LONG SessionFlags.
        need(size.value >= 20 and bool(buf.value), "incomplete WTSInfoEx")
        import struct
        level, sid, connection, flags = struct.unpack("<I4xIIi", c.string_at(buf, 20))
        need(level == 1 and sid == session_id and flags == 0,
             "Windows session is unlocked or lock state is unknown")
        return {"id": sid, "connection_state": connection, "state": "locked"}
    finally:
        t.WTSFreeMemory(buf)


def same_session(check, expected):
    state = check()
    need(state["state"] == "locked" and state["id"] == expected["id"],
         "original Windows session is not confirmed locked")
    return {**state, "observed_at": utcnow().isoformat()}


def vm_info(guest):
    stop(guest.root)
    d = json.loads(guest.command([guest.cfg["mumu_cli"], "info", "-v", str(guest.cfg["vm_index"])]))
    need(d["error_code"] == 0 and str(d["index"]) == str(guest.cfg["vm_index"])
         and d["is_main"] is False and type(d["created_timestamp"]) is int
         and d["created_timestamp"] > 0 and type(d["is_android_started"]) is bool
         and type(d["is_process_started"]) is bool, "MuMu guest is not the dedicated configured instance")
    return d


def ctrl(guest, *args):
    stop(guest.root)
    return guest.command([guest.cfg["mumu_cli"], "control", "-v", str(guest.cfg["vm_index"]), *args])


def endpoint_gone(guest):
    """The MuMu forwarding port can linger; check the exact ADB device state."""
    lines = guest.command([guest.cfg["adb_path"], "devices"]).decode("ascii").splitlines()
    need(lines and lines[0].strip() == "List of devices attached", "ADB device list could not be verified")
    rows = [line.split() for line in lines[1:] if line.strip()]
    matches = [row for row in rows if row[0] == guest.cfg["serial"]]
    return not matches or (len(matches) == 1 and matches[0] == [guest.cfg["serial"], "offline"])


def no_pending(root):
    from mumu_daily import ITEMS, current_items, load_record

    guard_replay(root)
    now = utcnow()
    need(not any((load_record(root, g, item, now) or {}).get("status") in {"reserved", "unknown"}
                 for g in ITEMS for item in current_items(root, g, now)),
         "unresolved daily item; reconcile the current run first")


def start_locked(guest, *, resume=False, check=locked_session, pid_session=process_session, wait=time.sleep):
    root = guest.root
    session = check()
    with exclusive_lock(root / "state/pipeline.lock"):
        no_pending(root)
        previous = vm_info(guest)
        if resume:
            need(previous["is_process_started"], "no existing dedicated MuMu boot to resume")
        else:
            need(not previous["is_process_started"] and not previous["is_android_started"],
                 "dedicated MuMu already running; do not start or restart")
        began = same_session(check, session)
        if not resume:
            ctrl(guest, "launch")
        app_requested = False
        for _ in range(36):
            same_session(check, session)
            current = vm_info(guest)
            need(current["created_timestamp"] == previous["created_timestamp"], "MuMu instance changed")
            if current["is_android_started"]:
                need(pid_session(current.get("pid")) == session["id"], "MuMu runs in a different Windows session")
                need(f'{current.get("adb_host_ip")}:{current.get("adb_port")}' == guest.cfg["serial"],
                     "MuMu reported a different ADB endpoint")
                if not app_requested:
                    try:
                        status = guest.command([guest.cfg["adb_path"], "connect", guest.cfg["serial"]])
                        need(status.startswith((b"connected to ", b"already connected to ")), "ADB connect failed")
                        need(guest.adb("get-state").strip() == b"device" and
                             guest.adb("shell", "getprop", "sys.boot_completed").strip() == b"1",
                             "Android is not yet ready")
                        paths = guest.adb("shell", "pm", "path", guest.package)
                    except Blocked:
                        wait(2)
                        continue  # Loopback may be offline for a while, even after MuMu reports started.
                    need(any(line.startswith(b"package:/") for line in paths.splitlines()),
                         "official GF2 package is not installed")
                    if resume:
                        names = adb_processes(guest)
                        need(not package_running(names, guest.package), "GF2 is already active; do not relaunch")
                    same_session(check, session)
                    launch = json.loads(ctrl(guest, "app", "launch", "-pkg", guest.package))
                    need(launch.get("errcode") == 0, "MuMu did not accept GF2 launch")
                    app_requested = True
                try:
                    frame = guest.capture()
                except (Blocked, ValueError):
                    pass  # Boot may still be settling. Never resend launch or any input.
                else:
                    return {**record_frame(root, frame), "status": "locked_focused_guest_ready",
                            "host_before": began, "host_after": same_session(check, session)}
            wait(2)
        raise Blocked("locked launch did not yield a focused GF2 frame; inspect without relaunching")


def adb_processes(guest):
    names = guest.adb("shell", "ps", "-A", "-o", "NAME").decode("ascii").splitlines()
    need(names and names[0].strip() == "NAME" and len(names) > 1, "guest process list is unverified")
    return names[1:]


def package_running(names, package):
    return any(name.strip().split(":")[0] == package for name in names)


def close_locked(guest, ref, *, check=locked_session, pid_session=process_session,
                 gone=endpoint_gone, wait=time.sleep, completion_check=None, partial_reason=None):
    root = guest.root
    session = check()
    with exclusive_lock(root / "state/pipeline.lock"):
        no_pending(root)
        coverage = completion_check(root, utcnow()) if completion_check is not None else None
        if coverage is not None:
            need(coverage["verified_complete"] or
                 (isinstance(partial_reason, str) and bool(partial_reason.strip())),
                 "GF2 daily incomplete; review " + ", ".join(coverage["blocked_items"]) +
                 ". Use --partial-close-reason only for separately authorized incomplete cleanup.")
        pre = proof(root, ref, guest.game, guest.cfg, utcnow())
        need("navigation_anchor" not in pre and guest.identity() == pre["identity"],
             "close requires the current reviewed focused GF2 guest")
        instance = vm_info(guest)
        need(pid_session(instance.get("pid")) == session["id"], "MuMu runs in a different Windows session")
        before = same_session(check, session)
        p = contained(root, "evidence/guest/" + uuid.uuid4().hex + "-close.json")
        source = contained(root, ref)
        row = {"schema": 1, "status": "close_started_no_retry", "host_before": before,
               "guest_identity": pre["identity"], "created_timestamp": instance["created_timestamp"],
               "start_probe": {"path": source.relative_to(root).as_posix(), "sha256": sha(source.read_bytes())}}
        if coverage is not None:
            row["daily_coverage"] = {key: coverage[key] for key in
                                     ("day", "status", "verified_complete", "blocked_items")}
            if not coverage["verified_complete"]:
                row["daily_coverage"]["partial_close_reason"] = partial_reason.strip()
        save(p, row, exclusive=True)
        guest.adb("shell", "am", "force-stop", guest.package)
        need(guest.adb("shell", "cat", "/proc/sys/kernel/random/boot_id").decode("ascii").strip()
             == pre["identity"]["boot"], "guest rebooted during close")
        need(not package_running(adb_processes(guest), guest.package), "GF2 app exit unverified")
        app_after = same_session(check, session)
        ctrl(guest, "shutdown")
        for _ in range(20):
            current = vm_info(guest)
            need(current["created_timestamp"] == instance["created_timestamp"], "MuMu instance changed")
            if not current["is_process_started"] and not current["is_android_started"] and gone(guest):
                after = same_session(check, session)
                result = {**row, "status": "locked_guest_stopped", "app_stopped": True,
                          "vm_stopped": True, "adb_no_live_device": True,
                          "app_after": app_after, "host_after": after}
                save(p, result)
                return {**result, "close_proof": p.relative_to(root).as_posix()}
            wait(1)
        raise Blocked("MuMu close not fully verified; inspect without repeating")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("session", "start", "resume-boot", "close"))
    p.add_argument("--probe-proof")
    p.add_argument("--reviewed-frame", action="store_true")
    p.add_argument("--partial-close-reason", help="Separately authorized incomplete cleanup, not daily success")
    a = p.parse_args(argv)
    try:
        need(a.action == "close" or a.partial_close_reason is None, "partial close reason is for close only")
        if a.action == "session":
            result = locked_session()
        else:
            require_execution("gf2")
            guest = Guest(ROOT, "gf2", config("gf2"))
            if a.action in ("start", "resume-boot"):
                result = start_locked(guest, resume=a.action == "resume-boot")
            else:
                need(a.probe_proof and a.reviewed_frame, "fresh reviewed GF2 probe is required")
                from mumu_daily import gf2_daily_completion
                result = close_locked(guest, a.probe_proof, completion_check=gf2_daily_completion,
                                      partial_reason=a.partial_close_reason)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (Blocked, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
