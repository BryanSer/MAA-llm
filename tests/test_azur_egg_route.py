import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from azur_egg_route import plan, route


def point(i, x, y, t=5, sub=1):
    return dict(id=i, t=t, sub=sub, x=x, y=y)


class EggRouteTest(unittest.TestCase):
    def test_open_route_is_deterministic(self):
        anchor = point(90, 0, 0, 1)
        pts = [point(2, 2, 0), point(3, 1, 0), point(1, 3, 0)]
        self.assertEqual([p["id"] for p in route(anchor, pts)], [3, 2, 1])
        self.assertEqual(route(anchor, pts), route(anchor, list(reversed(pts))))

    def test_assign_once_and_exclude_unconfirmed_anchors_and_other_marker_types(self):
        a, b = point(1, 0, 0, 1), point(2, 100, 0, 1)
        near_a, near_b = point(3, 1, 0), point(4, 90, 0)
        self.assertEqual(plan([a, b, near_a, near_b, point(5, 2, 0, 5, 2)], "100", [1, 2]),
                         [(a, [near_a], 1), (b, [near_b], 1)])
        self.assertEqual(plan([a, b, near_a, near_b], "100", [1]), [(a, [near_a, near_b], 2)])
        self.assertEqual(plan([a, b, near_b, near_a], "100", [1], 1), [(a, [near_a], 2)])

    def test_reject_central_anchor_and_duplicate_nests(self):
        a = point(1010003, 0, 0, 1)
        with self.assertRaises(ValueError):
            plan([a], "101", [a["id"]])
        with self.assertRaises(ValueError):
            plan([a, point(3, 1, 0), point(3, 2, 0)], "100", [a["id"]])
