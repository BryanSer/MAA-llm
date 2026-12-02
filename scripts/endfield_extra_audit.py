"""Read-only extra-task audit. No API, SDK, subprocess or execution-adapter imports."""
import datetime as dt
import hashlib
import json
import struct
from pathlib import Path

def read(path): return json.loads(Path(path).read_text(encoding="utf-8-sig"))
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def within(path, root):
    p=Path(path).resolve();p.relative_to(Path(root).resolve());return p
def png(value,root):
    p=within(value["path"],root);b=p.read_bytes()
    if len(b)<24 or not b.startswith(b"\x89PNG\r\n\x1a\n") or struct.unpack("!II",b[16:24])!=(1280,720) or sha(p)!=value["sha256"]:
        raise ValueError("Missing/changed 1280x720 evidence")

CREDIT_LIMITED = {"unaffordable", "budget_limit", "item_price_limit", "refresh_unaffordable",
                  "refresh_budget_limit", "reviewed_policy_stop"}


def recorded_credit(p, link, run, root, current_day):
    """Check the native v3.3 credit receipts already present in the shared runtime."""
    receipt = within(link["receipt"], run)
    if receipt != run/"native-receipt.json" or link.get("status") != "verified" or sha(receipt) != link.get("sha256"):
        raise ValueError("Credit receipt binding mismatch")
    r = read(receipt)
    if (r.get("game"), r.get("game_day"), r.get("schema"), r.get("version"), r.get("framework"), r.get("status")) != (
            "endfield", current_day, "endfield-credit-supervised-v330", "v3.3.0", "v6.0.0-beta.3", "verified"):
        raise ValueError("Unexpected credit receipt")
    scope = ".".join([r["phase"], "global", r["unit"] or "all", str(r["cycle"])])
    if (r["scope"] != scope or not r["phase"].startswith("credit-") or
            p != Path(root).resolve()/"state"/f"endfield-extras-{current_day}-{scope}.attempt.json"):
        raise ValueError("Incorrect credit scope")
    before = r["review"]
    if before.get("supervised") is not True or any(before[k] != r[k] for k in ("phase","game_day","cycle","unit")):
        raise ValueError("Credit review mismatch")
    proofs = r["proofs"]
    if proofs["before"] != before["evidence"]: raise ValueError("Credit evidence mismatch")
    for proof in proofs.values(): png(proof, root)
    if r.get("observation_only"):
        if r["reserved_cost"] != 0 or r["outcome"] not in (
                "sold_out","not_on_shelf","nothing_claimable","daily_limit_used_up",*CREDIT_LIMITED):
            raise ValueError("Invalid credit observation")
    else:
        ids = r["response"]["taskIds"]; state = r["native_state"]; key = r["request"]["selected_task_id"]
        if (len(ids) != 1 or type(ids[0]) is not int or state["pending_task_ids"] != ids or
                state["overall_status"] != "Succeeded" or state["mappings"] != {str(ids[0]):key} or
                state["statuses"] != {key:"succeeded"} or r["after_facts"].get("visually_confirmed") is not True
                or "after" not in proofs or type(r["reserved_cost"]) is not int or r["reserved_cost"] < 0):
            raise ValueError("Unverified credit transaction")
        expected = before["balance"] - r["reserved_cost"] + r["after_facts"].get("awarded",0)
        if r["after_facts"]["balance_after"] != expected: raise ValueError("Credit delta mismatch")
    return {**r, "run_dir":str(run), "receipt_path":str(receipt)}

