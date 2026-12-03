"""Bridge to the OmniParser element detector with real request timeouts,
stderr diagnostic ring buffer, weakref cleanup, dHash LRU caption cache,
dynamic path resolution, and optional shared-memory IPC."""

import base64
from collections import OrderedDict, deque
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import weakref

import numpy as np

from ._target import Target

_PKG_ROOT = Path(__file__).resolve().parents[1]


def _resolve_paths(allowed_roots=None):
    py = Path(os.environ.get(
        "HUMANOPS_OMNI_PYTHON", _PKG_ROOT / "omni_env" / "Scripts" / "python.exe"
    )).resolve()
    worker = Path(os.environ.get(
        "HUMANOPS_OMNI_WORKER", Path(__file__).with_name("omni_worker.py")
    )).resolve()
    if allowed_roots is not None:
        roots = [Path(r).resolve() for r in allowed_roots]
        for p in (py, worker):
            if not any(str(p).startswith(str(r)) for r in roots):
                raise PermissionError(f"OmniParser path {p} outside allowed_roots")
    return py, worker


def _crop_dhash(img, box):
    """64-bit perceptual difference hash of an icon crop to avoid stale caption
    collisions when UI scrolls and a new icon appears at the same coordinates."""
    x, y, w, h = box
    iw, ih = img.size
    l, t = max(0, int(x)), max(0, int(y))
    r, b = min(iw, int(x + w)), min(ih, int(y + h))
    if r <= l or b <= t:
        return 0
    small = img.crop((l, t, r, b)).convert("L").resize((9, 8))
    arr = np.asarray(small, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    val = 0
    for bit in diff.ravel():
        val = (val << 1) | int(bit)
    return val


def _terminate_proc(proc_ref):
    proc = proc_ref[0]
    proc_ref[0] = None
    if proc is None:
        return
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
    finally:
        # close the pipe ourselves: a TextIOWrapper finalizer flushing after
        # the worker already exited raises OSError(22) as an unraisable.
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass


class OmniParser:
    def __init__(self, *, conf=0.3, iou=0.5, max_ipc_dim=1280,
                 default_timeout=60.0, max_captions=512,
                 allowed_roots=None, use_shm=False):
        self.conf = conf
        self.iou = iou
        self.max_ipc_dim = max_ipc_dim
        self.default_timeout = default_timeout
        self._max_captions = max_captions
        self._allowed_roots = allowed_roots
        self.use_shm = bool(use_shm)
        self.device = None
        self._proc_ref = [None]
        self._out_q: queue.Queue = queue.Queue()
        self._stderr_tail: deque = deque(maxlen=40)
        self.detect_seconds = 0.0
        self.caption_seconds = 0.0
        self._captions: OrderedDict = OrderedDict()
        # weakref.finalize avoids holding a strong ref to self (prevents GC leak)
        self._finalizer = weakref.finalize(self, _terminate_proc, self._proc_ref)

    @property
    def _proc(self):
        return self._proc_ref[0]

    @_proc.setter
    def _proc(self, value):
        self._proc_ref[0] = value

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
        try:
            py, worker = _resolve_paths(self._allowed_roots)
        except PermissionError:
            return False
        if not (py.exists() and worker.exists()):
            return False
        try:
            self._out_q = queue.Queue()
            self._stderr_tail.clear()
            self._proc = subprocess.Popen(
                [str(py), "-X", "utf8", str(worker)],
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
        _terminate_proc(self._proc_ref)

    def _resize_for_ipc(self, img):
        w, h = img.size
        scale = 1.0
        if self.max_ipc_dim and max(w, h) > self.max_ipc_dim:
            scale = self.max_ipc_dim / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        return img, scale

    def _encode_image(self, img):
        img, scale = self._resize_for_ipc(img)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        return base64.b64encode(buf.getvalue()).decode("ascii"), scale

    def _detect_via_shm(self, img, conf, iou):
        from multiprocessing import shared_memory

        resized, scale = self._resize_for_ipc(img)
        arr = np.asarray(resized.convert("RGB"), dtype=np.uint8)
        shm = shared_memory.SharedMemory(create=True, size=arr.nbytes)
        try:
            buf = np.ndarray(arr.shape, dtype=np.uint8, buffer=shm.buf)
            buf[:] = arr
            resp = self._request({
                "op": "detect_shm",
                "shm_name": shm.name,
                "shape": list(arr.shape),
                "conf": conf,
                "iou": iou,
            })
            return resp, scale
        finally:
            shm.close()
            shm.unlink()

    def detect(self, img, *, conf=None, iou=None):
        if not self.available():
            raise RuntimeError("omni worker unavailable")
        c = conf or self.conf
        iu = iou or self.iou
        t0 = time.monotonic()
        resp = None
        scale = 1.0
        if self.use_shm:
            try:
                resp, scale = self._detect_via_shm(img, c, iu)
            except Exception:
                resp = None
        if resp is None:
            b64, scale = self._encode_image(img)
            resp = self._request({
                "op": "detect",
                "image": b64,
                "conf": c,
                "iou": iu,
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

    def _caption_cache_put(self, key, text):
        self._captions[key] = text
        self._captions.move_to_end(key)
        while len(self._captions) > self._max_captions:
            self._captions.popitem(last=False)

    def caption(self, img, targets, *, use_cache=True):
        if not self.available():
            raise RuntimeError("omni worker unavailable")
        keys = [
            (t.x, t.y, t.w, t.h, _crop_dhash(img, (t.x, t.y, t.w, t.h)))
            for t in targets
        ]
        pending = [
            (t, k) for t, k in zip(targets, keys)
            if not use_cache or k not in self._captions
        ]
        if pending:
            b64, scale = self._encode_image(img)
            t0 = time.monotonic()
            resp = self._request({
                "op": "caption",
                "image": b64,
                "boxes": [[int(t.x * scale), int(t.y * scale),
                           int(t.w * scale), int(t.h * scale)] for t, _ in pending],
            }, timeout=max(self.default_timeout, 120.0))
            self.caption_seconds += time.monotonic() - t0
            for (_, k), text in zip(pending, resp.get("captions", [])):
                self._caption_cache_put(k, text)
        for t, k in zip(targets, keys):
            if k in self._captions:
                self._captions.move_to_end(k)
                t.label = self._captions[k]
            else:
                t.label = ""
        return targets
