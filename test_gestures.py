"""
Credits: Manvidu.io
Unit tests for the gesture logic using synthetic hand landmarks (no camera needed).

Run:  python test_gestures.py
"""
import unittest
from collections import namedtuple

import gesture_nav as g

P = namedtuple("P", "x y")
DT = 1 / 30


def make_hand(up=(), shift=(0.0, 0.0), pinch=False):
    """Build 21 landmarks. `up` = names of extended fingers among index/middle/ring/pinky."""
    pts = [None] * 21
    pts[0] = (0.5, 0.8)
    pts[1], pts[2], pts[3] = (0.46, 0.78), (0.42, 0.72), (0.38, 0.66)
    pts[4] = (0.33, 0.60)
    mcps = {"index": (0.45, 0.62), "middle": (0.5, 0.6), "ring": (0.55, 0.62), "pinky": (0.6, 0.65)}
    base = {"index": 5, "middle": 9, "ring": 13, "pinky": 17}
    for name, (mx, my) in mcps.items():
        b = base[name]
        pts[b] = (mx, my)
        if name in up:
            pts[b + 1], pts[b + 2], pts[b + 3] = (mx, my - 0.08), (mx, my - 0.15), (mx, my - 0.2)
        else:
            pts[b + 1], pts[b + 2], pts[b + 3] = (mx, my - 0.06), (mx, my - 0.02), (mx, my + 0.05)
    if pinch:
        pts[4] = (pts[8][0], pts[8][1] + 0.01)
    return [P(x + shift[0], y + shift[1]) for x, y in pts]


class FakeActions:
    scroll_gain = 40

    def __init__(self):
        self.events = []

    def move(self, x, y): self.events.append(("move", x, y))
    def click(self): self.events.append(("click",))
    def mouse_down(self): self.events.append(("down",))
    def mouse_up(self): self.events.append(("up",))
    def scroll(self, n): self.events.append(("scroll", n))

    def swipe(self, kind, direction):
        self.events.append(("swipe", kind, direction))
        return f"{kind} {direction}"

    def names(self): return [e[0] for e in self.events]


def run(ctrl, frames, t0=0.0):
    t = t0
    for f in frames:
        ctrl.update(f, t)
        t += DT
    return t


def new():
    a = FakeActions()
    return a, g.Controller(a, (1920, 1080))


class PoseTests(unittest.TestCase):
    def test_poses(self):
        cases = {
            g.POINT: ["index"],
            g.PEACE: ["index", "middle"],
            g.THREE: ["index", "middle", "ring"],
            g.PALM: ["index", "middle", "ring", "pinky"],
            g.FIST: [],
            g.NONE: ["pinky"],
        }
        for pose, up in cases.items():
            self.assertEqual(g.classify_pose(make_hand(up)), pose, pose)

    def test_pinch_ratio(self):
        self.assertLess(g.pinch_ratio(make_hand(["index"], pinch=True)), 0.25)
        self.assertGreater(g.pinch_ratio(make_hand(["index"])), 0.38)


class ActionTests(unittest.TestCase):
    def test_point_moves_cursor(self):
        a, c = new()
        run(c, [make_hand(["index"])] * 8)
        self.assertIn("move", a.names())
        self.assertNotIn("click", a.names())

    def test_quick_pinch_is_click(self):
        a, c = new()
        run(c, [make_hand(["index"])] * 6 + [make_hand(["index"], pinch=True)] * 4
            + [make_hand(["index"])] * 3)
        self.assertEqual(a.names().count("click"), 1)
        self.assertNotIn("down", a.names())

    def test_pinch_hold_is_drag(self):
        a, c = new()
        run(c, [make_hand(["index"])] * 6 + [make_hand(["index"], pinch=True)] * 25
            + [make_hand(["index"])] * 3)
        n = a.names()
        self.assertEqual(n.count("down"), 1)
        self.assertEqual(n.count("up"), 1)
        self.assertNotIn("click", n)
        self.assertLess(n.index("down"), n.index("up"))

    def test_pinch_hysteresis_no_double_click(self):
        a, c = new()
        run(c, [make_hand(["index"])] * 6 + [make_hand(["index"], pinch=True)] * 3
            + [make_hand(["index"], pinch=True)] * 3 + [make_hand(["index"])] * 3)
        self.assertEqual(a.names().count("click"), 1)

    def test_scroll_up(self):
        a, c = new()
        frames = [make_hand(["index", "middle"], shift=(0, -0.012 * i)) for i in range(15)]
        run(c, frames)
        scrolls = [e[1] for e in a.events if e[0] == "scroll"]
        self.assertTrue(scrolls and sum(scrolls) > 0)

    def test_palm_swipe_right(self):
        a, c = new()
        up = ["index", "middle", "ring", "pinky"]
        run(c, [make_hand(up, shift=(-0.2 + 0.02 * i, 0)) for i in range(20)])
        self.assertIn(("swipe", g.PALM, "right"), a.events)

    def test_three_finger_swipe_left(self):
        a, c = new()
        up = ["index", "middle", "ring"]
        run(c, [make_hand(up, shift=(0.2 - 0.02 * i, 0)) for i in range(20)])
        self.assertIn(("swipe", g.THREE, "left"), a.events)

    def test_slow_drift_is_not_a_swipe(self):
        a, c = new()
        up = ["index", "middle", "ring", "pinky"]
        run(c, [make_hand(up, shift=(0.002 * i, 0)) for i in range(40)])
        self.assertFalse([e for e in a.events if e[0] == "swipe"])

    def test_fist_pauses_and_resumes(self):
        a, c = new()
        t = run(c, [make_hand([])] * 40)
        self.assertTrue(c.paused)
        before = a.names().count("move")
        t = run(c, [make_hand(["index"])] * 10, t)
        self.assertEqual(a.names().count("move"), before)
        t = run(c, [make_hand([])] * 40, t)
        self.assertFalse(c.paused)

    def test_no_hand_releases_drag(self):
        a, c = new()
        run(c, [make_hand(["index"], pinch=True)] * 25 + [None] * 2)
        self.assertEqual(a.names().count("down"), a.names().count("up"))


class FilterTests(unittest.TestCase):
    def test_one_euro_reduces_jitter(self):
        f = g.OneEuro(1.2, 0.01)
        out = [f(100 + (3 if i % 2 else -3), i * DT) for i in range(60)]
        self.assertLess(max(out[30:]) - min(out[30:]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
