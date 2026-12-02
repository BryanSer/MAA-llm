"""Verify persisted MXU task receipts and separate visual evidence without contacting the game."""
from pathlib import Path

from endfield_extra_audit import png, read, sha, within
from policy_integrity import read_policy

STAGES = {"visit-friends":"visits", "dijiang-cabins":"cabins", "environment-monitoring":"environment_monitoring",
          "elastic-sell":"stock_sell", "elastic-buy":"stock_buy"}


def native_proof(root, day, phase):
    key = day.replace("-", "")
    state = root/"state"
    pointer = state/f"endfield-v330-{day}-{phase}.attempt.json"
    if phase.startswith("elastic-"):
        pointer = state/f"endfield-stock-{day}-{phase.split('-')[1]}.attempt.json"
    elif phase == "environment-monitoring":
        pointer = state/f"endfield-regional-{day}-environment-monitoring.attempt.json"
    spec = read_policy("endfield-mxu-daily.json")["native"][phase]
    if phase == "environment-monitoring" and not pointer.exists():
        path = root/"evidence"/f"endfield-{key}-wuling-environment-visual.json"
        r = read(path)
        terminals = r["terminals"]
        if (r["game_day"] != day or r["scope"] != "wuling_environment_monitoring" or
                r["maa_version"] != "v3.3.0" or r["visual_verified"] is not True or
                sorted(t["name"] for t in terminals) != sorted(spec["terminals"])):
            raise ValueError("Need both verified monitoring terminals")
        for terminal in terminals:
            png(terminal["before"],root); png(terminal["after"],root)
            route = terminal["route"]
            if (not terminal["new"] or route["sha256"] != sha(within(route["path"],root)) or
                    not read(route["path"]).get("status","").endswith(": Succeeded")):
                raise ValueError("Unverified monitoring route")
        return path
    link = read(pointer)
    if link.get("status") == "verified":
        folder = within(link["run_dir"],root/"runs")
        out = folder/"summary.json"
        s = read(out)
        if (link.get("summary_sha256") != sha(out) or s.get("game_day") != day or s.get("phase") != phase
                or s.get("verified") is not True or s.get("automation_succeeded") is not True
                or s.get("maa_version") != "v3.3.0" or s.get("status") != "verified"):
            raise ValueError("Unverified native summary")
        for shot in s["visual_review"]["screens"].values(): png(shot,root)
        return out
    # Receipts from the supervised field run have an independent, hash-bound visual reconciliation.
    path = root/"evidence"/f"endfield-{key}-four-dailies-verified.json"
    if not path.exists():
        raise ValueError("Existing attempt: " + str(link.get("status","unknown")))
    r = read(path)
    ref = r["native_receipts"][phase]
    original = within(ref["path"],state)
    s = read(original)
    if (r["game_day"]!=day or s["day"]!=day or s["version"]!="v3.3.0" or
            s["entry"]!=spec["entry"] or s["source_hash"]!=spec["definition_sha256"] or
            s["scope"]!=phase or s["result"]!=link.get("result") or sha(original)!=ref["sha256"] or
            s["state"]["overall_status"]!="Succeeded" or s["state"]["statuses"]!={"dot-ui-"+phase:"succeeded"}):
        raise ValueError("Unverified native task binding")
    if phase == "visit-friends":
        png(r["visits"]["before"],root); png(r["visits"]["after"],root)
        if r["visits"]["remaining_after"] != [0,0]: raise ValueError("Visit quota remains")
    elif phase == "dijiang-cabins":
        png(r["base"]["after"],root)
        if "FinishDijiangRewards" not in r["base"]["confirmed"]: raise ValueError("Incomplete base review")
    else:
        for reg in ("valley","wuling"):
            png(r[reg]["before"],root)
            png(r[reg]["after_sale" if phase=="elastic-sell" else "after_buy"],root)
    return path


def merge_stages(rows, root, day):
    if not (any((root/"state").glob(f"endfield-v330-{day}-*.attempt.json")) or
            any((root/"runs").glob("endfield-v330-"+day.replace("-","")+"*")) or
            (root/"state"/f"endfield-{day}-safe-maintenance.attempt.json").exists()):
        return
    for phase, name in STAGES.items():
        stage = "endfield."+name
        row = next((x for x in rows if x["stage"]==stage),None)
        if row is None:
            row = {"game":"endfield","stage":stage,"status":"review_required","no_replay":True}
            rows.append(row)
        try:
            path = native_proof(root,day,phase)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            if row["status"]!="recorded_verified": row["reason"]=str(exc)
        else:
            row.update(status="recorded_verified",receipt=str(path),receipt_sha256=sha(path))
            row.pop("reason",None)
