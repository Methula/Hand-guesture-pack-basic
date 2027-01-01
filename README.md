# Hand-gesture navigation

Control your computer (cursor, clicks, scrolling, back/forward, app and desktop switching)
with your hand in front of a webcam. Works with either hand.

## Run it

Needs Python 3.9 or newer (as supported by MediaPipe) and a webcam. The first run downloads
MediaPipe's small hand model (~7 MB, once) and saves it as `hand_landmarker.task` next to the script.
If that download is blocked, open the URL printed in the error in a browser and save the file there by hand.

```bash
python -m venv venv
# macOS / Linux:   source venv/bin/activate
# Windows:         venv\Scripts\activate
pip install -r requirements.txt

python gesture_nav.py --dry-run     # 1) safe test: shows gestures, prints actions, no real input
python gesture_nav.py               # 2) the real thing
```

Quit with `q` or `Esc` in the camera window (or Ctrl+C in the terminal). `p` toggles pause.

**Check the logic without a camera:** `python test_gestures.py`

### First-run permissions
- **macOS**: allow your terminal under System Settings > Privacy & Security > **Camera** and **Accessibility** (Accessibility is needed to move the mouse / press keys). Restart the terminal afterwards.
- **Windows**: allow camera access for desktop apps (Settings > Privacy > Camera). Controlling elevated (admin) windows needs the terminal to run as admin.
- **Linux**: use an **X11** session. Wayland blocks synthetic input. You may need `sudo apt install python3-tk python3-dev scrot`.

## Gestures

| Gesture | Action |
|---|---|
| Index finger up | Move the cursor |
| Thumb + index pinch, release | Click |
| Pinch and hold (or pinch and move) | Drag; release to drop |
| Index + middle up (peace sign), move hand up/down | Scroll |
| Open palm, swipe left / right | Back / forward |
| Open palm, swipe up / down | App overview / Esc |
| Index + middle + ring up, swipe left / right | Previous / next virtual desktop |
| Index + middle + ring up, swipe up | Switch to last app (Alt/Cmd+Tab) |
| Fist, hold ~1 s (orange bar fills) | Pause / resume everything |

Tips: keep your hand about 40-70 cm from the camera, palm facing it, in good light. The green
rectangle in the preview is the active area; it maps to your whole screen, so you never need
to reach to the edges. Do a quick **fist hold to pause** whenever you want to use the keyboard
and mouse normally.

## Tuning

| Problem | Fix |
|---|---|
| Cursor shaky | `--min-cutoff 0.8` (lower = smoother, a bit laggier) |
| Cursor laggy | `--min-cutoff 2.0` |
| Hard to reach screen corners | `--margin 0.25` |
| Scrolling too fast / slow | `--scroll-speed 0.5` / `--scroll-speed 2` |
| Wrong camera | `--camera 1` |
| Slow frame rate | `--width 480 --height 360` |
| `no attribute 'solutions'` | You have an old copy of the script; this version uses the Tasks API |
| Pinch triggers too easily / not easily | edit `pinch_on` / `pinch_off` in `Config` |
| Swipes too sensitive / hard | edit `swipe_dist` in `Config` |

## How it works

`gesture_nav.py` has four layers:

1. **Tracking**: OpenCV grabs mirrored frames, MediaPipe's HandLandmarker (Tasks API) gives 21 landmarks.
2. **Gesture logic** (`classify_pose`, `pinch_ratio`): finger-extension and distance rules, normalised by hand size so they work at any distance. A pose must be stable for 3 frames, and the pinch uses two thresholds (hysteresis), to prevent accidental triggers.
3. **Controller**: a small state machine (move, pinch/drag, scroll, swipes, pause) with a One Euro filter for the cursor, swipe cooldowns, and a fist-hold clutch.
4. **Actions**: `pyautogui` for mouse and OS-specific hotkeys (see `build_hotkeys` to remap any swipe).

Add a new gesture: add a pose rule in `classify_pose`, a handler in `Controller.update`, and a hotkey in `build_hotkeys`.

## Safety notes
- Failsafe corner-abort is disabled (the cursor legitimately reaches corners), so the fist-pause, `p`, and `q`/`Esc` are your stop controls. Try `--dry-run` first.
- Everything runs locally; no video leaves your computer.

## Credits

Created by **Manvidu.io**
