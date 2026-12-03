"""Locator layer: pluggable Finder registry, single-frame reuse, parallel
multi-engine locate_all, safe closed-loop act_and_verify, and Agent ScreenMap."""

from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import logging
import time
from typing import Protocol, runtime_checkable
import numpy as np

from . import layout as _layout, uia_bridge, vision
from ._target import Target
from ._win32 import virtual_screen_rect
from .wait import human_wait_for

__all__ = [
    "Target", "Frame", "ActionResult", "ScreenMap", "Finder",
    "Locator", "locate", "locate_until", "act_and_verify", "debug_png",
]

_log = logging.getLogger("humanops.locate")
_BROWSER_HINTS = ("chrome", "edge", "firefox", "browser", "浏览器", "chromium")


@runtime_checkable
class Finder(Protocol):
    """Pluggable element finder strategy for ``Locator.register_finder``."""

    name: str

    def find(self, query: str, frame: "Frame", locator: "Locator", **kwargs) -> Target | None: ...


@dataclass
class Frame:
    """Single captured frame reused across OCR, verify, template & OmniParser."""
    img: object
    region: tuple | None
    timestamp: float = field(default_factory=time.monotonic)

    @property
    def origin(self):
        return (self.region[0], self.region[1]) if self.region else (0, 0)


@dataclass
class ActionResult:
    """Structured outcome of a closed-loop act_and_verify() call."""
    ok: bool
    changed: bool
    pixel_diff: float
    attempts: int
    target: Target | None = None
    detail: str = ""


@dataclass
class ScreenMap:
    """Agent/MCP-ready Set-of-Mark representation fusing targets and layout."""
    size: tuple[int, int]
    elements: list[Target]
    layout: dict | None = None

    def to_dict(self):
        return {
            "size": list(self.size),
            "elements": [
                {"id": i, **t.to_dict()} for i, t in enumerate(self.elements)
            ],
            "layout": self.layout,
        }

    def to_compact_prompt(self, max_elements=60):
        lines = [f"Screen {self.size[0]}x{self.size[1]} ({len(self.elements)} elements):"]
        for i, t in enumerate(self.elements[:max_elements]):
            cx, cy = t.center
            lbl = t.label.replace("\n", " ")[:48]
            lines.append(f"[{i}] {t.kind} ({cx},{cy}) {t.w}x{t.h} [{t.source}] {lbl!r}")
        return "\n".join(lines)


