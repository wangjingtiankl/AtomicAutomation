"""Bridge to the OmniParser element detector with real request timeouts,
stderr diagnostic ring buffer, pre-resize IPC optimization, and atexit cleanup."""

import atexit
import base64
from collections import deque
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from ._target import Target

_PKG_ROOT = Path(__file__).resolve().parents[1]
_PYTHON = Path(os.environ.get(
    "HUMANOPS_OMNI_PYTHON", _PKG_ROOT / "omni_env" / "Scripts" / "python.exe"))
_WORKER = Path(os.environ.get(
    "HUMANOPS_OMNI_WORKER", _PKG_ROOT / "omni_env" / "worker.py"))


class OmniParser:
    def __init__(self, *, conf=0.3, iou=0.5, max_ipc_dim=1280, default_timeout=60.0):
        self.conf = conf
        self.iou = iou
        self.max_ipc_dim = max_ipc_dim
        self.default_timeout = default_timeout
        self.device = None
        self._proc = None
        self._out_q: queue.Queue = queue.Queue()
        self._stderr_tail: deque = deque(maxlen=40)
        self.detect_seconds = 0.0
        self.caption_seconds = 0.0
        self._captions = {}
        atexit.register(self.close)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _start_readers(self, proc):
        def _read_stdout():
            try:
                for line in proc.stdout:
                    self._out_q.put(line)
            finally:
                self._out_q.put(None)

        def _read_stderr():
            try:
                for line in proc.stderr:
                    self._stderr_tail.append(line.rstrip())
            except Exception:
                pass

        threading.Thread(target=_read_stdout, daemon=True).start()
        threading.Thread(target=_read_stderr, daemon=True).start()

    def available(self):
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not (_PYTHON.exists() and _WORKER.exists()):
            return False
        try:
            self._out_q = queue.Queue()
            self._stderr_tail.clear()
            self._proc = subprocess.Popen(
                [str(_PYTHON), "-X", "utf8", str(_WORKER)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                cwd=str(_PKG_ROOT))
            self._start_readers(self._proc)
            info = self._request({"op": "info"}, timeout=180)
            self.device = info.get("device")
            return True
        except Exception:
            self.close()
            return False

    def _request(self, payload, timeout=None):
        proc = self._proc
        if proc is None or proc.poll() is not None:
            raise RuntimeError("omni worker not running")
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
        wait_s = self.default_timeout if timeout is None else timeout
        try:
            line = self._out_q.get(timeout=wait_s)
        except queue.Empty:
            tail = "\n".join(self._stderr_tail)
            self.close()
            raise TimeoutError(f"omni worker timed out after {wait_s}s\n{tail}")
        if line is None:
            tail = "\n".join(self._stderr_tail)
            self.close()
            raise RuntimeError(f"omni worker died\n{tail}")
        resp = json.loads(line)
        if "error" in resp:
            raise RuntimeError(f"omni worker: {resp['error']}")
        return resp

    def close(self):
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.stdin.write(json.dumps({"op": "exit"}) + "\n")
                    proc.stdin.flush()
                    proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _encode_image(self, img):
        w, h = img.size
        scale = 1.0
        if self.max_ipc_dim and max(w, h) > self.max_ipc_dim:
            scale = self.max_ipc_dim / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        return base64.b64encode(buf.getvalue()).decode("ascii"), scale

    def detect(self, img, *, conf=None, iou=None):
        if not self.available():
            raise RuntimeError("omni worker unavailable")
        b64, scale = self._encode_image(img)
        t0 = time.monotonic()
        resp = self._request({
            "op": "detect",
            "image": b64,
            "conf": conf or self.conf,
            "iou": iou or self.iou,
        })
        self.detect_seconds = time.monotonic() - t0
        inv = 1.0 / scale
        return [
            Target(
                int(round(t["x"] * inv)), int(round(t["y"] * inv)),
                int(round(t["w"] * inv)), int(round(t["h"] * inv)),
                score=t["score"], kind="interactive", label="", source="omni",
            )
            for t in resp["targets"]
        ]

    def caption(self, img, targets, *, use_cache=True):
        if not self.available():
            raise RuntimeError("omni worker unavailable")
        pending = [t for t in targets
                   if not use_cache or (t.x, t.y, t.w, t.h) not in self._captions]
        if pending:
            b64, scale = self._encode_image(img)
            t0 = time.monotonic()
            resp = self._request({
                "op": "caption",
                "image": b64,
                "boxes": [[int(t.x * scale), int(t.y * scale),
                           int(t.w * scale), int(t.h * scale)] for t in pending],
            }, timeout=max(self.default_timeout, 120.0))
            self.caption_seconds += time.monotonic() - t0
            for t, text in zip(pending, resp.get("captions", [])):
                self._captions[(t.x, t.y, t.w, t.h)] = text
        for t in targets:
            t.label = self._captions.get((t.x, t.y, t.w, t.h), "")
        return targets
