"""Comprehensive tests for humanops v0.2 kernel upgrades:
- HumanOpsContext state isolation & HIDBridgeBackend
- Stuck-key / stuck-mouse safety release on exception
- mouse._stroke monotonic smoothness & audit_trace statistical gate
- Target 2D Gaussian click spread
- typing key_dynamics (Dwell + Rollover) & typing_ime dimensionless sigma
- scroll single-detent pulses
- Locator.stats property & ScreenMap & act_and_verify closed-loop
- layout fast _dominant_bg, dark-mode foreground color, LayoutDocument
- CachedOCR vectorized diff + IoU dedup
- calibrate anonymized suggest_persona & time import
"""

import math
import sys
import time
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import humanops
from humanops import (
    HIDBridgeBackend,
    HumanOpsContext,
    Locator,
    Persona,
    ScreenMap,
    Target,
    act_and_verify,
    audit,
    calibrate,
    layout,
    vision,
)


def test_context_isolation_and_hid_backend():
    events = []
    hid = HIDBridgeBackend(lambda ev: events.append(ev), position_fn=lambda: (100.0, 100.0))
    with HumanOpsContext(backend=hid, dry_run=False, seed=7, persona=Persona(tempo=0.7)):
        assert humanops._persona.tempo() == 0.7
        humanops._backend.move_rel(15, -10)
        humanops._backend.press("a")
        humanops._backend.scroll(-1)
    assert humanops._persona.tempo() == 1.0
    ops = [e["op"] for e in events]
    assert ops == ["move_rel", "key_down", "key_up", "scroll"], ops


def test_hold_key_and_mouse_release_on_abort():
    events = []
    hid = HIDBridgeBackend(lambda ev: events.append(ev))
    with HumanOpsContext(backend=hid, dry_run=False):
        try:
            with humanops._backend.hold_key("ctrl"):
                with humanops._backend.hold_mouse("left"):
                    raise RuntimeError("simulated abort")
        except RuntimeError:
            pass
    assert ("key_up", "ctrl") in [(e["op"], e.get("key")) for e in events]
    assert ("mouse_up", "left") in [(e["op"], e.get("button")) for e in events]
    assert not hid._held_keys and not hid._held_buttons


def test_mouse_stroke_monotonic_and_audit():
    with HumanOpsContext(dry_run=True, seed=42) as ctx:
        trace = ctx.start_trace()
        orig_sleep = humanops.mouse.precise_sleep
        orig_tsleep = humanops.mouse.time.sleep
        humanops.mouse.precise_sleep = lambda s: time.sleep(min(s, 0.001))
        humanops.mouse.time.sleep = lambda s: None
        try:
            t = Target(400, 300, 120, 40, label="Submit")
            for _ in range(6):
                humanops._backend.move_to(50, 50)
                humanops.human_click(t)
        finally:
            humanops.mouse.precise_sleep = orig_sleep
            humanops.mouse.time.sleep = orig_tsleep
        rep = audit.audit_trace(trace)
        assert rep.move_count > 50
        assert rep.stroke_reversal_rate < 0.12, f"too jittery: {rep}"
        assert rep.click_spread_px is not None and rep.click_spread_px > 1.0, (
            f"clicks collapsed to single pixel: {rep.click_spread_px}"
        )


def test_typing_key_dynamics_and_ime_sigma():
    events = []
    hid = HIDBridgeBackend(lambda ev: events.append(ev))
    with HumanOpsContext(backend=hid, dry_run=False, seed=9):
        orig_sleep = humanops.typing.time.sleep
        orig_ime_sleep = humanops.typing_ime.time.sleep
        sleeps_ime = []
        humanops.typing.time.sleep = lambda s: None
        humanops.typing_ime.time.sleep = lambda s: sleeps_ime.append(s)
        try:
            humanops.human_type("the quick fox", typo_rate=0.0, key_dynamics=True)
            humanops.human_type_ime("ni hao shi jie zhe shi ce shi", typo_rate=0.0)
        finally:
            humanops.typing.time.sleep = orig_sleep
            humanops.typing_ime.time.sleep = orig_ime_sleep
    assert any(e["op"] == "key_down" for e in events)
    assert any(e["op"] == "key_up" for e in events)
    mean_s = sum(sleeps_ime) / len(sleeps_ime)
    std_s = math.sqrt(sum((x - mean_s) ** 2 for x in sleeps_ime) / len(sleeps_ime))
    assert std_s / mean_s > 0.15, f"IME timing too constant: CV={std_s / mean_s:.3f}"


