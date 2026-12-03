"""Screen capture and visual element detection — everything local.

Optional engines, detected lazily and gracefully:
    screenshot   PIL ImageGrab (no pyautogui needed)
    ocr          RapidOCR (preferred: small, fast, CN+EN, gives boxes)
                 or tesseract fallback; VLM backends can be registered
    contours     OpenCV edge/contour segmentation
    template     OpenCV matchTemplate with scale search

Nothing here touches the network or writes files by default.
"""

import ctypes

import numpy as np
from PIL import Image, ImageGrab

from ._target import Target

_dpi_done = False


def _ensure_dpi_aware():
    """Make this process DPI-aware so screenshots and UIA coordinates
    live in one physical-pixel space regardless of display scaling."""
    global _dpi_done
    if not _dpi_done:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
        _dpi_done = True


def screenshot(region=None):
    """Grab the screen (or (left, top, right, bottom) crop) as PIL RGB.

    Grabs the full virtual screen and crops ourselves: handing PIL a
    bbox that touches a secondary monitor or negative coordinates
    (maximized windows extend 8px past the monitor edge) returns a
    misaligned stripe image on some multi-monitor setups.
    """
    _ensure_dpi_aware()
    img = ImageGrab.grab(all_screens=True)
    if region:
        vx = ctypes.windll.user32.GetSystemMetrics(76)  # virtual origin
        vy = ctypes.windll.user32.GetSystemMetrics(77)
        l, t, r, b = region
        img = img.crop((l - vx, t - vy, r - vx, b - vy))
    return img


def monitor_scales():
    """Per-monitor DPI scale factors [(index, 1.0), ...].

    Mixed-DPI setups (e.g. 100% + 150%) break the one-coordinate-space
    assumption for screenshots vs UIA — check here when cross-monitor
    targets land offset. All-equal scales = safe.
    """
    _ensure_dpi_aware()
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
    arr = np.array(img.convert("RGB"))
    return arr[:, :, ::-1].copy()


# ---- OCR ---------------------------------------------------------------

_ocr = None  # ("rapid", engine) | ("tesseract", module)


def set_ocr_engine(name):
    """Force an engine: "rapid" or "tesseract"."""
    global _ocr
    _ocr = _make_engine(name)


def _make_engine(name):
    if name == "rapid":
        try:  # new unified package (rapidocr >= 2, dataclass output)
            from rapidocr import RapidOCR
        except ImportError:  # legacy package name, (result, elapse) output
            from rapidocr_onnxruntime import RapidOCR
        return ("rapid", RapidOCR())
    if name == "tesseract":
        import pytesseract

        pytesseract.get_tesseract_version()  # binary must exist
        return ("tesseract", pytesseract)
    raise ValueError(f"unknown OCR engine {name!r}")


def _get_ocr():
    global _ocr
    if _ocr is None:
        try:
            _ocr = _make_engine("rapid")
        except ImportError:
            _ocr = _make_engine("tesseract")  # raises if binary missing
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
                # new rapidocr: RapidOCROutput(boxes, txts, scores)
                for box, text, conf in zip(res.boxes, res.txts, res.scores):
                    items.append((box, text, float(conf)))
            elif isinstance(res, tuple) and len(res) == 2:
                # legacy: (result, elapse) with result = [[box, text, conf], ...]
                # (the new package yields a boxes=None dataclass when a
                # frame has no detectable text — must not fall in here)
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
        Image.fromarray(cv[:, :, ::-1]), output_type=pytesseract.Output.DICT)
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
    """0..1 match quality: exact token beats substring beats fuzzy;
    fuzzy needs rapidfuzz (optional) and tolerates OCR misreads like
    登录→登隶. The equality tier matters when a list contains both the
    target and a superstring lookalike (live case: @bcherny vs
    @bchernyy — plain substring made them tie at 1.0 and OCR return
    order, not correctness, picked the wrong card)."""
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
    """All OCR lines matching *query*, best first. Match quality and
    OCR confidence combine into the Target score."""
    query_norm = " ".join(query.lower().split())
    cands = []
    for text, x, y, w, h, conf in ocr_lines(img):
        quality = _match_score(query_norm, " ".join(text.lower().split()))
        if quality >= fuzz_threshold:
            cands.append((quality * conf, Target(
                x, y, w, h, score=round(quality * conf, 2), kind="text",
                label=text, source="ocr")))
    cands.sort(key=lambda p: -p[0])
    return [t for _, t in cands[:limit]]


def candidates_from_lines(lines, query, *, limit=4, fuzz_threshold=0.72):
    """Same matching as text_candidates over precomputed OCR lines."""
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
    """Best OCR match for *query* (fuzzy when rapidfuzz is installed).

    anchor: None -> the text box itself; "right"/"below"/"left"/"above"
    -> the neighbouring field next to the label, offset by dx/dy —
    labels sit beside the controls they name.
    """
    best = text_candidates(img, query, limit=1)
    if not best:
        return None
    best = best[0]
    if anchor is None:
        return best
    return _anchor_neighbour(best, anchor, dx, dy)


