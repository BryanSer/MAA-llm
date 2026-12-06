import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from endfield_cloud_shopping import DISCOUNT, TITLES, claim_state, decide, shelf_patch
from endfield_cloud_audit import validate_currency


class CloudShopping(unittest.TestCase):
    def test_exact_titles_and_discount_bound_to_one_tile(self):
        seed = {"CreditShoppingBuyPriority1": {}, "CreditShoppingBuyConfirm": {}}
        review = {"card_roi":[82,106,149,191],"item_name_roi":[127,279,63,18],"discount_roi":[174,107,55,28]}
        for unit in ("TCreds", "Protoprism"):
            graph = shelf_patch(unit, review, seed)
            node = graph["CreditShoppingBuyPriority1"]
            self.assertEqual(node["target"], [156,169,1,1])
            self.assertEqual(node["all_of"][1]["expected"], ["^"+TITLES[unit]+"$"])
            self.assertEqual(node["all_of"][2]["expected"], [DISCOUNT])
        for badge in ("-75%","−80%","－95％","-100%"):
            self.assertIsNotNone(re.fullmatch(DISCOUNT,badge))
        for badge in ("-74%","75%","-175%","-101%","-50%","-7%"):
            self.assertIsNone(re.fullmatch(DISCOUNT,badge))
        with self.assertRaises(ValueError):
            shelf_patch("TCreds",dict(review,discount_roi=[260,107,55,28]),seed)
        with self.assertRaises(ValueError):
            shelf_patch("TCreds",dict(review,card_roi=[82,106,500,191]),seed)

    def test_exact_cn_collect_button(self):
        def word(value):
            return lambda roi, pattern: value if re.fullmatch(pattern, value) else None
        self.assertEqual(claim_state(word("收取信用")), "claimable")
        self.assertEqual(claim_state(word("无待领取信用")), "empty")
        self.assertIsNone(claim_state(word("收取信用帮助")))
        self.assertIsNone(claim_state(word("")))

    def test_exact_75_percent_prism_is_selected_before_refresh(self):
        from endfield_extras import credit_min_discount
        self.assertEqual(credit_min_discount(), 75)
        item = dict(unit="Protoprism", title="协议棱柱", price=35,
                    discount="-75%", card_roi=[82,106,149,191], sold=False)
        shelf = dict(balance=267, refresh_price=80, cards=[item])
        self.assertEqual(decide(shelf,400), {"next":"buy","offer":item})
        shelf["cards"] = [dict(item,discount="-74%")]
        self.assertEqual(decide(shelf,400), {"next":"refresh","price":80})
        shelf["cards"] = [dict(title="协议棱柱组",discount="-75%",price=35,sold=False)]
        self.assertEqual(decide(shelf,400), {"next":"refresh","price":80})

    def test_sanity_gate_never_equates_success_with_exhaustion(self):
        proof = dict(evidence_sha256="frame", tier=5, reward="T-Creds", single_reward_verified=True,
                     sanity_cost=80,sanity_remaining=79)
        validate_currency(proof,"frame")
        for override in (dict(sanity_remaining=80), dict(tier=4), dict(reward="EXP"), dict(evidence_sha256="changed")):
            with self.assertRaises(ValueError):
                validate_currency(proof|override,"frame")

    def test_decision_skips_deceptive_matches_and_prioritizes_allowed(self):
        fake = {"title":"协议棱柱组", "sold":False, "price":1,"discount":"-100%"}
        below = {"unit":"TCreds","sold":False,"price":25,"discount":"-50%","card_roi":[82]}
        sold = {"unit":"Protoprism","sold":True,"price":20,"discount":"-95%","card_roi":[243]}
        real = dict(below,discount="-80%",price=35)
        gem = {"unit":"Oroberyl","sold":False,"price":100,"discount":None,"card_roi":[404]}
        shelf = {"balance":200,"refresh_price":80,"cards":[fake,below,sold,real,gem]}
        self.assertEqual(decide(shelf,200),{"next":"buy","offer":gem})
        self.assertEqual(decide(shelf,80),{"next":"buy","offer":real})
        shelf["cards"]=[fake,below,sold]
        self.assertEqual(decide(shelf,80),{"next":"refresh","price":80})
        self.assertEqual(decide(shelf,79),{"next":"stop","reason":"refresh_budget_limit"})
        shelf["balance"]=40
        self.assertEqual(decide(shelf,200),{"next":"stop","reason":"refresh_unaffordable"})
        shelf["refresh_price"]=None
        self.assertEqual(decide(shelf,200),{"next":"stop","reason":"daily_limit_used_up"})