def test_scroll_single_detent_pulses():
    events = []
    hid = HIDBridgeBackend(lambda ev: events.append(ev))
    with HumanOpsContext(backend=hid, dry_run=False, seed=3):
        orig_sleep = humanops.scroll.time.sleep
        humanops.scroll.time.sleep = lambda s: None
        try:
            humanops.human_scroll(500, direction="down")
        finally:
            humanops.scroll.time.sleep = orig_sleep
    notches = [e["notches"] for e in events if e["op"] == "scroll"]
    assert len(notches) >= 3
    assert all(abs(n) == 1 for n in notches), f"expected single-detent ±1, got {notches}"


def test_locator_stats_property_and_screen_map():
    loc = Locator()
    s = loc.stats
    assert isinstance(s, dict) and s["calls"] == 0
    sm = ScreenMap(size=(1280, 720), elements=[Target(10, 20, 80, 30, kind="button", label="OK", source="uia")])
    prompt = sm.to_compact_prompt()
    assert "[0] button (50,35) 80x30 [uia] 'OK'" in prompt


def test_act_and_verify_closed_loop():
    frames = [
        Image.new("RGB", (60, 60), (20, 20, 20)),
        Image.new("RGB", (60, 60), (200, 200, 200)),
    ]
    idx = {"i": 0}
    orig_ss = vision.screenshot
    vision.screenshot = lambda region=None: frames[min(idx["i"], len(frames) - 1)]
    try:
        t = Target(10, 10, 40, 40, label="btn")
        res = act_and_verify(t, lambda _: idx.__setitem__("i", 1), settle=0.0, pixel_threshold=5.0)
        assert res.ok and res.changed and res.pixel_diff > 100.0
    finally:
        vision.screenshot = orig_ss


def test_layout_fast_bg_and_dark_mode_color():
    img = Image.new("RGB", (1920, 1080), (24, 24, 30))
    d = ImageDraw.Draw(img)
    d.rectangle((50, 50, 300, 90), fill=(240, 240, 245))
    t0 = time.perf_counter()
    bg = layout._dominant_bg(np.asarray(img))
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert max(bg) < 40
    assert dt_ms < 50.0, f"_dominant_bg too slow: {dt_ms:.1f}ms"

    doc = layout.parse(img, ocr_lines_override=[("WhiteText", 50, 50, 250, 40, 0.99)])
    assert doc.char_count() == len("WhiteText")
    line = doc["blocks"][0]["children"][0]["lines"][0]
    assert min(line["color"]) > 200, f"dark mode color inverted: {line['color']}"


def test_cached_ocr_vectorized_diff_and_dedup():
    img = Image.new("RGB", (320, 320), (240, 240, 240))
    calls = {"n": 0}
    orig_ocr = vision.ocr_lines

    def fake_ocr(im):
        calls["n"] += 1
        return [("Hello", 10, 10, 60, 20, 0.99)]

    vision.ocr_lines = fake_ocr
    try:
        cache = vision.CachedOCR(tile=160)
        r1 = cache.ocr(img)
        r2 = cache.ocr(img)
        assert calls["n"] == 1 and len(r1) == 1 and len(r2) == 1
        d = ImageDraw.Draw(img)
        d.rectangle((10, 10, 80, 40), fill=(10, 10, 10))
        r3 = cache.ocr(img)
        assert calls["n"] == 2 and len(r3) == 1
    finally:
        vision.ocr_lines = orig_ocr


def test_calibrate_anonymized_persona():
    assert hasattr(calibrate, "time")
    events = []
    t = 0.0
    for i in range(120):
        t += 0.08
        events.append({"t": t, "type": "key", "cls": "char", "state": "down"})
        events.append({"t": t + 0.06, "type": "key", "cls": "char", "state": "up"})
    for i in range(4):
        t += 0.09
        events.append({"t": t, "type": "key", "cls": "backspace", "state": "down"})
    p = calibrate.suggest_persona(events)
    assert 0.5 <= p.tempo <= 1.2 and p.name == "calibrated"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"OK {name}")
    print("all kernel tests passed")
