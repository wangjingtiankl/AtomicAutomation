"""Tests for P0/P1/P2 compatibility-first optimizations across humanops."""

import asyncio
import gc
import sys
import threading
import time
import weakref
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import humanops
from humanops import (
    ActionCancelled,
    ActionStep,
    EmergencyStopWatcher,
    FailSafeAbort,
    FocusLostError,
    HIDBridgeBackend,
    HumanOpsContext,
    Locator,
    OmniParser,
    SendInputBackend,
    Target,
    act_and_verify,
    audit,
    plan_move_to,
    plan_scroll,
    plan_type,
    run_plan,
    run_plan_async,
    vision,
)
from humanops._backend import _is_extended_vk, _utf16_code_units, _vk_for_key
from humanops.omni_bridge import _crop_dhash


def test_p0_multimonitor_negative_failsafe():
    backend = SendInputBackend(failsafe=True)
    orig_vsr = humanops._backend.virtual_screen_rect
    # Secondary monitor on left: virtual origin is (-1920, 0)
    humanops._backend.virtual_screen_rect = lambda: (-1920, 0, 3840, 1080)
    try:
        # (-500, 0) is safe on the secondary monitor — must NOT abort!
        assert backend._check_failsafe((-500.0, 0.0)) == (-500.0, 0.0)
        # (-1920, 0) IS the true virtual top-left corner — MUST abort!
        try:
            backend._check_failsafe((-1920.0, 0.0))
        except FailSafeAbort:
            pass
        else:
            raise AssertionError("expected FailSafeAbort at virtual origin (-1920, 0)")
    finally:
        humanops._backend.virtual_screen_rect = orig_vsr


def test_p0_extended_keys_and_utf16_surrogate_pairs():
    for name in ("left", "right", "up", "down", "home", "end", "delete", "pageup", "pagedown"):
        vk = _vk_for_key(name)
        assert vk is not None and _is_extended_vk(vk), f"{name} must be extended VK"
    assert not _is_extended_vk(_vk_for_key("a"))
    # Emoji 🚀 (U+1F680) must split into 2 UTF-16 surrogate code units
    units = list(_utf16_code_units("A🚀"))
    assert units == [0x0041, 0xD83D, 0xDE80], f"unexpected UTF-16 units: {units}"


def test_p0_act_and_verify_default_no_retry_and_verify_region():
    calls = {"n": 0}
    seen_regions = []
    orig_ss = vision.screenshot

    def fake_ss(region=None):
        seen_regions.append(region)
        return Image.new("RGB", (40, 40), (100, 100, 100))

    vision.screenshot = fake_ss
    try:
        t = Target(10, 10, 40, 20, label="Submit")
        res = act_and_verify(
            t,
            lambda _: calls.__setitem__("n", calls["n"] + 1),
            settle=0.0,
            verify_region=(0, 0, 500, 500),
        )
        assert not res.ok
        assert calls["n"] == 1, f"default retries must be 0 (1 attempt), got {calls['n']}"
        assert all(r == (0, 0, 500, 500) for r in seen_regions)
    finally:
        vision.screenshot = orig_ss


def test_p0_omni_weakref_gc_and_dhash_lru():
    omni = OmniParser(max_captions=2)
    ref = weakref.ref(omni)
    img1 = Image.new("RGB", (64, 64), (20, 20, 20))
    ImageDraw.Draw(img1).rectangle((8, 8, 32, 32), fill=(240, 240, 240))
    img2 = Image.new("RGB", (64, 64), (20, 20, 20))
    ImageDraw.Draw(img2).ellipse((8, 8, 56, 56), fill=(240, 120, 40))
    h1 = _crop_dhash(img1, (0, 0, 64, 64))
    h2 = _crop_dhash(img2, (0, 0, 64, 64))
    assert h1 != h2, "different icons at same box must produce distinct dHash"

    omni._caption_cache_put((0, 0, 10, 10, 1), "save")
    omni._caption_cache_put((0, 0, 10, 10, 2), "open")
    omni._caption_cache_put((0, 0, 10, 10, 3), "close")
    assert len(omni._captions) == 2 and (0, 0, 10, 10, 1) not in omni._captions

    del omni
    gc.collect()
    assert ref() is None, "OmniParser leaked via strong atexit reference"


def test_p1_context_isolation_last_pos_focus_cancel_redact():
    ev = threading.Event()
    with HumanOpsContext(dry_run=True, last_pos=(10, 20), cancel_event=ev) as ctx:
        assert humanops._backend.position() == (10.0, 20.0)
        humanops._backend.move_to(50, 60)
        assert ctx.last_pos == (50.0, 60.0)
        trace = ctx.start_trace()
        orig_sleep = humanops.typing.time.sleep
        humanops.typing.time.sleep = lambda s: None
        try:
            humanops.human_type("SecretPass123!", typo_rate=0.0, key_dynamics=True, redact=True)
        finally:
            humanops.typing.time.sleep = orig_sleep
        recorded_vals = [v for _, k, v in trace if k in ("key_down", "key_up", "write", "press")]
        assert recorded_vals and all(v == "***" for v in recorded_vals), f"secret leaked: {recorded_vals}"

        ev.set()
        try:
            humanops._backend.move_to(100, 100)
        except ActionCancelled:
            pass
        else:
            raise AssertionError("expected ActionCancelled when cancel_event is set")

    # Outside context, default last_pos is unaffected
    assert humanops.current_context().last_pos != (50.0, 60.0)

    # Focus guard test
    ctx_fg = HumanOpsContext(dry_run=False, target_hwnd=999, on_focus_lost="raise")
    try:
        ctx_fg.check_focus(fg_fn=lambda: 123)
    except FocusLostError:
        pass
    else:
        raise AssertionError("expected FocusLostError when foreground hwnd differs")


