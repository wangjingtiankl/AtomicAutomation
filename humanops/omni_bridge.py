"""Bridge to the OmniParser element detector.

Runs the isolated venv worker (onnxruntime-directml on the GPU where
available, CPU fallback) as a persistent subprocess, keeping the heavy
model stack out of the main environment. Device is probed at startup:
cuda -> dml -> cpu, per availability.

Detection yields boxes for *interactive* UI elements — including
icon-only controls that OCR can never see. No labels: pair hits with
OCR/UIA for semantics, or accept them as blind-clickable regions.
"""

import base64
import io
import json
import os
import subprocess
import time
from pathlib import Path

from ._target import Target

_PKG_ROOT = Path(__file__).resolve().parents[1]
_PYTHON = Path(os.environ.get(
    "HUMANOPS_OMNI_PYTHON", _PKG_ROOT / "omni_env" / "Scripts" / "python.exe"))
_WORKER = Path(os.environ.get(
    "HUMANOPS_OMNI_WORKER", _PKG_ROOT / "omni_env" / "worker.py"))


class OmniParser:
    def __init__(self, *, conf=0.3, iou=0.5):
        self.conf = conf
        self.iou = iou
        self.device = None
        self._proc = None
        self.detect_seconds = 0.0
        self.caption_seconds = 0.0
        self._captions = {}   # (x, y, w, h) -> description; UI static = reuse

    # -- process ----------------------------------------------------------

    def available(self):
        if self._proc is not None:
            return True
        if not (_PYTHON.exists() and _WORKER.exists()):
            return False
        try:
            self._proc = subprocess.Popen(
                [str(_PYTHON), "-X", "utf8", str(_WORKER)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                cwd=str(_PKG_ROOT))
            info = self._request({"op": "info"}, timeout=180)
            self.device = info.get("device")
            return True
        except Exception:
            self._proc = None
            return False

    def _request(self, payload, timeout=None):
        proc = self._proc
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
        # model load + first DML shader compile can take a while; after
        # that the worker answers in well under a second — a real
        # timeout needs a reader thread, so callers pass timeout only
        # for informational ops where blocking forever is the alternative
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("omni worker died")
        resp = json.loads(line)
        if "error" in resp:
            raise RuntimeError(f"omni worker: {resp['error']}")
        return resp

    def close(self):
        if self._proc is not None:
            try:
                self._request({"op": "exit"})
                self._proc.wait(timeout=5)
            except Exception:
                self._proc.kill()
            self._proc = None

    # -- inference ----------------------------------------------------------

    def detect(self, img, *, conf=None, iou=None):
        """Detect interactive elements in a PIL image -> [Target].

        Coordinates are relative to the image; caller offsets by the
        capture region. Raises on worker errors so the caller can fall
        back to the contour segmenter.
        """
        if not self.available():
            raise RuntimeError("omni worker unavailable")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        t0 = time.monotonic()
        resp = self._request({"op": "detect",
                              "image": base64.b64encode(buf.getvalue()).decode(),
                              "conf": conf or self.conf,
                              "iou": iou or self.iou})
        self.detect_seconds = time.monotonic() - t0
        return [Target(t["x"], t["y"], t["w"], t["h"], score=t["score"],
                       kind="interactive", label="", source="omni")
                for t in resp["targets"]]

    def caption(self, img, targets, *, use_cache=True):
        """Describe *targets* with Florence-2 (optional, heavy).

        Returns the same Target list with ``label`` filled from the
        captioner. Per-box results are cached — a static UI pays for
        each icon once. First call in a session also loads the 1GB
        model (slow); that load happens inside the worker so workers
        started for detect-only use stay light.
        """
        if not self.available():
            raise RuntimeError("omni worker unavailable")
        pending = [t for t in targets
                   if not use_cache or (t.x, t.y, t.w, t.h) not in self._captions]
        if pending:
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            t0 = time.monotonic()
            resp = self._request({
                "op": "caption",
                "image": base64.b64encode(buf.getvalue()).decode(),
                "boxes": [[t.x, t.y, t.w, t.h] for t in pending]})
            self.caption_seconds += time.monotonic() - t0
            for t, text in zip(pending, resp.get("captions", [])):
                self._captions[(t.x, t.y, t.w, t.h)] = text
        for t in targets:
            t.label = self._captions.get((t.x, t.y, t.w, t.h), "")
        return targets
