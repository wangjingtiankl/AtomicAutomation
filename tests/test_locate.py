"""Locator-layer tests on synthetic images (no screen touched) plus
optional live checks — everything degrades gracefully per engine.

Run: python tests/test_locate.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageFont

from humanops import uia_bridge, vision
from humanops._target import Target


def synthetic_page():
    """900x650 canvas with three button-like rectangles and two labels."""
    img = Image.new("RGB", (900, 650), "#f0f0f0")
    d = ImageDraw.Draw(img)
    buttons = [(60, 80, 180, 130), (60, 200, 240, 250), (400, 80, 560, 130)]
    for x0, y0, x1, y1 in buttons:
        d.rectangle([x0, y0, x1, y1], fill="#3a6ea5", outline="#1c3550", width=3)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
        font_cn_ok = False
    except OSError:
        font = ImageFont.load_default()
    d.text((70, 330), "Login", fill="#202020", font=font)
    d.text((70, 420), "Cancel", fill="#202020", font=font)
    return img, buttons


def test_contours():
    img, buttons = synthetic_page()
    regions = vision.segment(img)
    centers_inside = [
        any(r.x <= cx <= r.x + r.w and r.y <= cy <= r.y + r.h
            for r in regions)
        for cx, cy in [(x0 + (x1 - x0) // 2, y0 + (y1 - y0) // 2)
                       for x0, y0, x1, y1 in buttons]
    ]
    assert len(regions) >= 3, f"too few regions: {len(regions)}"
    assert all(centers_inside), f"buttons not covered: {centers_inside}"
    print(f"OK contours: {len(regions)} regions, all 3 buttons covered")


def test_template():
    img, buttons = synthetic_page()
    x0, y0, x1, y1 = buttons[0]
    tpl = img.crop((x0, y0, x1, y1))
    hit = vision.match_template(img, tpl)
    assert hit is not None, "template not found at scale 1.0"
    assert abs(hit.x - x0) <= 2 and abs(hit.y - y0) <= 2
    print(f"OK template: found at ({hit.x}, {hit.y}) score={hit.score}")


def test_ocr():
    try:
        lines = vision.ocr_lines(synthetic_page()[0])
    except RuntimeError as e:
        print(f"SKIP ocr: {e}")
        return
    joined = " ".join(t for t, *_ in lines).lower()
    assert "login" in joined, f"ocr lines: {[t for t, *_ in lines]}"
    hit = vision.find_text(synthetic_page()[0], "login")
    assert hit is not None and hit.w > 0
    print(f"OK ocr: {len(lines)} lines, 'Login' found at {hit.center}")


def test_fuzzy_ocr():
    img = synthetic_page()[0]
    try:
        vision.ocr_lines(img)
    except RuntimeError as e:
        print(f"SKIP fuzzy ocr: {e}")
        return
    hit = vision.find_text(img, "Logn")     # typo: mising 'i'
    assert hit is not None, "fuzzy match failed for 'Logn'"
    print("OK fuzzy ocr: 'Logn' matched 'Login'")


def test_cached_ocr():
    img = synthetic_page()[0]
    try:
        cache = vision.CachedOCR()
        cache.ocr(img)
    except RuntimeError as e:
        print(f"SKIP cached ocr: {e}")
        return
    t0 = time.monotonic()
    lines_same = cache.ocr(img)             # identical frame: all reused
    idle = time.monotonic() - t0

    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    d.rectangle([600, 500, 760, 550], fill="#3a6ea5", outline="#111", width=2)
    try:
        d.text((610, 505), "NewButton", fill="#ffffff",
               font=ImageFont.truetype("arial.ttf", 32))
    except OSError:
        d.text((610, 505), "NewButton", fill="#ffffff")
    t0 = time.monotonic()
    lines_changed = cache.ocr(img)          # one dirty tile re-recognized
    dirty = time.monotonic() - t0

    # OCR may misread the label (here: NewButtor) — the fuzzy matcher
    # must still connect it to the query
    assert vision.candidates_from_lines(lines_changed, "newbutton"), \
        "new region's text missed"
    print(f"OK cached ocr: idle {idle:.3f}s vs dirty {dirty:.2f}s "
          f"({len(lines_changed)} lines)")


def test_uia():
    if not uia_bridge.available():
        print("SKIP uia: uiautomation not installed")
        return
    t0 = time.monotonic()
    controls = uia_bridge.dump(max_depth=2, max_controls=100)
    print(f"OK uia: {len(controls)} top controls in {time.monotonic() - t0:.2f}s")
    # passive sanity: some control with a label and a sane box
    named = [c for c in controls if c.label][:5]
    for c in named:
        assert c.w > 0 and c.h > 0


def test_omni():
    from humanops.omni_bridge import OmniParser

    omni = OmniParser()
    if not omni.available():
        print("SKIP omni: isolated venv/model not present")
        return
    try:
        img = vision.screenshot()
        targets = omni.detect(img)
        assert all(t.w > 0 and t.h > 0 for t in targets)
        print(f"OK omni: device={omni.device}, "
              f"{len(targets)} interactive elements in {omni.detect_seconds:.2f}s")
    finally:
        omni.close()


def test_omni_shm():
    """Shared-memory transport must work and agree with the base64 path.

    Boxes are compared by IoU rather than equality: the base64 path sends
    JPEG (lossy) while shm sends raw RGB, so the detector may shift a box
    by a pixel or two around the confidence threshold.
    """
    from humanops.omni_bridge import OmniParser

    def iou(a, b):
        ax2, ay2 = a[0] + a[2], a[1] + a[3]
        bx2, by2 = b[0] + b[2], b[1] + b[3]
        ix = max(0, min(ax2, bx2) - max(a[0], b[0]))
        iy = max(0, min(ay2, by2) - max(a[1], b[1]))
        inter = ix * iy
        union = a[2] * a[3] + b[2] * b[3] - inter
        return inter / union if union else 0.0

    omni = OmniParser(use_shm=False)
    if not omni.available():
        print("SKIP omni shm: isolated venv/model not present")
        return
    try:
        img = vision.screenshot((0, 0, 1280, 800))
        base = omni.detect(img)
        resp, scale = omni._detect_via_shm(img, omni.conf, omni.iou)
        shm_boxes = [
            (int(round(t["x"] / scale)), int(round(t["y"] / scale)),
             int(round(t["w"] / scale)), int(round(t["h"] / scale)))
            for t in resp["targets"]
        ]
        base_boxes = [(t.x, t.y, t.w, t.h) for t in base]
        if not base_boxes and not shm_boxes:
            print("OK omni shm: transport works (no elements in probe region)")
            return
        matched = sum(
            1 for b in base_boxes
            if any(iou(b, s) >= 0.5 for s in shm_boxes)
        )
        ratio = matched / max(1, len(base_boxes))
        assert ratio >= 0.9, (
            f"shm/base64 mismatch: base={len(base_boxes)} shm={len(shm_boxes)} "
            f"matched={matched} ({ratio:.0%})"
        )
        print(f"OK omni shm: {len(shm_boxes)} boxes vs base64 "
              f"{len(base_boxes)} ({ratio:.0%} matched)")
    finally:
        omni.close()


def test_omni_caption():
    """Opt-in (HUMANOPS_TEST_CAPTION=1): loads the 1GB Florence-2 model."""
    import os

    if not os.environ.get("HUMANOPS_TEST_CAPTION"):
        print("SKIP omni caption: set HUMANOPS_TEST_CAPTION=1 to run (slow)")
        return
    from humanops.omni_bridge import OmniParser

    omni = OmniParser()
    if not omni.available():
        print("SKIP omni caption: worker unavailable")
        return
    try:
        img = vision.screenshot((0, 0, 1200, 800))
        targets = omni.detect(img)[:3]      # cap the cost
        if not targets:
            print("SKIP omni caption: nothing detected in probe region")
            return
        targets = omni.caption(img, targets)
        assert all(t.label for t in targets), "some captions came back empty"
        print(f"OK omni caption: {len(targets)} labels in {omni.caption_seconds:.1f}s "
              f"(device={omni.device})")
    finally:
        omni.close()


def main():
    test_contours()
    test_template()
    test_ocr()
    test_fuzzy_ocr()
    test_cached_ocr()
    test_uia()
    test_omni()
    test_omni_shm()
    test_omni_caption()
    print("all locate tests passed")


if __name__ == "__main__":
    main()
