"""
Credits: Manvidu.io

gesture_nav.py - control your computer with hand gestures from a webcam.

Pipeline:  camera -> MediaPipe hand landmarks -> gesture logic -> OS actions -> overlay

Gestures (either hand):
  Index finger up ........ move the mouse cursor
  Thumb + index pinch .... click (hold or move while pinched = drag)
  Two fingers up (peace) . scroll: move hand up / down
  Open palm swipe ........ left = back, right = forward, up = app overview, down = Esc
  Three fingers swipe .... left/right = switch virtual desktop, up = switch to last app
  Fist (hold ~1 s) ....... pause / resume the whole system

Keys in the preview window:  q or Esc = quit,  p = pause / resume
"""

import argparse
import math
import os
import platform
import sys
import time
import urllib.request
from collections import deque
from dataclasses import dataclass


@dataclass
class Config:
    margin: float = 0.18
    stable_frames: int = 3
    pinch_on: float = 0.25
    pinch_off: float = 0.38
    pinch_reach: float = 1.25
    drag_hold: float = 0.35
    drag_move_px: float = 35.0
    fist_hold: float = 0.9
    swipe_window: float = 0.5
    swipe_dist: float = 0.22
    swipe_cooldown: float = 0.9
    scroll_speed: float = 1.0
    min_cutoff: float = 1.2
    beta: float = 0.01


class OneEuro:
    def __init__(self, min_cutoff=1.2, beta=0.01, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.reset()

    def reset(self):
        self.t_prev = None
        self.x_prev = 0.0
        self.dx_prev = 0.0

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x, t):
        if self.t_prev is None:
            self.t_prev, self.x_prev, self.dx_prev = t, x, 0.0
            return x
        dt = max(t - self.t_prev, 1e-3)
        dx = (x - self.x_prev) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        dx_hat = a_d * dx + (1 - a_d) * self.dx_prev
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        a = self._alpha(cutoff, dt)
        x_hat = a * x + (1 - a) * self.x_prev
        self.t_prev, self.x_prev, self.dx_prev = t, x_hat, dx_hat
        return x_hat


WRIST, THUMB_IP, THUMB_TIP = 0, 3, 4
INDEX_PIP, INDEX_TIP = 6, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP = 9, 10, 12
RING_PIP, RING_TIP = 14, 16
PINKY_MCP, PINKY_PIP, PINKY_TIP = 17, 18, 20

NONE, POINT, PINCH, PEACE, THREE, PALM, FIST, PAUSED = (
    "NONE", "POINT", "PINCH", "PEACE", "THREE", "PALM", "FIST", "PAUSED")

FRIENDLY = {
    NONE: "-", POINT: "MOVE", PINCH: "PINCH / CLICK", PEACE: "SCROLL",
    THREE: "THREE-FINGER SWIPE", PALM: "PALM SWIPE", FIST: "FIST", PAUSED: "PAUSED",
}


def dist(a, b):
    return math.hypot(a.x - b.x, a.y - b.y)


def hand_size(lm):
    return max(dist(lm[WRIST], lm[MIDDLE_MCP]), 1e-6)


def _finger_up(lm, tip, pip):
    return dist(lm[tip], lm[WRIST]) > dist(lm[pip], lm[WRIST]) * 1.08


def pinch_ratio(lm):
    return dist(lm[THUMB_TIP], lm[INDEX_TIP]) / hand_size(lm)


def index_reach(lm):
    return dist(lm[INDEX_TIP], lm[WRIST]) / hand_size(lm)


def classify_pose(lm):
    """Return one of POINT, PEACE, THREE, PALM, FIST, NONE from finger extension."""
    idx = _finger_up(lm, INDEX_TIP, INDEX_PIP)
    mid = _finger_up(lm, MIDDLE_TIP, MIDDLE_PIP)
    rng = _finger_up(lm, RING_TIP, RING_PIP)
    pnk = _finger_up(lm, PINKY_TIP, PINKY_PIP)
    if idx and mid and rng and pnk:
        return PALM
    if idx and mid and rng and not pnk:
        return THREE
    if idx and mid and not rng and not pnk:
        return PEACE
    if idx and not mid and not rng and not pnk:
        return POINT
    if not (idx or mid or rng or pnk):
        return FIST
    return NONE