def _anchor_neighbour(label, anchor, dx, dy):
    """Guess where the control named by *label* sits."""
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


class CachedOCR:
    """Tile-diffing OCR cache: only re-recognizes what changed.

    Screenshots taken seconds apart are mostly identical. Each frame is
    compared tile-by-tile against the previous one; unchanged tiles
    reuse cached line results, dirty tiles are cropped and re-OCRed.
    Turns repeated locate_until polling from seconds down to the cost
    of a screenshot plus the changed slivers.

    Lines are assigned to the tile containing their center, so text
    straddling a tile edge may be re-split when a neighbour changes —
    the price of the cheap diff. A size change (window moved/resized)
    forces a full re-OCR.
    """

    def __init__(self, *, tile=160, dirty_threshold=6.0):
        self.tile = tile
        self.dirty_threshold = dirty_threshold
        self._prev_gray = None
        self._lines = []

    def ocr(self, img):
        import cv2

        cv = to_cv(img)
        gray = cv2.cvtColor(cv, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        if self._prev_gray is None or self._prev_gray.shape != gray.shape:
            self._prev_gray = gray
            self._lines = ocr_lines(img)
            return list(self._lines)

        dirty = []       # pixel coords of tile origins
        for ty in range(0, h, self.tile):
            for tx in range(0, w, self.tile):
                a = gray[ty:ty + self.tile, tx:tx + self.tile]
                b = self._prev_gray[ty:ty + self.tile, tx:tx + self.tile]
                if float(np.mean(np.abs(a.astype(int) - b.astype(int)))) \
                        > self.dirty_threshold:
                    dirty.append((tx, ty))
        if not dirty:
            return list(self._lines)

        dirty_set = set(dirty)

        def tile_of(x, y):
            return (x // self.tile * self.tile, y // self.tile * self.tile)

        kept = [l for l in self._lines
                if tile_of(l[1] + l[3] // 2, l[2] + l[4] // 2) not in dirty_set]
        # adjacent dirty tiles merge into one crop — text straddling a
        # tile edge would otherwise be re-recognized as two halves
        clusters = _tile_clusters({(tx // self.tile, ty // self.tile)
                                   for tx, ty in dirty})
        for tx0, ty0, tx1, ty1 in clusters:
            px0, py0 = tx0 * self.tile, ty0 * self.tile
            px1, py1 = min((tx1 + 1) * self.tile, w), min((ty1 + 1) * self.tile, h)
            crop = img.crop((px0, py0, px1, py1))
            for text, x, y, lw, lh, conf in ocr_lines(crop):
                kept.append((text, x + px0, y + py0, lw, lh, conf))
        self._lines = kept
        self._prev_gray = gray
        return list(self._lines)


def _tile_clusters(tiles):
    """Group tile coordinates into 4-connected clusters, returned as
    inclusive (tx0, ty0, tx1, ty1) bounding boxes."""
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


# ---- contours -----------------------------------------------------------

def segment(img, *, min_area=600, min_side=12, max_fraction=0.25):
    """Split a screenshot into candidate operable rectangles.

    Edge detection -> contours -> bounding boxes, filtered by size and
    aspect, with nested boxes merged into their parent. Coarse by
    nature: use it to enumerate candidates, not to identify them.
    """
    import cv2

    cv = to_cv(img)
    h_img, w_img = cv.shape[:2]
    gray = cv2.cvtColor(cv, cv2.COLOR_BGR2GRAY)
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


# ---- template matching --------------------------------------------------

def match_template(img, template, *, threshold=0.8, scales=(1.0, 0.9, 1.1, 0.8, 1.2)):
    """Locate *template* (PIL or path) inside *img*, searching a few
    scales to survive DPI differences. Returns the best Target above
    *threshold* or None."""
    import cv2

    if not isinstance(template, Image.Image):
        template = Image.open(template)
    big = to_cv(img)
    tpl = to_cv(template)
    th, tw = tpl.shape[:2]

    best, best_score = None, threshold
    for s in scales:
        resized = cv2.resize(tpl, (max(2, int(tw * s)), max(2, int(th * s))))
        if resized.shape[0] >= big.shape[0] or resized.shape[1] >= big.shape[1]:
            continue
        res = cv2.matchTemplate(big, resized, cv2.TM_CCOEFF_NORMED)
        _, maxv, _, maxloc = cv2.minMaxLoc(res)
        if maxv >= best_score:
            best, best_score = Target(maxloc[0], maxloc[1], resized.shape[1],
                                      resized.shape[0], score=round(maxv, 3),
                                      kind="template", source="template"), maxv
    return best
