import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from azur_flight_benchmark import matches, score_window
from azur_flight_height import LandingSites
from azur_flight_routes import FlightRegion, choose_job, productivity
from azur_flight_trial import pause_identity, read_hp_text, trial_pause, trial_start


def region():
    r = FlightRegion("100000", {"Teleports":[]}, [])
    r.catalog_nodes = {"west":(0,100), "north":(225,240)}
    r.confirmed_nodes = r.catalog_nodes.copy()
    return r


def stopped(r, name, job, failure=(65,100), reason="forward_input_without_map_displacement"):
    return {"map":r.key, "job_id":job, "verified_transfer":{"node":name,"position":r.pixels(r.catalog_nodes[name])},
            "failure_events":[{"t":3, "reason":reason,"at_px":r.pixels(failure)}]}


class RouteTests(unittest.TestCase):
    def test_each_lane_is_in_its_physical_habitat_sector(self):
        r = region()
        columns = []
        for _, (sector_x, sector_y), lines in r.sectors({}):
            if sector_y == 0:
                columns.extend(lines)
                self.assertTrue(all(sector_x == int(r.columns[i] // 150) for i in lines))
        self.assertEqual(columns, list(range(len(r.columns))))

    def test_same_named_node_on_other_map_does_not_replace_this_landing(self):
        r=region()
        r.learn({"map":"101000","verified_transfer":{"node":"west","position":r.pixels((42,80))}})
        self.assertEqual(r.confirmed_nodes["west"],(0,100))

    def test_two_jobs_attribute_the_direction_not_the_entire_node(self):
        r = region()
        r.catalog_nodes.pop("north");r.confirmed_nodes.pop("north")
        col = 5
        for job in ("one","two","two"):
            r.learn(stopped(r,"west",job),0)
        self.assertEqual(len(r.failed_approaches["west"]),2)
        # A bad east entrance defaults to the clear opposite end when available.
        alternate = r.entry(col, [(100,300)], None, True)
        self.assertEqual(alternate.point,(r.columns[col],300))
        self.assertFalse(alternate.failed_jobs)
        east = r.entry(col,[(100,100)],None,True)
        self.assertEqual(east.failed_jobs,("one","two"))
        self.assertTrue(east.risk[0])
        close = r.entry(0,[(100,100)],None,True)
        self.assertFalse(close.failed_jobs)

    def test_same_map_can_use_a_different_node_on_the_same_lane(self):
        r = region()
        for job in ("one","two"):
            r.learn(stopped(r,"west",job),0)
        candidate = r.entry(5,[(100,100)],None,True)
        self.assertEqual(candidate.node,"north")
        self.assertFalse(candidate.failed_jobs)

    def test_no_zero_gain_inference_for_unknown_or_productive_or_unrelated_failure(self):
        r=region()
        r.learn(stopped(r,"west","unknown"),None)
        r.learn(stopped(r,"west","productive"),8)
        r.learn(stopped(r,"west","switch",reason="switch_after_escape_rejected"),0)
        self.assertFalse(r.failed_approaches["west"])
        unrelated=stopped(r,"west","new");unrelated["failure_events"]=[]
        unrelated["skip_after_five"]={"events":[{"reason":"forward_input_without_map_displacement",
                                                "position":r.pixels((65,100))}]}
        r.learn(unrelated,0)
        self.assertFalse(r.failed_approaches["west"])
        self.assertTrue(any(abs(x-65)<.001 and abs(y-100)<.001 for x,y in r.blocked))

    def test_forced_handoff_keeps_the_lane_and_demands_a_teleport(self):
        r=region()
        state={"current":r.key,"position":r.pixels((5,5)),"next_lane":{"map":r.key,"lane":6,"row":0,"transfer":True}}
        j=choose_job({r.key:r},state)
        self.assertTrue(j["transfer"])
        self.assertEqual(j["entry_lane"],6)
        self.assertTrue(all(abs(p[0]/r.scale-r.columns[5])<.001 for p in j["targets"]))
        self.assertIn("next_lane",state)

    def test_only_actual_habitat_marks_prioritize_fresh_sectors_and_gaps_remain(self):
        r=region()
        markers=[{"t":5,"sub":1,"x":10,"y":10},
                 {"t":5,"sub":3,"x":r.pixels((451,151))[0],"y":r.pixels((451,151))[1]}]
        r=FlightRegion(r.key,{"Teleports":[]},markers)
        state={"current":r.key,"position":[10,10]}
        job=choose_job({r.key:r},state)
        self.assertTrue(job["habitat"])
        self.assertEqual(job["sector"],"100000-3-1")
        self.assertTrue(any(block==(0,0) for _,block,_ in r.sectors({})))
        self.assertEqual(len(r.seen),0)

    def test_height_change_and_landing_transit_cannot_generate_coverage(self):
        r=region();x=r.columns[0]
        poses=[[t,*r.pixels((x,y)),12] for t,y in [(1,2.5),(1.5,7.5),(2,12.5)]]
        receipt={"map":r.key,"positions":poses,"height_resets":[{"at_s":0,"mode_after":"flying","still_pairs":3}],
                 "switches":[{"t":.9,"confirmed_s":1.1}]}
        self.assertGreater(r.audit(receipt),0)
        self.assertEqual(r.audit(receipt),0)
        r.seen.clear()
        receipt["uncredited_intervals"]=[{"start_s":1.1,"end_s":1.9}]
        self.assertEqual(r.audit(receipt),0)
        receipt["uncredited_intervals"]=[]
        receipt["height_resets"].append({"at_s":1.25,"mode_after":"flying","landing_basis":"timed_on_foot_unverified"})
        self.assertEqual(r.audit(receipt),0)

    def test_metrics_count_wall_time_between_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries=[]
            for i,(start,end,gain) in enumerate(((0,100,8),(300,600,4))):
                p=Path(tmp)/f"{i}.json"
                p.write_text(json.dumps({"started_at":start,"finished_at":end}),encoding="utf8")
                entries.append({"receipt":str(p),"gain":gain})
            self.assertEqual(productivity(entries)["new_samples_per_10min"],12)
            self.assertIsNone(productivity([])["new_samples_per_10min"])


class LandingAndTrialTests(unittest.TestCase):
    def test_open_reference_and_already_flown_alternative_have_distinct_evidence(self):
        sites=LandingSites();sites.remember((10,10),False)
        candidate=sites.alternative((10,12),(35,10),[(0,0),(200,100)])
        self.assertEqual(candidate["basis"],"recent_flight_fix")
        sites.remember((25,10),True)
        self.assertEqual(sites.alternative((10,12),(35,10),[(0,0)])["point_m"],(25,10))
        self.assertIsNone(sites.alternative((200,100),(35,10),[]))
        sites.remember((10,10),True)
        self.assertIsNone(sites.alternative((10,12),(35,10),[]))

    def test_time_gate_is_absolute_and_strictly_after_the_requested_time(self):
        spec={"not_before":"2026-12-03T03:00:00+08:00","duration_seconds":600}
        from datetime import datetime
        epoch=datetime.fromisoformat(spec["not_before"]).timestamp()
        for t in (epoch-1,epoch):
            with self.assertRaises(ValueError):trial_start(spec,t)
        self.assertEqual(trial_start(spec,epoch+2),(epoch+2,epoch+602))
        with self.assertRaises(ValueError):trial_start(dict(spec,not_before="2026-12-03T03:00:00"),epoch+2)

    def test_pause_preserves_original_or_honours_new_operator_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"STOP";p.write_text("original",encoding="utf8");identity=pause_identity(p)
            with self.assertRaisesRegex(RuntimeError,"test error"):
                with trial_pause(p,identity):
                    self.assertFalse(p.exists())
                    raise RuntimeError("test error")
            self.assertEqual(pause_identity(p),identity)
            with trial_pause(p,identity):p.write_text("new stop",encoding="utf8")
            self.assertEqual(p.read_text(),"new stop")
            with self.assertRaises(RuntimeError):
                with trial_pause(p,identity):pass
            self.assertEqual(len(list(Path(tmp).glob("pause-before-test-*"))),1)

    def test_hp_reader_only_accepts_a_plausible_known_health_limit(self):
        self.assertEqual(read_hp_text("304515452",5452),3045)
        self.assertEqual(read_hp_text("1200/1424",1424),1200)
        self.assertIsNone(read_hp_text("1382M424",1424))
        self.assertIsNone(read_hp_text("8513/5452",5452))


class DetectorBenchmarkTests(unittest.TestCase):
    def test_event_delay_and_false_alarm_episode_count(self):
        positive=score_window({"label":"present","start":.3,"end":.7},[(.3,False),(.4,True),(.5,True)],10,False)
        self.assertEqual(positive["delay_ms"],100)
        neg=score_window({"label":"absent","start":0,"end":1.0},[(0,True),(.1,True),(.7,True),(.8,False)],10,False)
        self.assertEqual(neg["false_alerts"],2)
        self.assertAlmostEqual(neg["observed_s"],.4)
        self.assertFalse(matches({"bbox":[40,40,50,50]},[0,0,.2,.2],(100,100)))


if __name__=="__main__":
    unittest.main()