def build_hotkeys(osname):
    if osname == "Darwin":
        back, fwd = ("command", "["), ("command", "]")
        overview, last_app = ("ctrl", "up"), ("command", "tab")
        desk_l, desk_r = ("ctrl", "left"), ("ctrl", "right")
    elif osname == "Windows":
        back, fwd = ("alt", "left"), ("alt", "right")
        overview, last_app = ("win", "tab"), ("alt", "tab")
        desk_l, desk_r = ("ctrl", "win", "left"), ("ctrl", "win", "right")
    else:
        back, fwd = ("alt", "left"), ("alt", "right")
        overview, last_app = ("winleft",), ("alt", "tab")
        desk_l, desk_r = ("ctrl", "alt", "left"), ("ctrl", "alt", "right")
    return {
        (PALM, "left"): back, (PALM, "right"): fwd,
        (PALM, "up"): overview, (PALM, "down"): ("esc",),
        (THREE, "left"): desk_l, (THREE, "right"): desk_r,
        (THREE, "up"): last_app,
    }


class Actions:
    """Real mouse/keyboard control through pyautogui (or just print in dry-run mode)."""

    def __init__(self, dry_run=False):
        self.dry = dry_run
        self.osname = platform.system()
        self.hotkeys = build_hotkeys(self.osname)
        self.scroll_gain = {"Windows": 3000, "Darwin": 80}.get(self.osname, 40)
        self.pg = None
        if not dry_run:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0
            self.pg = pyautogui

    def screen_size(self):
        if self.pg:
            return tuple(self.pg.size())
        return (1920, 1080)

    def _log(self, msg):
        if self.dry:
            print("[dry-run]", msg)

    def move(self, x, y):
        if self.pg:
            self.pg.moveTo(x, y, _pause=False)

    def click(self):
        self._log("click")
        if self.pg:
            self.pg.click()

    def mouse_down(self):
        self._log("mouse down (drag start)")
        if self.pg:
            self.pg.mouseDown()

    def mouse_up(self):
        self._log("mouse up (drag end)")
        if self.pg:
            self.pg.mouseUp()

    def scroll(self, n):
        self._log(f"scroll {n}")
        if self.pg:
            self.pg.scroll(n)

    def swipe(self, kind, direction):
        keys = self.hotkeys.get((kind, direction))
        if not keys:
            return None
        self._log(f"{kind} swipe {direction} -> {'+'.join(keys)}")
        if self.pg:
            self.pg.hotkey(*keys)
        return f"{kind} swipe {direction}"


