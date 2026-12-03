"""OmniParser icon_detect inference worker.

Lives outside the main interpreter and is launched with the isolated Omni
venv (onnxruntime-directml). Talks line-delimited JSON on stdin/stdout:

    {"op": "info"}                        -> {"providers": [...], "device": "dml"}
    {"op": "detect", "image": "<b64 png>",
     "conf": 0.3, "iou": 0.5}             -> {"targets": [{"x","y","w","h","score"}]}
    {"op": "detect_shm", "shm_name": "...", "shape": [h, w, 3],
     "conf": 0.3, "iou": 0.5}             -> {"targets": [...]}
    {"op": "caption", "image": "<b64 png>",
     "boxes": [[x,y,w,h], ...]}           -> {"captions": ["...", ...]}
    {"op": "exit"}                        -> exits

Model root resolution: ``HUMANOPS_OMNI_HOME`` if set, else ``<repo>/omni_env``
when it contains the exported model, else this file's directory. A single
model load; every detect reuses the session. First DML call compiles shaders
(slow); later calls are the real number.
"""

import base64
import io
import json
import os
from pathlib import Path
import sys

# everything this worker needs lives on disk — never reach the network
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import numpy as np
import onnxruntime as ort
from PIL import Image

IMG_SIZE = 640
_WORKER_DIR = Path(__file__).resolve().parent
_PKG_ROOT = _WORKER_DIR.parent


def _model_root():
    env = os.environ.get("HUMANOPS_OMNI_HOME")
    if env:
        return Path(env)
    for root in (_PKG_ROOT / "omni_env", _WORKER_DIR):
        if (root / "models" / "model.onnx").is_file():
            return root
    return _PKG_ROOT / "omni_env"


_ROOT = _model_root()
MODEL = str(_ROOT / "models" / "model.onnx")
FLORENCE_DIR = str(_ROOT / "models" / "icon_caption_florence")


def letterbox(img, size=IMG_SIZE):
    """Resize keeping aspect, pad bottom/right. Returns blob, scale, pads."""
    w, h = img.size
    scale = min(size / w, size / h)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    resized = img.resize((nw, nh), Image.BILINEAR)
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    canvas.paste(resized, (0, 0))
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    return arr.transpose(2, 0, 1)[None], scale, 0.0, 0.0


def nms(boxes, scores, iou_thr):
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        yy1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        xx2 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        yy2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= iou_thr]
    return keep


def detect(session, input_name, img, conf_thr, iou_thr):
    blob, scale, pad_x, pad_y = letterbox(img)
    out = session.run(None, {input_name: blob})[0]  # (1, 4+nc, N)
    out = np.squeeze(out, 0)
    boxes_cxcywh = out[:4, :].T                     # xywh, letterbox px
    class_scores = out[4:, :]

    class_ids = class_scores.argmax(axis=0)
    scores = class_scores.max(axis=0)
    mask = scores >= conf_thr
    if not mask.any():
        return []

    b = boxes_cxcywh[mask]
    scores = scores[mask]
    class_ids = class_ids[mask]
    xyxy = np.concatenate([b[:, :2] - b[:, 2:] / 2, b[:, :2] + b[:, 2:] / 2], axis=1)

    keep = nms(xyxy, scores, iou_thr)
    targets = []
    for i in keep:
        x1, y1, x2, y2 = xyxy[i]
        # back to original image coordinates
        x1, x2 = (x1 - pad_x) / scale, (x2 - pad_x) / scale
        y1, y2 = (y1 - pad_y) / scale, (y2 - pad_y) / scale
        targets.append({"x": int(x1), "y": int(y1),
                        "w": int(x2 - x1), "h": int(y2 - y1),
                        "score": round(float(scores[i]), 3),
                        "class": int(class_ids[i])})
    return targets


def caption_one(model, processor, device, crop, task="<MORE_DETAILED_CAPTION>"):
    """Describe one icon crop with Florence-2."""
    import torch

    inputs = processor(text=task, images=crop, return_tensors="pt")
    if device != "cpu":
        inputs = {k: v.to(device) for k, v in inputs.items()}
    with torch.no_grad():
        gen = model.generate(
            input_ids=inputs["input_ids"],
            pixel_values=inputs["pixel_values"],
            max_new_tokens=48, num_beams=1, do_sample=False)
    return processor.batch_decode(gen, skip_special_tokens=True)[0].strip()


