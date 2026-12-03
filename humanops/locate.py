"""Locator layer: where to act.

A chain of finders, most-reliable first, all returning the same
Target:

    1. UIA accessibility tree (semantic, exact, passive)
    2. OCR text labels (local RapidOCR via a tile-diffing cache;
       anchor= finds the field beside the label — "用户名:" is not
       clickable, the field to its right is)
    3. template matching (known appearance)
    4. contour segmentation (coarse candidate enumeration)

OCR hits are fuzzy (rapidfuzz, tolerates 登录→登隶 misreads); UIA hits
are self-verified with a tiny crop OCR before being returned, so a
stale tree can't send the cursor to a ghost. Misses fall through to
the action layer's human_find sweep. Screen capture is region-scoped,
processing is all-local, nothing is persisted unless debug_png is
called explicitly.
"""

import sys
import time
from collections import Counter

from . import _target, uia_bridge, vision
from ._target import Target
from .wait import human_wait_for

__all__ = ["Target", "Locator", "locate", "locate_until", "debug_png"]

_BROWSER_HINTS = ("chrome", "edge", "firefox", "browser", "浏览器", "chromium")


class Locator:
    def __init__(self, *, window_title=None, region=None, cache_ttl=2.0):
        self.window_title = window_title
        self.region = region              # (l, t, r, b) or None = whole screen
        self.cache_ttl = cache_ttl
        self._cache = {}                  # query -> (Target, timestamp)
        self._ocr_cache = vision.CachedOCR()
        self._uia_budget = 3.0            # seconds, adapts per window
        self._hint_shown = False
        self._omni = None                 # OmniParser, spawned on first use
        self.stats = {"calls": 0, "hits": Counter(), "miss": 0, "seconds": 0.0}

    @property
    def omni(self):
        """OmniParser detector, spawned lazily; None when unavailable."""
        if self._omni is None:
            from .omni_bridge import OmniParser

            omni = OmniParser()
            if omni.available():
                self._omni = omni
        return self._omni

    def stats(self):
        """Usage counters: hit rate per finder — run real flows for a
        few days and let the data pick engine priorities."""
        s = dict(self.stats)
        s["hits"] = dict(self.stats["hits"])
        return s

    # -- main entry -------------------------------------------------------

    def locate(self, query, *, anchor=None, dx=0, dy=0,
               use_uia=True, use_ocr=True, use_template=None, use_omni=False,
               use_omni_caption=False):
        """Find *query* by label. Returns a Target or None.

        use_template: path to a template image — checked after OCR.
        use_omni: run the OmniParser detector as a *confirmer* — when a
        UIA/OCR hit sits inside an OmniParser interactive-element box,
        its confidence is upgraded. OmniParser cannot read the query,
        so it never originates a locate() hit on its own.
        use_omni_caption: the exception that proves that rule — icon
        hits get Florence-2 captions, fuzzy-matched against *query*, so
        pure-icon controls ("保存" toolbar button) become findable.
        Heavy (seconds, 1GB model on first use) — off by default.
        anchor/dx/dy only affect the OCR branch (see vision.find_text).
        """
        key = (query, anchor, dx, dy)
        t0 = time.monotonic()
        self.stats["calls"] += 1
        try:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[1] < self.cache_ttl:
                self.stats["hits"][hit[0].source] += 1
                return hit[0]

            target = None
            if use_uia and uia_bridge.available():
                target = self._uia_find(query)
            if target is None and use_ocr:
                target = self._ocr_find(query, anchor=anchor, dx=dx, dy=dy)
            if target is None and use_omni_caption:
                target = self._omni_caption_find(query)
            if target is not None and use_omni:
                target = self._omni_confirm(target)
            if target is None and use_template:
                img = self._screen_capture()
                if img is not None:
                    target = vision.match_template(img, use_template)
                    if target:
                        target = self._to_screen(target)
            if target:
                self._cache[key] = (target, time.monotonic())
                self.stats["hits"][target.source] += 1
            else:
                self.stats["miss"] += 1
            return target
        finally:
            self.stats["seconds"] += time.monotonic() - t0

    def locate_all(self, *, include_contours=None, include_omni=True,
                   caption=False):
        """Everything findable right now: UIA controls, OmniParser
        interactive elements, OCR labels, and (optionally) uncovered
        contour regions — a coarse page map.

        caption=True additionally runs the (heavy, optional) Florence-2
        captioner over OmniParser hits so icon buttons carry a text
        label; captions are cached per element position. OmniParser
        runs first; if it is unavailable the contour segmenter covers
        its slot (and captioning is skipped along with it)."""
        region = self._capture_region()
        if region is None and self.window_title:
            return []          # window gone/unresolvable — never widen
        found = list(uia_bridge.dump(self.window_title)) if uia_bridge.available() else []
        img = vision.screenshot(region)
        ox, oy = (region[0], region[1]) if region else (0, 0)

        omni_covered = False
        if include_omni and self.omni:
            try:
                omni_targets = self.omni.detect(img)
                if caption:
                    omni_targets = self.omni.caption(img, omni_targets)
                for t in omni_targets:
                    found.append(t.offset(ox, oy))
                omni_covered = True
            except Exception:
                omni_covered = False  # worker hiccup — contours take over
        if include_contours is None:
            include_contours = not omni_covered

        for text, x, y, w, h, conf in self._ocr_cache.ocr(img):
            t = Target(x + ox, y + oy, w, h, score=float(conf), kind="text",
                       label=text, source="ocr")
            if not any(k.contains(t, fraction=0.5) for k in found):
                found.append(t)
        if include_contours:
            for t in vision.segment(img):
                t = t.offset(ox, oy)
                if not any(k.contains(t, fraction=0.5) for k in found):
                    found.append(t)
        return found

    def _omni_caption_find(self, query):
        """Last-resort branch for icon-only controls: detect, caption,
        fuzzy-match the query against captions. Heavy (seconds) — off
        by default, opt in with use_omni_caption=True."""
        if not self.omni:
            return None
        img = self._screen_capture()
        if img is None:
            return None
        region = self._capture_region()
        targets = self.omni.detect(img)
        if not targets:
            return None
        targets = self.omni.caption(img, targets)
        ox, oy = (region[0], region[1]) if region else (0, 0)
        best = None
        for t in targets:
            if not t.label:
                continue
            cands = vision.candidates_from_lines(
                [(t.label, 0, 0, t.w, t.h, 1.0)], query)
            if cands and (best is None or cands[0].score > best.score):
                best = cands[0].offset(t.x, t.y)
                best.kind, best.source, best.label = "interactive", "omni", t.label
        if best is None:
            return None
        return best.offset(ox, oy)

    def _omni_confirm(self, target):
        """Cross-check a text match against OmniParser's interactive-
        element boxes: the hit center sitting inside one upgrades its
        score. Failure or disagreement downgrades nothing — the text
        evidence stands on its own."""
        try:
            region = self._capture_region()
            if region is None and self.window_title:
                return target
            img = vision.screenshot(region)
            ox, oy = (region[0], region[1]) if region else (0, 0)
            cx, cy = target.center
            for t in self.omni.detect(img):
                b = t.offset(ox, oy)
                if b.x <= cx <= b.x + b.w and b.y <= cy <= b.y + b.h:
                    target.score = round(min(1.0, target.score + 0.2), 3)
                    break
        except Exception:
            pass
        return target

    def locate_until(self, query, *, timeout=20, fidget_after=5.0, **kw):
        """Wait with human patience until *query* is findable, then
        return its Target. Raises TimeoutError otherwise. Repeated
        polls are cheap: UIA早退出 + OCR tile-diff cache."""
        result = {}

        def pred():
            target = self.locate(query, **kw)
            if target:
                result["target"] = target
                return True
            return False

        human_wait_for(pred, max_seconds=timeout, fidget_after=fidget_after)
        return result["target"]

    # -- finder branches ----------------------------------------------------

    def _uia_find(self, query):
        t0 = time.monotonic()
        try:
            hit = uia_bridge.find(query, self.window_title,
                                  time_budget=self._uia_budget)
        except Exception:
            hit = None
        took = time.monotonic() - t0

        # adapt the walk budget to this window's tree size
        if hit is None and took >= self._uia_budget * 0.9:
            self._uia_budget = min(12.0, self._uia_budget * 1.6)
        elif hit is not None and took < 0.5:
            self._uia_budget = max(2.0, self._uia_budget * 0.8)

        if hit is None and not self._hint_shown and self._looks_like_browser():
            self._hint_shown = True
            print("[humanops] 浏览器窗口 UIA 无结果——Chromium 可能未暴露页面元素。"
                  "用 --force-renderer-accessibility 启动浏览器后重试，"
                  "或依赖 OCR 分支。",
                  file=sys.stderr, flush=True)

        if hit is None or self._verify_hit(hit, query):
            return hit
        return None  # stale tree sent us to a ghost; let OCR take over

    def _looks_like_browser(self):
        title = (self.window_title or "").lower()
        return any(h in title for h in _BROWSER_HINTS)

    def _ocr_find(self, query, *, anchor, dx, dy):
        img = self._screen_capture()
        if img is None:
            return None
        lines = self._ocr_cache.ocr(img)
        candidates = vision.candidates_from_lines(lines, query)
        for t in candidates:
            if anchor is None:
                # fresh from this very frame — no verification needed
                return self._to_screen(t)
            hit = vision._anchor_neighbour(t, anchor, dx, dy)
            if self._verify_hit(hit, query):  # the offset landing spot was
                return self._to_screen(hit)   # never text-matched; check it
        return None

    def _verify_hit(self, target, query):
        """Cheap self-check: crop the hit's rect and confirm the query's
        text is really there. Kills stale-UIA ghosts before a click.
        Uses plain ocr_lines — must NOT touch the tile-diff cache,
        whose state is keyed to the full frame's size."""
        try:
            pad = max(8, target.h // 2)
            l, t_ = max(0, target.x - pad), max(0, target.y - pad)
            img = vision.screenshot((l, t_,
                                     target.x + target.w + pad,
                                     target.y + target.h + pad))
            return bool(vision.candidates_from_lines(
                vision.ocr_lines(img), query))
        except Exception:
            return True  # verification unavailable — trust the finder

    def _capture_region(self):
        """Region to screenshot: explicit region, else the matched
        window's rect — OCR/contour cost scales with captured area.
        The rect comes from a *window caption* match, not from hunting
        the desktop for a control named like the title (slow, and the
        3s budget can expire before the right root is even reached)."""
        if self.region or not self.window_title:
            return self.region          # None = whole screen, by design
        try:
            rect = uia_bridge.find_window(self.window_title).BoundingRectangle
            return (int(rect.left), int(rect.top),
                    int(rect.right), int(rect.bottom))
        except Exception:
            return None

    def _screen_capture(self):
        """Screenshot of the capture region — or None when a window-
        scoped locator cannot resolve its window. It must NOT silently
        widen to the whole screen: the next "hit" would be some other
        application's pixels and the click would land there (seen live:
        a window-title lookup timeout made the locator match a word in
        the user's own terminal)."""
        region = self._capture_region()
        if region is None and self.window_title:
            return None
        return vision.screenshot(region)

    def _to_screen(self, t):
        region = self._capture_region()
        return t.offset(region[0], region[1]) if region else t


_default = Locator()


def locate(query, **kw):
    """Convenience: locate on the whole screen with the shared Locator."""
    return _default.locate(query, **kw)


def locate_until(query, **kw):
    return _default.locate_until(query, **kw)


def debug_png(targets, out_png, *, region=None):
    """QA view: screenshot with every Target boxed and numbered. Only
    writes a file when you call this — nothing persists by default."""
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