class Controller:
    def __init__(self, actions, screen, cfg=None):
        self.a = actions
        self.sw, self.sh = screen
        self.cfg = cfg or Config()
        self.fx = OneEuro(self.cfg.min_cutoff, self.cfg.beta)
        self.fy = OneEuro(self.cfg.min_cutoff, self.cfg.beta)
        self.paused = False
        self.mode = NONE
        self.pose = NONE
        self.pose_hist = deque(maxlen=self.cfg.stable_frames)
        self.pinching = False
        self.dragging = False
        self.pinch_t0 = 0.0
        self.pinch_target0 = (0.0, 0.0)
        self.fist_t0 = None
        self.fist_fired = False
        self.fist_progress = 0.0
        self.trail = deque()
        self.last_swipe = -1e9
        self.scroll_prev = None
        self.scroll_acc = 0.0
        self.event = ("", -1e9)
        self.label = "NO HAND"

    def _map(self, x, y):
        m = self.cfg.margin
        nx = min(max((x - m) / (1 - 2 * m), 0.0), 1.0)
        ny = min(max((y - m) / (1 - 2 * m), 0.0), 1.0)
        return nx * (self.sw - 1), ny * (self.sh - 1)

    def _flash(self, text, t):
        self.event = (text, t)

    def _release(self):
        if self.pinching and self.dragging:
            self.a.mouse_up()
        self.pinching = False
        self.dragging = False

    def toggle_pause(self):
        self.paused = not self.paused
        self._release()
        self.mode = NONE
        self.pose_hist.clear()

    def shutdown(self):
        self._release()

    def update(self, lm, t):
        c = self.cfg
        if lm is None:
            self._release()
            self.pose_hist.clear()
            self.pose = self.mode = NONE
            self.fist_t0, self.fist_fired, self.fist_progress = None, False, 0.0
            self.label = "PAUSED (no hand)" if self.paused else "NO HAND"
            return

        raw = classify_pose(lm)
        ratio = pinch_ratio(lm)

        if (not self.pinching and not self.paused and ratio < c.pinch_on
                and index_reach(lm) > c.pinch_reach):
            self._pinch_start(lm, t)
        elif self.pinching and ratio > c.pinch_off:
            self._pinch_end()

        self.pose_hist.append(raw)
        if len(self.pose_hist) == c.stable_frames and len(set(self.pose_hist)) == 1:
            self.pose = raw

        if self.pose == FIST and not self.pinching:
            if self.fist_t0 is None:
                self.fist_t0 = t
            self.fist_progress = min((t - self.fist_t0) / c.fist_hold, 1.0)
            if self.fist_progress >= 1.0 and not self.fist_fired:
                self.fist_fired = True
                self.toggle_pause()
                self._flash("PAUSED" if self.paused else "RESUMED", t)
                self.fist_t0 = t
        else:
            self.fist_t0, self.fist_fired, self.fist_progress = None, False, 0.0

        if self.paused:
            self.mode = PAUSED
            self.label = FRIENDLY[PAUSED] + "  (hold a fist to resume)"
            return

        mode = PINCH if self.pinching else self.pose
        if mode != self.mode:
            self._change_mode(mode)
        self.mode = mode

        if mode == PINCH:
            self._do_pinch(lm, t)
        elif mode == POINT:
            self._do_point(lm, t)
        elif mode == PEACE:
            self._do_scroll(lm)
        elif mode in (PALM, THREE):
            self._do_swipe(lm, t, mode)
        self.label = FRIENDLY.get(mode, "-")

    def _change_mode(self, mode):
        self.scroll_prev, self.scroll_acc = None, 0.0
        self.trail.clear()
        if mode == POINT:
            self.fx.reset()
            self.fy.reset()

    def _do_point(self, lm, t):
        tx, ty = self._map(lm[INDEX_TIP].x, lm[INDEX_TIP].y)
        self.a.move(self.fx(tx, t), self.fy(ty, t))

    def _pinch_target(self, lm):
        mx = (lm[THUMB_TIP].x + lm[INDEX_TIP].x) / 2
        my = (lm[THUMB_TIP].y + lm[INDEX_TIP].y) / 2
        return self._map(mx, my)

    def _pinch_start(self, lm, t):
        self.pinching, self.dragging = True, False
        self.pinch_t0 = t
        self.pinch_target0 = self._pinch_target(lm)

    def _pinch_end(self):
        if self.dragging:
            self.a.mouse_up()
        else:
            self.a.click()
            self._flash("click", time.monotonic())
        self.pinching = False
        self.dragging = False

    def _do_pinch(self, lm, t):
        tx, ty = self._pinch_target(lm)
        fx, fy = self.fx(tx, t), self.fy(ty, t)
        if not self.dragging:
            moved = math.hypot(tx - self.pinch_target0[0], ty - self.pinch_target0[1])
            if t - self.pinch_t0 > self.cfg.drag_hold or moved > self.cfg.drag_move_px:
                self.a.mouse_down()
                self.dragging = True
        if self.dragging:
            self.a.move(fx, fy)

    def _do_scroll(self, lm):
        y = (lm[INDEX_TIP].y + lm[MIDDLE_TIP].y) / 2
        if self.scroll_prev is None:
            self.scroll_prev = y
            return
        dy = self.scroll_prev - y
        self.scroll_prev = y
        if abs(dy) < 0.002:
            return
        self.scroll_acc += dy * self.a.scroll_gain * self.cfg.scroll_speed
        n = int(self.scroll_acc)
        if n:
            self.a.scroll(n)
            self.scroll_acc -= n

    def _do_swipe(self, lm, t, kind):
        x, y = lm[MIDDLE_MCP].x, lm[MIDDLE_MCP].y
        self.trail.append((t, x, y))
        while self.trail and t - self.trail[0][0] > self.cfg.swipe_window:
            self.trail.popleft()
        if t - self.last_swipe < self.cfg.swipe_cooldown or len(self.trail) < 4:
            return
        _, x0, y0 = self.trail[0]
        dx, dy = x - x0, y - y0
        d = self.cfg.swipe_dist
        direction = None
        if abs(dx) >= d and abs(dx) > abs(dy) * 1.5:
            direction = "right" if dx > 0 else "left"
        elif abs(dy) >= d and abs(dy) > abs(dx) * 1.5:
            direction = "down" if dy > 0 else "up"
        if direction:
            text = self.a.swipe(kind, direction)
            if text:
                self._flash(text, time.monotonic())
            self.last_swipe = t
            self.trail.clear()


HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/1/hand_landmarker.task")
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hand_landmarker.task")