def validate_record(ledger,root,current_day):
    p=within(ledger,root);l=read(p);run=within(l["run_dir"],Path(root)/"runs")
    if l.get("schema") == "endfield-credit-supervised-v330":
        return recorded_credit(p,l,run,root,current_day)
    s=run/"summary.json";r=read(s)
    if l.get("status")!="verified" or l.get("summary_sha256")!=sha(s):raise ValueError("Unverified/changed ledger")
    if r.get("game")!="endfield" or r.get("game_day")!=current_day:
        raise ValueError("Wrong schema/game/day")
    # The old digest identifies real, immutable exact-80%-only receipts.
    if r.get("policy_sha256") not in {sha(Path(__file__).with_name("endfield-extra-policy.json")),
                                       "c5e4aa6e30f262fb18c5ca25ab3d9f0a3b6f77c5e6464f4948b1fac5b01b26b8"}:
        raise ValueError("Receipt policy changed")
    version = (r.get("schema"), r.get("maa_version"), r.get("framework_version"))
    if version == ("endfield-extras-mxu-v1","v3.3.0","v6.0.0-beta.3"):
        if r["phase"] not in ("gifts","recycle") and not r["phase"].startswith("credit-"): raise ValueError("Unsupported MXU extra")
    elif version != ("endfield-extras-v1","v3.1.0","v5.16.1"):
        raise ValueError("Version mismatch")
    if r.get("status")!="verified" or r.get("verified") is not True or r.get("error") or r.get("safety_errors"):
        raise ValueError("Receipt not safely verified")
    if within(r["run_dir"],Path(root)/"runs")!=run:raise ValueError("Wrong run binding")
    if sha(run/"request.json")!=r["request_sha256"] or sha(run/"review.json")!=r["review_sha256"]:
        raise ValueError("Request/review changed")
    req=read(run/"request.json");rev=read(run/"review.json")
    if rev!=r["review"]:raise ValueError("Review content mismatch")
    for k in ("game_day","phase","region","unit","cycle","scope","instance","policy_sha256"):
        if r.get(k)!=req.get(k):raise ValueError("Plan/receipt mismatch: "+k)
    for k in ("game_day","phase","region","unit","cycle"):
        if r.get(k)!=rev.get(k):raise ValueError("Review identity mismatch: "+k)
    expected="endfield-extras-"+current_day+"-"+r["scope"]+".attempt.json"
    if p.name!=expected or p.parent!=Path(root).resolve()/"state":raise ValueError("Wrong attempt key")
    if rev.get("supervised") is not True:raise ValueError("No supervisor review")
    if type(r.get("reserved_cost")) is not int or r["reserved_cost"]<0:raise ValueError("Invalid budget")
    png(rev["evidence"],root);png(r["verification_evidence"],root)
    if r.get("observation_only"):
        permitted={"sold_out","no_exact_discount","not_discounted","not_on_shelf","already_transferred","cooldown","pending_acceptance",
          "pending_delivery","nothing_claimable","nothing_collectible","daily_limit_used_up","insufficient_stock",*CREDIT_LIMITED}
        if r.get("submission_attempted") or r["outcome"] not in permitted or r["reserved_cost"]!=0:
            raise ValueError("Observation cannot assert resource use")
    else:
        png(r["before"],root);png(r["after"],root)
        state=r["state"];tasks=req["tasks"];ids=r["response"].get("taskIds",[]);t=state.get("task_run_state",{})
        selected=[v["selected_task_id"] for v in tasks]
        if not ids or any(type(i) is not int or i<=0 for i in ids) or len(ids)!=len(selected) or len(set(ids))!=len(ids) or state.get("is_running") or t.get("overall_status")!="Succeeded":
            raise ValueError("Task did not safely complete")
        if t.get("pending_task_ids")!=ids or set(t.get("mappings",{}))!=set(map(str,ids)):
            raise ValueError("Task IDs mismatch")
        if [t["mappings"].get(str(i)) for i in ids]!=selected or any(t.get("statuses",{}).get(x)!="succeeded" for x in selected):
            raise ValueError("Task mapping mismatch")
        if r.get("submission_attempted") is not True or r.get("automation_succeeded") is not True:
            raise ValueError("Missing execution proof")
    if version[0] == "endfield-extras-mxu-v1" and r["phase"] == "recycle":
        from endfield_extras import verify_recycle_review, verify_mxu_effect
        observed = r.get("observation_only") is True
        verify_recycle_review(r["region"], rev, empty=observed)
        if observed:
            if r["outcome"] != "nothing_collectible" or rev.get("outcome") != r["outcome"]:
                raise ValueError("Invalid empty-region observation")
        else:
            verify_mxu_effect(r, r["outcome"], r.get("result_review"), r["verification_evidence"])
    if r["phase"]=="delivery" and r.get("tail_payment_received") is True:
        raise ValueError("Transfer is not tail-payment receipt")
    return r

