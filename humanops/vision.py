"""Screen capture and local visual element detection.

- Per-Monitor DPI Awareness via _win32.ensure_dpi_aware()
- Thread-local ``mss`` fast capture (safe under ThreadPoolExecutor) with PIL fallback
- Vectorized ``CachedOCR`` with zero-copy RGB->GRAY conversion, dirty-ratio
  full-frame short-circuit, padded crops, and IoU deduplication
- Grayscale fast multi-scale template matching with early exit
"""

import ctypes
import threading
import numpy as np
from PIL import Image, ImageGrab

from ._target import Target
from ._win32 import IS_WIN, ensure_dpi_aware, virtual_screen_rect

_mss_local = threading.local()


def _get_mss():
    import mss

    ctx = getattr(_mss_local, "ctx", None)
    if ctx is None:
        ctx = mss.mss()
        _mss_local.ctx = ctx
    return ctx


def screenshot(region=None):
    """Grab the screen (or (left, top, right, bottom) crop) as PIL RGB."""
    ensure_dpi_aware()
    try:
        sct = _get_mss()
        if region:
            l, t, r, b = region
            mon = {"left": int(l), "top": int(t),
                   "width": max(1, int(r - l)), "height": max(1, int(b - t))}
        else:
            mon = sct.monitors[0]
        raw = sct.grab(mon)
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    except Exception:
        pass

    img = ImageGrab.grab(all_screens=True)
    if region:
        vx, vy, _, _ = virtual_screen_rect()
        l, t, r, b = region
        img = img.crop((l - vx, t - vy, r - vx, b - vy))
    return img


def monitor_scales():
    """Per-monitor DPI scale factors [(index, 1.0), ...]."""
    if not IS_WIN:
        return []
    ensure_dpi_aware()
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.GetDpiForMonitor.argtypes = [
            ctypes.c_void_p, ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        shcore.GetDpiForMonitor.restype = ctypes.HRESULT
    except OSError:
        return []

    handles = []

    def _cb(hmon, hdc, rect, data):
        handles.append(hmon)
        return 1

    WINEVENT = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_long)
    try:
        ctypes.WinDLL("user32").EnumDisplayMonitors(0, 0, WINEVENT(_cb), 0)
    except Exception:
        return []

    out = []
    for i, hmon in enumerate(handles):
        dx = ctypes.c_uint()
        dy = ctypes.c_uint()
        try:
            shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy))
            out.append((i, round(dx.value / 96.0, 3)))
        except Exception:
            out.append((i, None))
    return out


def to_cv(img):
    """PIL RGB -> OpenCV BGR ndarray."""
    arr = np.asarray(img.convert("RGB"))
    return arr[:, :, ::-1].copy()