def ensure_model(path=MODEL_PATH):
    """Download MediaPipe's hand model once (about 7 MB) if it isn't next to the script."""
    if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
        return path
    print("Downloading hand model (one time, ~7 MB)...")
    tmp = path + ".part"
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
        os.replace(tmp, path)
    except Exception as e:
        sys.exit(f"Could not download the hand model: {e}\n"
                 f"Download it manually from:\n  {MODEL_URL}\n"
                 f"and save it as:\n  {path}")
    return path


def draw_hand(cv2, frame, lm):
    h, w = frame.shape[:2]
    pts = [(int(p.x * w), int(p.y * h)) for p in lm]
    for a, b in HAND_CONNECTIONS:
        cv2.line(frame, pts[a], pts[b], (255, 255, 255), 2)
    for p in pts:
        cv2.circle(frame, p, 3, (0, 120, 255), -1)


def draw_overlay(cv2, frame, lm, ctrl, fps):
    h, w = frame.shape[:2]
    m = ctrl.cfg.margin
    cv2.rectangle(frame, (int(m * w), int(m * h)), (int((1 - m) * w), int((1 - m) * h)),
                  (90, 200, 120), 1)
    if lm is not None:
        draw_hand(cv2, frame, lm)
    color = (0, 0, 255) if ctrl.paused else (0, 200, 0)
    cv2.rectangle(frame, (0, 0), (w, 34), (30, 30, 30), -1)
    cv2.putText(frame, f"{ctrl.label}", (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
    cv2.putText(frame, f"{fps:.0f} fps", (w - 90, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                (200, 200, 200), 1)
    if ctrl.fist_progress > 0:
        cv2.rectangle(frame, (10, 40), (10 + int(150 * ctrl.fist_progress), 52), (0, 165, 255), -1)
        cv2.rectangle(frame, (10, 40), (160, 52), (200, 200, 200), 1)
    text, et = ctrl.event
    if time.monotonic() - et < 1.2:
        cv2.putText(frame, text, (10, h - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Hand-gesture navigation using your webcam.")
    p.add_argument("--camera", type=int, default=0, help="camera index (default 0)")
    p.add_argument("--width", type=int, default=640)
    p.add_argument("--height", type=int, default=480)
    p.add_argument("--dry-run", action="store_true",
                   help="detect gestures and print actions, but do not touch the mouse/keyboard")
    p.add_argument("--no-preview", action="store_true", help="do not show the camera window")
    p.add_argument("--margin", type=float, default=0.18, help="unused frame border, 0-0.4")
    p.add_argument("--scroll-speed", type=float, default=1.0)
    p.add_argument("--min-cutoff", type=float, default=1.2,
                   help="cursor smoothing: lower = smoother but laggier")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    import cv2
    import mediapipe as mp

    actions = Actions(dry_run=args.dry_run)
    cfg = Config(margin=args.margin, scroll_speed=args.scroll_speed, min_cutoff=args.min_cutoff)
    ctrl = Controller(actions, actions.screen_size(), cfg)

    cap = cv2.VideoCapture(args.camera)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    if not cap.isOpened():
        sys.exit(f"Could not open camera {args.camera}. Try --camera 1, and check camera permissions.")

    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision
    options = vision.HandLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=ensure_model()),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.7,
        min_hand_presence_confidence=0.6,
        min_tracking_confidence=0.6)
    hands = vision.HandLandmarker.create_from_options(options)
    start = time.monotonic()
    last_ts = -1

    print("Running. Fist (hold) = pause/resume. Press q or Esc in the window to quit."
          + ("  [DRY RUN: no real input]" if args.dry_run else ""))
    last, fps = time.monotonic(), 0.0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("Camera read failed.")
                break
            frame = cv2.flip(frame, 1)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            t = time.monotonic()
            ts = max(int((t - start) * 1000), last_ts + 1)
            last_ts = ts
            res = hands.detect_for_video(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)

            fps = 0.9 * fps + 0.1 / max(t - last, 1e-6)
            last = t
            lm = res.hand_landmarks[0] if res.hand_landmarks else None
            ctrl.update(lm, t)

            if args.no_preview:
                time.sleep(0.001)
                continue
            draw_overlay(cv2, frame, lm, ctrl, fps)
            cv2.imshow("gesture navigation", frame)
            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q")):
                break
            if key == ord("p"):
                ctrl.toggle_pause()
    except KeyboardInterrupt:
        pass
    finally:
        ctrl.shutdown()
        hands.close()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