def legacy_receipts(root,current_day):
    """Metadata beats filename calendar date around the Beijing 04:00 boundary."""
    found=[]
    for p in (Path(root)/"runs").glob("endfield-extra-*"):
        summary=p/"summary.json" if p.is_dir() else p
        candidate=current_day.replace("-","") in p.name
        try:
            r=read(summary);record_day=r.get("game_day")
            if not record_day and r.get("at"):
                stamp=dt.datetime.fromisoformat(r["at"])
                if stamp.tzinfo is not None:
                    record_day=(stamp.astimezone(dt.timezone(dt.timedelta(hours=8)))-dt.timedelta(hours=4)).date().isoformat()
            candidate=candidate or record_day==current_day
        except (OSError,ValueError,TypeError):pass
        if candidate:found.append(str(p))
    return found

def audit(root,current_day):
    root=Path(root).resolve();dt.date.fromisoformat(current_day)
    policy=read(Path(__file__).with_name("endfield-extra-policy.json"))
    keys=[]
    for g in policy["gifts"]:keys.append(("gifts.valleyiv."+g+".0","gifts"))
    for reg,depots in policy["depots"].items():
        keys.extend(("delivery."+reg+"."+d+".0","delivery") for d in depots)
        keys.extend((x+"."+reg+".all.0",x) for x in ("tail","recycle"))
    keys.extend((x+".global.all.0","credit") for x in ("credit-claim","credit-review"))
    # Include intermediate purchases/refreshes; an unverified step blocks completion.
    for p in (root/"state").glob("endfield-extras-"+current_day+"-*.attempt.json"):
        key=p.name[len("endfield-extras-"+current_day+"-"):-len(".attempt.json")]
        if key not in {k for k,_ in keys}:keys.append((key,"credit" if key.startswith("credit-") else "extra"))
    rows=[]
    for key,group in keys:
        row={"stage":"endfield.extra."+key,"game":"endfield","group":group,"status":"review_required","no_replay":True}
        p=root/"state"/("endfield-extras-"+current_day+"-"+key+".attempt.json")
        try:
            r=validate_record(p,root,current_day)
            row.update(status="recorded_verified",outcome=r["outcome"],receipt=r.get("receipt_path",str(Path(r["run_dir"])/"summary.json")))
            if r["phase"] == "gifts" and r["outcome"] == "no_exact_discount":
                row.update(status="review_required",reason="Only the historical exact discount was checked")
            partial_gift = (r["phase"] == "gifts" and (r["outcome"] == "unaffordable" or
                r["outcome"] == "purchased" and r["review"].get("stock",0) > r["review"]["quantity"]))
            if partial_gift or r["outcome"] in ("budget_limit","insufficient_stock") or (group == "credit" and r["outcome"] in CREDIT_LIMITED):
                row["status"]="recorded_limited"
                row["reason"]="Known resource or reviewed stop limit; do not claim full daily completion"
            if r["phase"]=="delivery":row["tail_payment"]="pending is not paid"
            if r["phase"]=="tail":
                row["tail_payment"]="Daily check/claim only; not all orders settled"
                row["orders_before"]=r["review"].get("orders",[])
        except (OSError,ValueError,KeyError,TypeError) as e:
            row["reason"]=str(e)
            try:
                ledger=read(p);run=within(ledger["run_dir"],root/"runs");summary=run/"summary.json";r=read(summary)
                if sha(summary)==ledger.get("summary_sha256") and r.get("game_day")==current_day and r.get("scope")==key:
                    row["receipt"]=str(summary)
                    if r.get("warehouse"):row["warehouse"]=r["warehouse"]
            except (OSError,ValueError,KeyError,TypeError):pass
        rows.append(row)
    legacy=legacy_receipts(root,current_day)
    return {"mode":"read_only","game_day":current_day,"stages":rows,
        "all_required_stages_recorded_verified":all(r["status"]=="recorded_verified" for r in rows),
        "legacy_receipts_present":bool(legacy),
        "legacy_note":"Existing ad-hoc receipts block new execution today; inspect them, do not invent migrated success" if legacy else None}