class Locator:
    def __init__(self, *, window_title=None, region=None, cache_ttl=2.0,
                 max_cache=256):
        self.window_title = window_title
        self.region = region
        self.cache_ttl = cache_ttl
        self._max_cache = max_cache
        self._cache: OrderedDict = OrderedDict()
        self._ocr_cache = vision.CachedOCR()
        self._uia_budget = 3.0
        self._hint_shown = False
        self._omni = None
        self._custom_finders: list[tuple[int, Finder]] = []
        self._stats = {"calls": 0, "hits": Counter(), "miss": 0, "seconds": 0.0}

    def register_finder(self, finder: Finder, *, priority: int = 50):
        """Register a custom ``Finder`` strategy (lower priority runs earlier;
        built-in UIA=10, OCR=20, OmniCaption=30, Template=40)."""
        self._custom_finders.append((int(priority), finder))
        self._custom_finders.sort(key=lambda item: item[0])

    @property
    def omni(self):
        if self._omni is None:
            from .omni_bridge import OmniParser

            omni = OmniParser()
            if omni.available():
                self._omni = omni
        return self._omni

    @property
    def stats(self):
        s = dict(self._stats)
        s["hits"] = dict(self._stats["hits"])
        return s

    def _cache_put(self, key, target):
        self._cache[key] = (target, time.monotonic())
        self._cache.move_to_end(key)
        while len(self._cache) > self._max_cache:
            self._cache.popitem(last=False)

    def _capture_frame(self):
        region = self._capture_region()
        if region is None and self.window_title:
            return None
        return Frame(img=vision.screenshot(region), region=region)

    def locate(self, query, *, anchor=None, dx=0, dy=0,
               use_uia=True, use_ocr=True, use_template=None, use_omni=False,
               use_omni_caption=False):
        key = (query, anchor, dx, dy)
        t0 = time.monotonic()
        self._stats["calls"] += 1
        try:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[1] < self.cache_ttl:
                self._stats["hits"][hit[0].source] += 1
                return hit[0]

            frame = None

            def _ensure_frame():
                nonlocal frame
                if frame is None:
                    frame = self._capture_frame()
                return frame

            target = None
            # Run custom finders with priority < 10 before built-ins
            for prio, finder in self._custom_finders:
                if prio >= 10:
                    break
                f = _ensure_frame()
                if f is not None:
                    target = finder.find(query, f, self, anchor=anchor, dx=dx, dy=dy)
                    if target is not None:
                        break

            if target is None and use_uia and uia_bridge.available():
                target = self._uia_find(query)
            if target is None and use_ocr:
                f = _ensure_frame()
                if f is not None:
                    target = self._ocr_find(query, f, anchor=anchor, dx=dx, dy=dy)
            if target is None and use_omni_caption:
                f = _ensure_frame()
                if f is not None:
                    target = self._omni_caption_find(query, f)
            if target is not None and use_omni:
                f = _ensure_frame()
                if f is not None:
                    target = self._omni_confirm(target, f)
            if target is None and use_template:
                f = _ensure_frame()
                if f is not None:
                    target = vision.match_template(f.img, use_template)
                    if target:
                        ox, oy = f.origin
                        target = target.offset(ox, oy)

            # Run custom fallback finders (priority >= 10)
            if target is None:
                for prio, finder in self._custom_finders:
                    if prio < 10:
                        continue
                    f = _ensure_frame()
                    if f is not None:
                        target = finder.find(query, f, self, anchor=anchor, dx=dx, dy=dy)
                        if target is not None:
                            break

            if target:
                self._cache_put(key, target)
                self._stats["hits"][target.source] += 1
            else:
                self._stats["miss"] += 1
            return target
        finally:
            self._stats["seconds"] += time.monotonic() - t0

    def locate_all(self, *, include_contours=None, include_omni=True,
                   caption=False, frame=None, parallel=True):
        if frame is None:
            frame = self._capture_frame()
        if frame is None:
            return []
        ox, oy = frame.origin

        def _run_uia():
            return list(uia_bridge.dump(self.window_title)) if uia_bridge.available() else []

        def _run_omni():
            if not (include_omni and self.omni):
                return (False, [])
            try:
                omni_targets = self.omni.detect(frame.img)
                if caption:
                    omni_targets = self.omni.caption(frame.img, omni_targets)
                return (True, [t.offset(ox, oy) for t in omni_targets])
            except Exception as exc:
                _log.warning("OmniParser failed, falling back to contours: %s", exc)
                return (False, [])

        def _run_ocr():
            return self._ocr_cache.ocr(frame.img)

        if parallel:
            with ThreadPoolExecutor(max_workers=3) as pool:
                f_uia = pool.submit(_run_uia)
                f_omni = pool.submit(_run_omni)
                f_ocr = pool.submit(_run_ocr)
                found = f_uia.result()
                omni_covered, omni_hits = f_omni.result()
                ocr_res = f_ocr.result()
        else:
            found = _run_uia()
            omni_covered, omni_hits = _run_omni()
            ocr_res = _run_ocr()

        found.extend(omni_hits)
        if include_contours is None:
            include_contours = not omni_covered

        for text, x, y, w, h, conf in ocr_res:
            t = Target(x + ox, y + oy, w, h, score=float(conf), kind="text",
                       label=text, source="ocr")
            if not any(k.contains(t, fraction=0.5) for k in found):
                found.append(t)
        if include_contours:
            for t in vision.segment(frame.img):
                t = t.offset(ox, oy)
                if not any(k.contains(t, fraction=0.5) for k in found):
                    found.append(t)
        return found

    def screen_map(self, *, include_layout=True, include_omni=True, caption=False):
        """Capture one frame and build a unified Agent/MCP ScreenMap."""
        frame = self._capture_frame()
        if frame is None:
            return ScreenMap(size=(0, 0), elements=[], layout=None)
        elements = self.locate_all(include_omni=include_omni, caption=caption, frame=frame)
        doc = None
        if include_layout:
            lines = self._ocr_cache.ocr(frame.img)
            doc = _layout.parse(frame.img, ocr_lines_override=lines).to_dict()
        return ScreenMap(size=frame.img.size, elements=elements, layout=doc)

    def _omni_caption_find(self, query, frame):
        if not self.omni:
            return None
        targets = self.omni.detect(frame.img)
        if not targets:
            return None
        targets = self.omni.caption(frame.img, targets)
        ox, oy = frame.origin
        best = None
        for t in targets:
            if not t.label:
                continue
            cands = vision.candidates_from_lines(
                [(t.label, 0, 0, t.w, t.h, 1.0)], query)
            if cands and (best is None or cands[0].score > best.score):
                best = cands[0].offset(t.x, t.y)
                best.kind, best.source, best.label = "interactive", "omni", t.label
        return best.offset(ox, oy) if best is not None else None

    def _omni_confirm(self, target, frame):
        try:
            ox, oy = frame.origin
            cx, cy = target.center
            for t in self.omni.detect(frame.img):
                b = t.offset(ox, oy)
                if b.x <= cx <= b.x + b.w and b.y <= cy <= b.y + b.h:
                    target.score = round(min(1.0, target.score + 0.2), 3)
                    break
        except Exception as exc:
            _log.debug("OmniParser confirm skipped: %s", exc)
        return target

    def locate_until(self, query, *, timeout=20, fidget_after=5.0, **kw):
        result = {}

        def pred():
            target = self.locate(query, **kw)
            if target:
                result["target"] = target
                return True
            return False

        human_wait_for(pred, max_seconds=timeout, fidget_after=fidget_after)
        return result["target"]

    def _uia_find(self, query):
        t0 = time.monotonic()
        try:
            hit = uia_bridge.find(query, self.window_title,
                                  time_budget=self._uia_budget)
        except Exception as exc:
            _log.debug("UIA find error: %s", exc)
            hit = None
        took = time.monotonic() - t0

        if hit is None and took >= self._uia_budget * 0.9:
            self._uia_budget = min(12.0, self._uia_budget * 1.6)
        elif hit is not None and took < 0.5:
            self._uia_budget = max(2.0, self._uia_budget * 0.8)

        if hit is None and not self._hint_shown and self._looks_like_browser():
            self._hint_shown = True
            _log.info(
                "Browser window UIA returned no hit; consider launching with "
                "--force-renderer-accessibility or relying on OCR."
            )

        if hit is None or self._verify_hit(hit, query):
            return hit
        return None

    def _looks_like_browser(self):
        title = (self.window_title or "").lower()
        return any(h in title for h in _BROWSER_HINTS)

    def _ocr_find(self, query, frame, *, anchor, dx, dy):
        lines = self._ocr_cache.ocr(frame.img)
        candidates = vision.candidates_from_lines(lines, query)
        ox, oy = frame.origin
        for t in candidates:
            if anchor is None:
                return t.offset(ox, oy)
            return vision._anchor_neighbour(t, anchor, dx, dy).offset(ox, oy)
        return None

    def _verify_hit(self, target, query):
        try:
            vx, vy, vw, vh = virtual_screen_rect()
            pad = max(8, target.h // 2)
            l = max(vx, target.x - pad)
            t_ = max(vy, target.y - pad)
            r = min(vx + vw, target.x + target.w + pad)
            b = min(vy + vh, target.y + target.h + pad)
            if r <= l or b <= t_:
                return False
            img = vision.screenshot((l, t_, r, b))
            return bool(vision.candidates_from_lines(vision.ocr_lines(img), query))
        except ImportError:
            return True
        except Exception as exc:
            _log.warning("verify_hit failed for %r: %s", query, exc)
            return False

    def _capture_region(self):
        if self.region or not self.window_title:
            return self.region
        try:
            rect = uia_bridge.find_window(self.window_title).BoundingRectangle
            return (int(rect.left), int(rect.top),
                    int(rect.right), int(rect.bottom))
        except Exception:
            return None


def act_and_verify(target, action_fn, *, settle=0.25, pixel_threshold=2.0,
                   retries=0, pad=24, verify_region=None, expect=None):
    """Closed-loop execution primitive.

    Defaults to ``retries=0`` so non-idempotent clicks (e.g. form submit) are
    never blindly repeated when visual feedback occurs outside the target box.
    Pass ``verify_region=(l, t, r, b)`` to monitor a wider or separate region.
    """
    if verify_region is not None:
        box = tuple(int(v) for v in verify_region)
    else:
        vx, vy, vw, vh = virtual_screen_rect()
        l = max(vx, target.x - pad)
        t_ = max(vy, target.y - pad)
        r = min(vx + vw, target.x + target.w + pad)
        b = min(vy + vh, target.y + target.h + pad)
        box = (l, t_, r, b)

    last_diff = 0.0
    for attempt in range(1, retries + 2):
        before = np.asarray(vision.screenshot(box), dtype=np.int16)
        action_fn(target)
        time.sleep(settle)
        after = np.asarray(vision.screenshot(box), dtype=np.int16)
        last_diff = float(np.abs(after - before).mean()) if before.shape == after.shape else 255.0
        if expect is not None:
            if expect():
                return ActionResult(True, last_diff >= pixel_threshold, last_diff,
                                    attempt, target=target, detail="predicate satisfied")
        elif last_diff >= pixel_threshold:
            return ActionResult(True, True, last_diff, attempt,
                                target=target, detail="local visual state changed")
    return ActionResult(False, False, last_diff, retries + 1,
                        target=target, detail="no observable state change")


_default = Locator()


def locate(query, **kw):
    return _default.locate(query, **kw)


def locate_until(query, **kw):
    return _default.locate_until(query, **kw)


def debug_png(targets, out_png, *, region=None):
    from PIL import ImageDraw

    img = vision.screenshot(region)
    ox, oy = (region[0], region[1]) if region else (0, 0)
    draw = ImageDraw.Draw(img)
    for i, t in enumerate(targets):
        box = (t.x - ox, t.y - oy, t.x - ox + t.w, t.y - oy + t.h)
        color = {"uia": "#2060ff", "text": "#20a020"}.get(t.source, "#c06020")
        draw.rectangle(box, outline=color, width=2)
        draw.text((box[0] + 2, box[1] + 2), f"{i}:{t.kind}", fill=color)
    img.save(out_png)
    return out_png