def test_p1_full_ascii_key_dynamics_and_audit():
    events = []
    hid = HIDBridgeBackend(lambda ev: events.append(ev), closed_loop=False)
    with HumanOpsContext(backend=hid, dry_run=False, seed=17) as ctx:
        trace = ctx.start_trace()
        orig_sleep = humanops.typing.time.sleep
        humanops.typing.time.sleep = lambda s: orig_sleep(0.006)
        try:
            humanops.human_type("Hi! 42", typo_rate=0.0, key_dynamics=True)
        finally:
            humanops.typing.time.sleep = orig_sleep
        # Uppercase 'H', '!', and ' ' must emit key_down/key_up (no write fallback)
        ops = [e["op"] for e in events]
        assert "write" not in ops
        keys_down = [e["key"] for e in events if e["op"] == "key_down"]
        assert "shift" in keys_down and "space" in keys_down and "1" in keys_down
        rep = audit.audit_trace(trace)
        assert rep.zero_dwell_ratio == 0.0, f"expected 0% zero-dwell, got {rep}"


def test_p1_cached_ocr_dirty_ratio_short_circuit():
    img = Image.new("RGB", (320, 320), (240, 240, 240))
    sizes = []
    orig_ocr = vision.ocr_lines

    def fake_ocr(im):
        sizes.append(im.size)
        return [("Line", 10, 10, 40, 15, 0.99)]

    vision.ocr_lines = fake_ocr
    try:
        cache = vision.CachedOCR(tile=160, full_reocr_ratio=0.5)
        cache.ocr(img)
        # Repaint entire frame (>50% dirty) -> must short-circuit to 1 full-frame call
        img2 = Image.new("RGB", (320, 320), (20, 20, 20))
        cache.ocr(img2)
        assert sizes == [(320, 320), (320, 320)], f"expected full-frame short-circuit, got {sizes}"
    finally:
        vision.ocr_lines = orig_ocr


def test_p2_pure_plans_and_async_runner():
    with HumanOpsContext(dry_run=True, seed=5) as ctx:
        steps_m = plan_move_to(300, 200, start=(10, 10))
        steps_t = plan_type("Ab!", key_dynamics=True)
        steps_s = plan_scroll(250, direction="down")
        assert len(steps_m) > 10 and all(isinstance(s, ActionStep) for s in steps_m)
        assert any(s.op == "key_down" and s.args == ("shift",) for s in steps_t)
        assert any(s.op == "scroll" for s in steps_s)

        # Execute asynchronously with zero delay override
        fast_steps = [ActionStep(s.op, s.args, s.kwargs, delay_after=0.0) for s in steps_m[:15]]
        trace = ctx.start_trace()
        asyncio.run(run_plan_async(fast_steps))
        assert len(trace) >= 10


def test_p2_pluggable_finder_and_hid_closed_loop():
    class MockVLMFinder:
        name = "mock_vlm"

        def find(self, query, frame, locator, **kwargs):
            return Target(12, 34, 56, 20, score=0.95, kind="button", label=query, source="mock_vlm")

    orig_ss = vision.screenshot
    vision.screenshot = lambda region=None: Image.new("RGB", (200, 200), (255, 255, 255))
    try:
        loc = Locator()
        loc.register_finder(MockVLMFinder(), priority=5)
        hit = loc.locate("MagicButton", use_uia=False, use_ocr=False)
        assert hit is not None and hit.source == "mock_vlm" and hit.x == 12
    finally:
        vision.screenshot = orig_ss

    # Closed-loop HID gain calibration: simulate 2x OS pointer sensitivity
    pos = [0.0, 0.0]

    def fake_hid(ev):
        if ev["op"] == "move_rel":
            pos[0] += ev["dx"] * 2.0
            pos[1] += ev["dy"] * 2.0

    hid = HIDBridgeBackend(fake_hid, position_fn=lambda: tuple(pos), closed_loop=True, alpha=0.5)
    for _ in range(6):
        hid.move_rel(40, 20)
    gx, gy = hid.gain
    assert 1.7 <= gx <= 2.1 and 1.7 <= gy <= 2.1, f"closed-loop gain failed to converge: {(gx, gy)}"

    # EmergencyStopWatcher is safe no-op on non-Windows
    with EmergencyStopWatcher() as w:
        assert not w.cancel_event.is_set()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"OK {name}")
    print("all optimization tests passed")
