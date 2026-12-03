import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from endfield_cloud import description
from endfield_extras import cloud_sell_overrides, verify_cloud_sell
from maa_source import checkout, definition


class CloudSellTests(unittest.TestCase):
    def test_local_adapter_and_upstream_support_are_reported_separately(self):
        idx = {"tasks": {"AutoSell": {"entry": "AutoSellMain", "supported": False}}}
        row = description("elastic-sell", idx)
        self.assertFalse(row["supported"])
        self.assertTrue(row["adapter_available"])
        self.assertEqual(row["adapter"], "local_cloud_sell")
        self.assertEqual(row["verified_mode"], "supervised_single_form")

    def test_no_shortcut_to_a_sell_click_in_pinned_cloud_graph(self):
        root = checkout("endfield") / "assets"
        if not (root / "interface.json").is_file():
            self.skipTest("pinned local MaaEnd checkout required")
        nodes = {}
        for layer in ("resource", "resource_cloud", "resource_cloud_web"):
            for file in (root / layer / "pipeline").rglob("*.json"):
                for name, fields in definition(file).items():
                    nodes[name] = nodes.get(name, {}) | fields
        overrides = cloud_sell_overrides()
        added = set(overrides) - nodes.keys()
        self.assertEqual(added, {"CloudSellSingleStock", "CloudSellCapReadyValleyIV", "CloudSellCapReadyWuling"})
        graph = {key: value | overrides.get(key, {}) for key, value in nodes.items()} | {k: overrides[k] for k in added}
        for region in ("ValleyIV","Wuling"):
            prefix = "AutoSellScan" + region
            self.assertEqual(graph[prefix + "ClearCap"]["next"], [prefix + "TicketCap"])
            self.assertNotIn(prefix + "Save", graph[prefix + "TicketCap"]["next"])
            self.assertEqual(graph["CloudSellCapReady" + region]["custom_recognition_param"]["expression"],
                             "{scratch_autosell_ticket_cap}>0")
        target = "AutoSellFriendsPricesExpectedBuyClick"
        direct = {key for key, node in graph.items() if target in node.get("next", []) or target in node.get("on_error", [])}
        self.assertEqual(direct, {"AutoSellSellPageTotalFits"})
        for region in ("ValleyIV","Wuling"):
            self.assertEqual(graph["AutoSellExecute" + region + "Main"]["custom_action_param"],
                             {"region":region, "moderate_price":4600, "large_price":5000, "massive_price":5300})
        slider = graph["AutoSellSlideP100"]
        self.assertEqual(slider["attach"]["TargetQuantity"], 320)
        self.assertEqual(slider["action"]["param"]["custom_action_param"]["TargetQuantityType"], "Value")
        self.assertTrue(slider["action"]["param"]["custom_action_param"]["ClampTargetToSliderMax"])
        self.assertFalse(graph["AutoSellScanRegionNull"]["enabled"])
        count = graph["AutoSellStockRedistributionItemGreenLineRecognition"]["count"]
        self.assertLessEqual(count,274)  # smallest observed full card on the cloud stream
        self.assertGreater(count,110)    # largest clipped neighboring fragment
        marker = graph["AutoSellFriendsPriceCurrentAreaRecognition"]
        self.assertGreater(marker["roi"][0],516)  # excludes the colored friend portraits
        self.assertEqual(marker["connected"],True)


    def test_quantities_with_upstream_go_evaluator(self):
        # Game-free integration test. Uses the same integer division and grammar as the source agent.
        src = checkout("endfield")
        go = os.environ.get("MAA_GO") or shutil.which("go")
        if not go or not (src / "agent/go-service/go.mod").is_file():
            self.skipTest("set MAA_GO and fetch the pinned MaaEnd source to exercise its expression evaluator")
        rules = cloud_sell_overrides()
        cases = []
        for stock, price, balance, cap, total in [
            (1,4600,0,30000000,4600), (321,4600,0,30000000,1472000),
            (321,4600,0,30000000,1476600), (12,5000,29999000,30000000,5000),
            (320,0,0,30000000,120), (2,4600,0,30000000,0), (2,4600,0,30000000,13800),
            (2000,5300,29000000,30000000,900000), (1,5000,-1,30000000,5000),
        ]:
            inputs = {"stock":stock, "price":price, "ticket_balance":balance, "ticket_cap":cap, "total":total}
            room = cap - balance
            for name, node in rules.items():
                if name == "CloudSellSingleStock":
                    expected = stock == 1 and price > 0 and balance >= 0 and price <= room
                elif name == "AutoSellSlideP100":
                    expected = stock > 1 and price > 0 and balance >= 0 and min(stock,320)*price <= room
                elif name == "AutoSellSellPageTotalFits":
                    expected = price > 0 and balance >= 0 and 0 < total <= price*min(320,stock) and total <= room
                elif name.startswith("AutoSellSlideP"):
                    count = (stock*int(name.removeprefix("AutoSellSlideP")) + 50)//100
                    expected = stock > 1 and price > 0 and balance >= 0 and price <= room and count*price <= room and count <= 320
                else:
                    continue
                cases.append({"name": name, "expression":node["custom_recognition_param"]["expression"],
                              "values":{"scratch_autosell_"+k:v for k,v in inputs.items()}, "expected":expected})
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "main.go"
            main.write_text(GO_EVALUATOR, encoding="utf8")
            tested = subprocess.run([go, "run", "-mod=readonly", main], cwd=src / "agent/go-service",
                input=json.dumps(cases), text=True, capture_output=True, timeout=120,
                env=dict(os.environ, GOPROXY="off", GOTOOLCHAIN="local", GOSUMDB="off"))
            self.assertEqual(tested.returncode, 0, tested.stderr)
            self.assertEqual(int(tested.stdout), len(cases))

    def test_valley_recovery_cannot_replay_a_sold_or_unresolved_region(self):
        import hashlib
        from endfield_cloud import attempt_file, valley_recovery_receipt
        from maa_source import PINS
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            run=root/"runs"/"original"
            run.mkdir(parents=True)
            (root/"state").mkdir()
            day="2026-12-02"
            ledger=attempt_file(root,day,"elastic-sell")
            report={"game_day":day,"step":"elastic-sell","controller":"CloudWeb","commit":PINS["endfield"][2],
                    "run":str(run),"status":"awaiting_visual_verification"}
            for field,file in (("before","before.png"),("after","after.png"),("request","request.json")):
                (run/file).write_bytes(field.encode())
                report[field+"_sha256"]=hashlib.sha256(field.encode()).hexdigest()
            ledger.write_text(json.dumps(report))
            trace=run/"sell-nodes.jsonl"
            names=["AutoSellMain","AutoSellScanValleyIVMain","AutoSellScanValleyIVSwitchTabSuccess",
                   "AutoSellScanRegionNull","AutoSellExecuteValleyIVMain","AutoSellScanWulingMain",
                   "AutoSellTicketWulingOverflow","AutoSellFinish"]
            def write(nodes):
                trace.write_text("\n".join(json.dumps({"node":n}) for n in nodes))
            write(names)
            dest,_=valley_recovery_receipt(root,day,[ledger])
            self.assertEqual(dest.parent,run)
            write(names[:3]+["AutoSellFriendsPricesExpectedBuyClick"]+names[3:])
            with self.assertRaisesRegex(ValueError,"pre-trade"):
                valley_recovery_receipt(root,day,[ledger])
            write(names)
            dest.write_text(json.dumps({"status":"submitting"}))
            with self.assertRaisesRegex(ValueError,"pre-trade"):
                valley_recovery_receipt(root,day,[ledger])

    def test_supervised_form_uses_the_policy_quantity_and_requires_no_prior_click(self):
        from endfield_cloud import reviewed_sale, attempt_file
        day = "2026-11-24"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "runs" / "pretrade"
            run.mkdir(parents=True)
            (root / "state").mkdir()
            ledger = attempt_file(root, day, "elastic-sell")
            ledger.write_text(json.dumps({"status":"awaiting_visual_verification","run":str(run)}))
            (run/"request.json").write_text("{}")
            names = ["AutoSellFriendsPricesExpectedBuy","AutoSellSlideSkip","AutoSellFinish"]
            trace = run/"sell-nodes.jsonl"
            trace.write_text("\n".join(json.dumps({"node":n}) for n in names))
            fields = {"region":"valleyiv","item":"test item","unit_price":4700,"price_band":"moderate",
                      "quantity":120,"stock":200,"balance":400000,"cap":1000000}
            link, _, entry, overrides = reviewed_sale(root,day,[ledger],fields)
            self.assertEqual(link.parent,run)
            button = overrides[entry]["next"][0]
            self.assertEqual((overrides[button]["max_hit"],overrides[button]["next"]),(1,[]))
            with self.assertRaisesRegex(ValueError,"quantity"):
                reviewed_sale(root,day,[ledger],dict(fields,quantity=121))
            trace.write_text("\n".join(json.dumps({"node":n}) for n in names[:-1]+[button,names[-1]]))
            with self.assertRaisesRegex(ValueError,"pre-trade skip"):
                reviewed_sale(root,day,[ledger],fields)

    def test_regional_result_must_show_proceeds_and_distinct_evidence(self):
        def row(before, after, qty, outcome):
            return dict(balance_before=before, balance_after=after, quantity=qty, outcome=outcome)
        with tempfile.TemporaryDirectory() as tmp, patch("endfield_extra_audit.png"):
            run = Path(tmp)
            for name in ("before", "valleyiv", "wuling"):
                (run / (name + ".png")).touch()
            result = {"game_day":"2026-11-24","phase":"elastic-sell","controller":"CloudWeb",
                      "screens":{r:dict(path=str(run / (r+".png")),sha256=r) for r in ("valleyiv","wuling")},
                      "facts": {"valleyiv":row(100,4800,1,"traded"), "wuling":row(500,500,0,"no_eligible_goods")}}
            result["facts"]["valleyiv"]["sales"] = [{"item":"sample","quantity":1,"price_band":"moderate","unit_price":4700}]
            verify_cloud_sell(result, "2026-11-24", run, run)
            result["facts"]["valleyiv"]["balance_after"] = 4801
            with self.assertRaisesRegex(ValueError, "reconcile"):
                verify_cloud_sell(result, "2026-11-24", run, run)
            result["facts"]["valleyiv"]["balance_after"] = 100
            with self.assertRaisesRegex(ValueError, "increase"):
                verify_cloud_sell(result, "2026-11-24", run, run)
            result["screens"]["wuling"]["sha256"] = "valleyiv"
            with self.assertRaisesRegex(ValueError, "Distinct"):
                verify_cloud_sell(result, "2026-11-24", run, run)


# Small stdin driver for the exact Go library used by ItemQuantitySatisfied.
GO_EVALUATOR = """
package main
import (
    "encoding/json"
    "fmt"
    "os"
    "github.com/MaaXYZ/MaaEnd/agent/go-service/pkg/boolexpr"
)
func main() {
    var cases []struct { Name, Expression string; Values map[string]int; Expected bool }
    if err := json.NewDecoder(os.Stdin).Decode(&cases); err != nil { panic(err) }
    for _, c := range cases {
        expr, _, err := boolexpr.ResolvePlaceholders(c.Expression, func(key string) (int, error) {
            if v, ok := c.Values[key]; ok { return v, nil }
            return 0, fmt.Errorf("unknown variable %s", key)
        })
        if err != nil { panic(err) }
        value, err := boolexpr.Evaluate(expr)
        if err != nil || value != c.Expected {
            panic(fmt.Sprintf("%s: %s gave %v, expected %v (%v)", c.Name, expr, value, c.Expected, err))
        }
    }
    fmt.Println(len(cases))
}
"""