def _to_gray(img):
    """Fast PIL RGB -> OpenCV grayscale without an intermediate BGR copy."""
    import cv2

    rgb = np.asarray(img.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


_ocr = None


def set_ocr_engine(name):
    global _ocr
    _ocr = _make_engine(name)


def _make_engine(name):
    if name == "rapid":
        try:
            from rapidocr import RapidOCR
        except ImportError:
            from rapidocr_onnxruntime import RapidOCR
        return ("rapid", RapidOCR())
    if name == "tesseract":
        import pytesseract

        pytesseract.get_tesseract_version()
        return ("tesseract", pytesseract)
    raise ValueError(f"unknown OCR engine {name!r}")


def _get_ocr():
    global _ocr
    if _ocr is None:
        try:
            _ocr = _make_engine("rapid")
        except ImportError:
            _ocr = _make_engine("tesseract")
    return _ocr


def ocr_lines(img):
    """Recognize text lines. Returns [(text, x, y, w, h, conf), ...]."""
    kind, engine = _get_ocr()
    cv = to_cv(img)
    if kind == "rapid":
        res = engine(cv)
        items = []
        if res is not None:
            if getattr(res, "boxes", None) is not None:
                for box, text, conf in zip(res.boxes, res.txts, res.scores):
                    items.append((box, text, float(conf)))
            elif isinstance(res, tuple) and len(res) == 2:
                for item in res[0] or []:
                    items.append((item[0], item[1], float(item[2])))
        out = []
        for box, text, conf in items:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            out.append((str(text), int(min(xs)), int(min(ys)),
                        int(max(xs) - min(xs)), int(max(ys) - min(ys)), conf))
        return out

    import pytesseract

    data = pytesseract.image_to_data(
        Image.fromarray(cv[:, :, ::-1]), config="--psm 11",
        output_type=pytesseract.Output.DICT)
    lines = {}
    for i, n in enumerate(data["text"]):
        if not n.strip() or int(data["conf"][i]) < 40:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append((data["left"][i], data["top"][i],
                                          data["width"][i], data["height"][i], n))
    out = []
    for words in lines.values():
        text = " ".join(w[4] for w in words)
        x = min(w[0] for w in words)
        y = min(w[1] for w in words)
        w = max(w[0] + w[2] for w in words) - x
        h = max(w[1] + w[3] for w in words) - y
        out.append((text, x, y, w, h, 0.7))
    return out


def _match_score(query_norm, text_norm):
    if text_norm.lstrip("@") == query_norm.lstrip("@"):
        return 1.0
    if query_norm in text_norm:
        return 0.98
    if not _fuzzy_enabled():
        return 0.0
    try:
        from rapidfuzz import fuzz
    except ImportError:
        return 0.0
    return fuzz.partial_ratio(query_norm, text_norm) / 100.0


def _fuzzy_enabled():
    return True


def text_candidates(img, query, *, limit=4, fuzz_threshold=0.72):
    return candidates_from_lines(ocr_lines(img), query,
                                 limit=limit, fuzz_threshold=fuzz_threshold)


def candidates_from_lines(lines, query, *, limit=4, fuzz_threshold=0.72):
    query_norm = " ".join(query.lower().split())
    cands = []
    for text, x, y, w, h, conf in lines:
        quality = _match_score(query_norm, " ".join(text.lower().split()))
        if quality >= fuzz_threshold:
            cands.append((quality * conf, Target(
                x, y, w, h, score=round(quality * conf, 2), kind="text",
                label=text, source="ocr")))
    cands.sort(key=lambda p: -p[0])
    return [t for _, t in cands[:limit]]


def find_text(img, query, *, anchor=None, dx=0, dy=0):
    best = text_candidates(img, query, limit=1)
    if not best:
        return None
    best = best[0]
    if anchor is None:
        return best
    return _anchor_neighbour(best, anchor, dx, dy)


def _anchor_neighbour(label, anchor, dx, dy):
    gap = 12
    if anchor == "right":
        return label.offset(label.w + gap + dx, (0 - label.h // 4) + dy)
    if anchor == "left":
        return label.offset(-(label.w + gap + 60) + dx, dy)
    if anchor == "below":
        return label.offset(dx, label.h + gap + dy)
    if anchor == "above":
        return label.offset(dx, -(label.h + gap + 30) + dy)
    raise ValueError(f"unknown anchor {anchor!r}")


def _box_iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    return inter / max(1, aw * ah + bw * bh - inter)


class CachedOCR:
    """Vectorized tile-diffing OCR cache with zero-copy grayscale diff,
    dirty-ratio full-frame short-circuit, border padding, and IoU dedup."""

    def __init__(self, *, tile=160, dirty_threshold=6.0, pad=24,
                 full_reocr_ratio=0.5):
        self.tile = tile
        self.dirty_threshold = dirty_threshold
        self.pad = pad
        self.full_reocr_ratio = float(full_reocr_ratio)
        self._prev_gray = None
        self._lines = []

    def ocr(self, img):
        import cv2

        gray = _to_gray(img)
        h, w = gray.shape
        if self._prev_gray is None or self._prev_gray.shape != gray.shape:
            self._prev_gray = gray
            self._lines = ocr_lines(img)
            return list(self._lines)

        diff = cv2.absdiff(gray, self._prev_gray)
        ty_n = (h + self.tile - 1) // self.tile
        tx_n = (w + self.tile - 1) // self.tile
        pad_h = ty_n * self.tile - h
        pad_w = tx_n * self.tile - w
        if pad_h or pad_w:
            diff = np.pad(diff, ((0, pad_h), (0, pad_w)), mode="constant")
        means = diff.reshape(ty_n, self.tile, tx_n, self.tile).mean(axis=(1, 3))
        ys, xs = np.where(means > self.dirty_threshold)
        if len(xs) == 0:
            return list(self._lines)

        # Short-circuit: when >50% tiles changed (e.g. page scroll), one full-frame
        # OCR pass is faster than multiple cropped ONNX invocations.
        if len(xs) / max(1, tx_n * ty_n) > self.full_reocr_ratio:
            self._prev_gray = gray
            self._lines = ocr_lines(img)
            return list(self._lines)

        dirty_tiles = {(int(tx), int(ty)) for tx, ty in zip(xs, ys)}
        clusters = _tile_clusters(dirty_tiles)

        crop_boxes = []
        for tx0, ty0, tx1, ty1 in clusters:
            px0 = max(0, tx0 * self.tile - self.pad)
            py0 = max(0, ty0 * self.tile - self.pad)
            px1 = min(w, (tx1 + 1) * self.tile + self.pad)
            py1 = min(h, (ty1 + 1) * self.tile + self.pad)
            crop_boxes.append((px0, py0, px1, py1))

        def _in_any_crop(l):
            cx, cy = l[1] + l[3] // 2, l[2] + l[4] // 2
            return any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in crop_boxes)

        kept = [l for l in self._lines if not _in_any_crop(l)]

        for px0, py0, px1, py1 in crop_boxes:
            crop = img.crop((px0, py0, px1, py1))
            for text, x, y, lw, lh, conf in ocr_lines(crop):
                new_line = (text, x + px0, y + py0, lw, lh, conf)
                new_box = (new_line[1], new_line[2], lw, lh)
                if not any(_box_iou(new_box, (k[1], k[2], k[3], k[4])) > 0.45 for k in kept):
                    kept.append(new_line)

        self._lines = kept
        self._prev_gray = gray
        return list(self._lines)


def _tile_clusters(tiles):
    remaining = set(tiles)
    clusters = []
    while remaining:
        seed = remaining.pop()
        group = [seed]
        stack = [seed]
        while stack:
            cx, cy = stack.pop()
            for nb in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                if nb in remaining:
                    remaining.discard(nb)
                    group.append(nb)
                    stack.append(nb)
        xs = [g[0] for g in group]
        ys = [g[1] for g in group]
        clusters.append((min(xs), min(ys), max(xs), max(ys)))
    return clusters


def segment(img, *, min_area=600, min_side=12, max_fraction=0.25):
    import cv2

    gray = _to_gray(img)
    h_img, w_img = gray.shape[:2]
    edges = cv2.Canny(gray, 40, 140)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)

    boxes = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < min_side or h < min_side:
            continue
        area = w * h
        if area < min_area or area > max_fraction * w_img * h_img:
            continue
        aspect = w / max(1, h)
        if aspect > 12 or aspect < 1 / 12:
            continue
        fill = cv2.contourArea(c) / area
        boxes.append(Target(x, y, w, h, score=round(0.5 + 0.5 * fill, 2),
                            kind="region", source="contour"))

    boxes.sort(key=lambda t: -t.area())
    kept = []
    for b in boxes:
        if not any(k.contains(b) for k in kept):
            kept.append(b)
    return kept


def match_template(img, template, *, threshold=0.8,
                   scales=(1.0, 0.9, 1.1, 0.8, 1.2), early_exit=0.95):
    """Grayscale multi-scale template match with early exit on high confidence."""
    import cv2

    if not isinstance(template, Image.Image):
        template = Image.open(template)
    big = _to_gray(img)
    tpl = _to_gray(template)
    th, tw = tpl.shape[:2]

    best, best_score = None, threshold
    for s in scales:
        resized = cv2.resize(tpl, (max(2, int(tw * s)), max(2, int(th * s))))
        if resized.shape[0] >= big.shape[0] or resized.shape[1] >= big.shape[1]:
            continue
        res = cv2.matchTemplate(big, resized, cv2.TM_CCOEFF_NORMED)
        _, maxv, _, maxloc = cv2.minMaxLoc(res)
        if maxv >= best_score:
            best = Target(maxloc[0], maxloc[1], resized.shape[1],
                          resized.shape[0], score=round(float(maxv), 3),
                          kind="template", source="template")
            best_score = float(maxv)
            if early_exit and best_score >= early_exit:
                break
    return best