_caption_state = None  # (model, processor, device) — loaded on first use


def _load_caption():
    global _caption_state
    if _caption_state is not None:
        return _caption_state
    import torch
    from transformers import AutoModelForCausalLM, AutoProcessor

    device = "cpu"
    target = None
    try:
        import torch_directml

        target = torch_directml.device()
        device = "dml"
    except Exception:
        try:
            if torch.cuda.is_available():
                target, device = "cuda", "cuda"
        except Exception:
            pass

    model = AutoModelForCausalLM.from_pretrained(
        FLORENCE_DIR, trust_remote_code=True).eval()
    processor = AutoProcessor.from_pretrained(FLORENCE_DIR, trust_remote_code=True)
    if target is not None:
        try:
            model = model.to(target)
        except Exception:
            target, device = None, "cpu"
    _caption_state = [model, processor, device]
    return _caption_state


def caption_batch(img, boxes):
    """Caption each box crop. A DML failure mid-run permanently falls
    back to CPU for the rest of the worker's life — slow but correct."""
    model, processor, device = _load_caption()
    texts = []
    for i, (x, y, w, h) in enumerate(boxes):
        pad = 4
        crop = img.crop((max(0, x - pad), max(0, y - pad),
                         x + w + pad, y + h + pad))
        if min(crop.size) < 8:
            texts.append("")
            continue
        try:
            texts.append(caption_one(model, processor, device, crop))
        except Exception:
            if device == "cpu":
                texts.append("")
                continue
            _caption_state[2] = "cpu"
            model.cpu()
            try:
                texts.append(caption_one(model, processor, "cpu", crop))
            except Exception:
                texts.append("")
    return texts


def main():
    session = ort.InferenceSession(
        MODEL, providers=["DmlExecutionProvider", "CPUExecutionProvider"])
    input_name = session.get_inputs()[0].name

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
            op = req.get("op")
            if op == "info":
                used = session.get_providers()
                json.dump({"providers": used,
                           "device": "dml" if "DmlExecutionProvider" in used else "cpu"},
                          sys.stdout)
            elif op == "detect":
                img = Image.open(io.BytesIO(base64.b64decode(req["image"])))
                conf = float(req.get("conf", 0.3))
                iou = float(req.get("iou", 0.5))
                json.dump({"targets": detect(session, input_name, img, conf, iou)},
                          sys.stdout)
            elif op == "detect_shm":
                from multiprocessing import shared_memory

                shape = tuple(int(v) for v in req["shape"])
                shm = shared_memory.SharedMemory(name=req["shm_name"], create=False)
                # this process only attaches; the creator owns unlink(). Drop the
                # resource-tracker registration so worker exit does not warn.
                try:
                    from multiprocessing import resource_tracker

                    resource_tracker.unregister(shm._name, "shared_memory")
                except Exception:
                    pass
                try:
                    if len(shape) != 3 or shape[2] != 3:
                        raise ValueError(f"expected HxWx3 RGB shape, got {shape}")
                    nbytes = shape[0] * shape[1] * shape[2]
                    if shm.size < nbytes:
                        raise ValueError(
                            f"shared memory too small: {shm.size} < {nbytes}")
                    arr = np.ndarray(shape, dtype=np.uint8, buffer=shm.buf)
                    img = Image.fromarray(arr, "RGB")
                    conf = float(req.get("conf", 0.3))
                    iou = float(req.get("iou", 0.5))
                    json.dump({"targets": detect(session, input_name, img, conf, iou)},
                              sys.stdout)
                finally:
                    shm.close()
            elif op == "caption":
                img = Image.open(io.BytesIO(base64.b64decode(req["image"])))
                boxes = [tuple(b) for b in req.get("boxes", [])]
                json.dump({"captions": caption_batch(img, boxes)}, sys.stdout)
            elif op == "exit":
                break
            else:
                json.dump({"error": f"unknown op {op!r}"}, sys.stdout)
        except Exception as e:  # one bad request must not kill the worker
            json.dump({"error": f"{type(e).__name__}: {e}"}, sys.stdout)
        sys.stdout.write("\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
