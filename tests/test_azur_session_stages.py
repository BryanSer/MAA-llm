from datetime import date, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from azur_session_stages import BEIJING, added_quest_ranges, combat_subject, hud_confirms_quest, journal_entries, match_quest_step, next_stage, quest_interaction, quest_waypoint, record_blocker, side_quest_total, tracked_distance, track_change, world_ranges


class SessionStages(unittest.TestCase):
    def test_journal_goal_uses_the_selected_title_and_retains_native_hours(self):
        from azur_session_stages import journal_instruction
        rows=[("慌慌张张的送货之旅&夏露露村",(630,117)),("与缇缇交谈（在13点到14点继续）",(622,210))]
        self.assertEqual(journal_instruction(rows,"慌慌张张的送货之旅")["hours"],[13,14])
        self.assertEqual(journal_instruction(rows,"慌慌张张的送货之旅")["goal"],"与缇缇交谈")
        self.assertIsNone(journal_instruction(rows,"火与浪的协奏曲"))
    def test_submit_only_when_named_task_material_quantity_is_met(self):
        from azur_session_stages import quest_handover
        rows=[("指鹿为友",(1066,130)),("将喵须草交给游客。",(1063,193)),
              ("3/3",(1064,541)),("提交",(1065,608))]
        self.assertEqual(quest_handover(rows,{"指鹿为友"}),(1065,608))
        self.assertIsNone(quest_handover(rows,{"森林奇缘"}))
        self.assertIsNone(quest_handover([*rows[:2],("2/3",(1064,541)),rows[-1]],{"指鹿为友"}))
    def test_cloudshell_background_omits_optional_legacy_incompatible_flag(self):
        from dataclasses import dataclass
        from azur_cloud import background_config

        @dataclass
        class Config:
            hide_floating_ball: bool = True
            auto_launch: bool = False
        default = Config()
        self.assertFalse(background_config(default, {}).hide_floating_ball)
        self.assertFalse(background_config(default, {}).auto_launch)
        self.assertTrue(default.hide_floating_ball)
        self.assertIs(background_config(default, {"AZP_CLOUD_HIDE_FLOATING_BALL": "1"}), default)

    def setUp(self):
        self.day = date(2026,12,3)

    def at(self, hour, minute=0, second=0):
        return datetime(2026,12,3,hour,minute,second,tzinfo=BEIJING)

    def test_daily_order_and_strict_time_gates(self):
        state = {}
        self.assertEqual(next_stage(self.day,self.at(3),state),("wait",self.at(3,0,1)))
        self.assertEqual(next_stage(self.day,self.at(3,0,1),state)[0],"navigation_test")
        state["pilot_started_at"] = self.at(3,1).isoformat()
        self.assertEqual(next_stage(self.day,self.at(3,52),state),("wait",self.at(4,0,1)))
        self.assertEqual(next_stage(self.day,self.at(4,1),state)[0],"relogin")
        state["world_after_relogin"] = True
        self.assertEqual(next_stage(self.day,self.at(11),state)[0],"side_quests")
        state["side_quests_verified"] = True
        self.assertEqual(next_stage(self.day,self.at(11),state)[0],"map_puzzles")
        state["map_puzzles_verified"] = True
        self.assertEqual(next_stage(self.day,self.at(9),state),("wait",self.at(9,0,1)))
        self.assertEqual(next_stage(self.day,self.at(9,0,1),state)[0],"special_search")

    def test_blocker_does_not_delay_an_eligible_stage(self):
        s = {"pilot_started_at":"observed","retry_after":self.at(8).isoformat()}
        self.assertEqual(next_stage(self.day,self.at(4,1),s),("relogin",None))
        record_blocker(s,"relogin","client error",self.at(4,1))
        self.assertNotIn("retry_after",s)
        self.assertEqual(s["blocker"],"client error")
        self.assertEqual(next_stage(self.day,self.at(4,1),s),("relogin",None))

    def test_quest_completion_needs_an_unambiguous_category_counter(self):
        self.assertEqual(side_quest_total(["长路余音（12/12）","采集2/3"]),(12,12))
        self.assertIsNone(side_quest_total(["长路余音","采集2/2","暂无进行中的任务"]))
        self.assertIsNone(side_quest_total(["长路余音 12/12","长路余音 3/8"]))

    def test_tracked_marker_must_match_one_world_range(self):
        rows=[("找到村长 58m",(157,185)),("57m",(650,300)),("24米",(900,280))]
        self.assertEqual(tracked_distance(rows),(57,650))
        self.assertIsNone(tracked_distance(rows+[("58米",(530,380))]))
        self.assertIsNone(tracked_distance(rows[1:]))

    def test_sighting_remains_held_on_hourly_recheck(self):
        self.assertEqual(next_stage(self.day,self.at(12),{"sighting_for_review":"receipt.json"}),
                         ("sighting_review",None))

    def test_quest_transfer_uses_the_named_destination_and_map(self):
        maps=[{"Id":k,"Name":n,"Teleports":[{"ArrivalMapId":k,"Name":"融冬湖·星脉节点"}]}
              for k,n in (("a","新芽山谷"),("b","弗利斯城邦"))]
        self.assertEqual(quest_waypoint("火与浪的协奏曲 ·前往融冬湖 前往弗利斯城邦",maps)[0],"b")
        self.assertIsNone(quest_waypoint("·前往融冬湖",maps))
        self.assertIsNone(quest_waypoint("在融冬湖旁采集",maps))

    def test_world_marker_below_left_tracker_is_proven_by_switching_tracking(self):
        rows=[("前往融冬湖",(93,250)),("34m",(227,388)),("85m",(800,300))]
        marks=world_ranges(rows)
        self.assertEqual(track_change(marks[1:],marks,[(35,231,385),marks[1]]), marks[0])
        self.assertIsNone(track_change(marks,marks,marks))
        self.assertIsNone(track_change([],marks,marks))
        self.assertIsNone(tracked_distance(rows))

    def test_multiple_stones_remain_individual_confirmed_markers(self):
        before=[(26,1050,412)]
        after=[(13,461,209),(9,1027,274)]
        stable=[(13,464,210),(9,1029,273)]
        self.assertEqual(added_quest_ranges(before,after,stable),after)
        self.assertIsNone(track_change(before,after,stable))

    def test_corrupted_title_needs_exact_goal_and_unambiguous_journal(self):
        rows=[("火与浪的协奏邮",(100,230)),("·调查岸上的石头",(104,250))]
        self.assertTrue(hud_confirms_quest(rows,"火与浪的协奏曲","调查岸上的石头",["火与浪的协奏曲"]))
        self.assertFalse(hud_confirms_quest(rows,"火与浪的协奏曲","前往融冬湖",["火与浪的协奏曲"]))
        self.assertFalse(hud_confirms_quest(rows,"火与浪的协奏曲","调查岸上的石头",["火与浪的协奏曲","火与浪的协奏诗"]))

    def test_journal_reads_unindexed_titles_from_region_subtitles(self):
        rows=[("火与浪的协奏曲",(251,98)),("弗利斯城邦",(232,114)),("新发现的任务",(244,147)),
              ("新芽山谷",(224,163)),("前往融冬湖",(567,209)),("取消追踪",(990,548))]
        self.assertEqual([t for t,p in journal_entries(rows)],["火与浪的协奏曲","新发现的任务"])

    def test_quest_goal_can_repeat_without_proving_a_specific_step_id(self):
        steps=[("19","和波丽交谈"),("21","和波丽交谈"),("23","观察驮驮龙(1/3)")]
        self.assertEqual(match_quest_step(steps,"·和波丽交谈"),(None,"和波丽交谈"))
        self.assertEqual(match_quest_step(steps,"·观察驮驮龙（1／3）"),steps[-1])
        self.assertIsNone(match_quest_step(steps,"已打开任务日志"))

    def test_focused_prompt_and_combat_are_scoped_to_the_current_goal(self):
        self.assertTrue(quest_interaction("调查岸上的石头","调查发光的石头"))
        self.assertTrue(quest_interaction("向红宝石提交软木","红宝石"))
        self.assertTrue(quest_interaction("帮忙上药","给尖牙虎上药"))
        self.assertFalse(quest_interaction("查看菲尔的情况","给尖牙虎上药"))
        self.assertTrue(quest_interaction("与科林交谈","与科林对话"))
        self.assertFalse(quest_interaction("调查岸上的石头","采集薄荷"))
        self.assertEqual(combat_subject("击败盗猎者"),"盗猎者")
        self.assertEqual(combat_subject("与爆爆鲨作战"),"爆爆鲨")
        self.assertIsNone(combat_subject("前往爆爆鲨出现的地方"))
