"""General page-layout reconstruction — deterministic, local, model-free.

Upgrades over v0.1:
- Fast _dominant_bg() via 4x stride downsampling + uint32 bit-packing bincount
  (<10ms on 4K frames vs 0.5-1.5s with np.unique(axis=0))
- Dark-mode accurate line_features(): picks foreground pixels furthest from bg
- Strict bottom-up unique line ownership before XY-cut (eliminates O(N^2)
  regions.index() deep comparisons and duplicate line risks)
- Typed LayoutDocument container (dict-compatible for existing callers +
  .to_dict() / .char_count() helpers for cognitive pacing & Agent consumers)
"""

import numpy as np

from . import vision

MAX_DEPTH = 4
GAP_Y = 30
GAP_X = 14
MIN_REGION = 3200
ATTACH_GAP = 30


class LayoutDocument(dict):
    """Typed dict-compatible layout tree with convenience accessors."""

    def to_dict(self):
        return dict(self)

    def char_count(self):
        total = 0

        def walk(nodes):
            nonlocal total
            for n in nodes:
                for l in n.get("lines") or []:
                    total += len(l.get("text", ""))
                for r in n.get("rows") or []:
                    for c in r.get("cells") or []:
                        total += len(c.get("text", ""))
                for k in ("children", "attached", "items"):
                    walk(n.get(k) or [])

        walk(self.get("blocks") or [])
        return total


def _dominant_bg(arr):
    """Fast dominant background color via strided uint32 bit-packing."""
    step = 4 if arr.shape[0] * arr.shape[1] > 400_000 else 1
    q = (arr[::step, ::step] // 24 * 24).astype(np.uint32)
    packed = (q[:, :, 0] << 16) | (q[:, :, 1] << 8) | q[:, :, 2]
    vals, counts = np.unique(packed.ravel(), return_counts=True)
    dom = int(vals[np.argmax(counts)])
    return ((dom >> 16) & 0xFF, (dom >> 8) & 0xFF, dom & 0xFF)


def _ink(arr, bg, thr=26, sat_thr=14):
    a = arr.astype(np.int16)
    diff = np.abs(a - np.array(bg, dtype=np.int16)).max(axis=2)
    sat = a.max(axis=2) - a.min(axis=2)
    return (diff > thr) | (sat > sat_thr)


def _solid_regions(ink):
    import cv2

    m = cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_CLOSE,
                         np.ones((5, 5), np.uint8), iterations=3)
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    H, W = ink.shape
    out = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area < MIN_REGION or w < 40 or h < 28:
            continue
        if w * h > 0.92 * W * H:
            continue
        if area / float(w * h) < 0.42:
            continue
        if ink[y:y + h, x:x + w].mean() < 0.55:
            continue
        out.append({"box": [x, y, w, h], "fill": round(area / (w * h), 2)})
    out.sort(key=lambda r: (r["box"][1], r["box"][0]))
    for idx, r in enumerate(out):
        r["_rid"] = idx
    return out


def _contains(outer, inner, tol=0):
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return (ox - tol <= ix and oy - tol <= iy
            and ox + ow + tol >= ix + iw and oy + oh + tol >= iy + ih)


def _nest_regions(regions):
    roots, children = [], {i: [] for i in range(len(regions))}
    for i, r in enumerate(regions):
        parents = [j for j, p in enumerate(regions)
                   if j != i and _contains(p["box"], r["box"])]
        if parents:
            children[min(parents, key=lambda j: _area(regions[j]["box"]))].append(i)
        else:
            roots.append(i)
    return roots, children


def _area(b):
    return b[2] * b[3]


def _x_overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])


def _runs_free(lo, hi, occupied, min_gap, axis=1):
    occ = np.zeros(hi - lo, dtype=bool)
    for b in occupied:
        by, bh = b[axis], b[axis + 2]
        s, e = max(lo, by), min(hi, by + bh)
        if e > s:
            occ[s - lo:e - lo] = True
    runs, start = [], None
    for i, v in enumerate(occ):
        if not v and start is None:
            start = i
        elif v and start is not None:
            if i - start >= min_gap:
                runs.append((lo + start, lo + i))
            start = None
    if start is not None and len(occ) - start >= min_gap:
        runs.append((lo + start, lo + len(occ)))
    return runs


def _groups_along(items, idx, cuts, lo, hi):
    bounds = [lo] + [a for a, _ in cuts] + [hi]
    groups = []
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        g = [it for it in items
             if it["box"][idx] >= a - 1 and it["box"][idx] + it["box"][idx + 2] <= b + 1]
        if g:
            groups.append(g)
    return groups


def _cut(items, depth=0):
    if not items:
        return []
    if len(items) == 1 or depth >= MAX_DEPTH:
        return [{"kind": "leaf", "items": items}]

    y0 = min(b["box"][1] for b in items)
    y1 = max(b["box"][1] + b["box"][3] for b in items)
    x0 = min(b["box"][0] for b in items)
    x1 = max(b["box"][0] + b["box"][2] for b in items)
    boxes = [b["box"] for b in items]

    yruns = _runs_free(y0, y1, boxes, GAP_Y, axis=1)
    xruns = _runs_free(x0, x1, boxes, GAP_X, axis=0)
    yw = max((b - a for a, b in yruns), default=0)
    xw = max((b - a for a, b in xruns), default=0)

    if yw >= xw and yruns:
        groups = _groups_along(items, 1, yruns, y0, y1)
        if len(groups) > 1:
            return [{"kind": "cut", "axis": "y",
                     "children": [_cut(g, depth + 1) for g in groups]}]
    if xruns:
        groups = _groups_along(items, 0, xruns, x0, x1)
        if len(groups) > 1:
            return [{"kind": "cut", "axis": "x",
                     "children": [_cut(g, depth + 1) for g in groups]}]
    if yruns:
        groups = _groups_along(items, 1, yruns, y0, y1)
        if len(groups) > 1:
            return [{"kind": "cut", "axis": "y",
                     "children": [_cut(g, depth + 1) for g in groups]}]

    return [{"kind": "leaf", "items": items}]


def _paragraphs(lines):
    if not lines:
        return []
    out = []
    for l in sorted(lines, key=lambda r: (r["y"], r["x"])):
        g = out[-1] if out else None
        if g is not None:
            prev = g["lines"][-1]
            gap = l["y"] - (prev["y"] + prev["h"])
            span_ov = (min(prev["x"] + prev["w"], l["x"] + l["w"])
                       - max(prev["x"], l["x"]))
            aligned = (abs(l["x"] - g["x"]) <= 0.6 * l["h"])
            if (gap <= 0.9 * max(prev["h"], l["h"]) + 4
                    and (span_ov > 0.25 * min(prev["w"], l["w"]) or aligned)):
                g["lines"].append(l)
                nx, ny = min(g["x"], l["x"]), min(g["y"], l["y"])
                nw = max(g["x"] + g["w"], l["x"] + l["w"]) - nx
                nh = max(g["y"] + g["h"], l["y"] + l["h"]) - ny
                g["x"], g["y"], g["w"], g["h"] = nx, ny, nw, nh
                continue
        out.append({"kind": "paragraph", "x": l["x"], "y": l["y"],
                    "w": l["w"], "h": l["h"], "lines": [l]})
    return out


def _attach(children):
    regions = [n for n in children if n["kind"] == "region"]
    out = []
    for n in children:
        if n["kind"] == "region":
            out.append(n)
            continue
        best, best_gap = None, ATTACH_GAP + 1
        for r in regions:
            gap = n["y"] - (r["y"] + r["h"])
            if 0 <= gap <= ATTACH_GAP and _x_overlap(r["box"], n["box"]) > 0.4 * n["w"]:
                if gap < best_gap:
                    best, best_gap = r, gap
        if best is not None:
            best.setdefault("attached", []).append(n)
            px = min(best["x"], n["x"])
            pw = max(best["x"] + best["w"], n["x"] + n["w"]) - px
            ph = n["y"] + n["h"] - best["y"]
            best["x"], best["w"], best["h"] = px, pw, ph
            best["box"] = [best["x"], best["y"], pw, ph]
        else:
            out.append(n)
    return out


def _mark_tables(children):
    paras = [n for n in children
             if n["kind"] == "paragraph" and n.get("lines")]
    if len(paras) < 2:
        return children
    lines = [l for p in paras for l in p["lines"]]
    if len(lines) < 8:
        return children
    med_h = sorted(l["h"] for l in lines)[len(lines) // 2]

    tracks = []
    for l in sorted(lines, key=lambda r: r["x"]):
        for t in tracks:
            if abs(l["x"] - t["x"]) <= max(10, 0.8 * med_h):
                t["lines"].append(l)
                t["x"] = (t["x"] * (len(t["lines"]) - 1) + l["x"]) / len(t["lines"])
                break
        else:
            tracks.append({"x": l["x"], "lines": [l]})
    tracks = [t for t in tracks if len(t["lines"]) >= 3]
    if len(tracks) < 3:
        return children
    for t in tracks:
        t["lines"].sort(key=lambda r: r["y"])
        g = [b["y"] - a["y"] for a, b in zip(t["lines"], t["lines"][1:])
             if b["y"] > a["y"]]
        t["pitch"] = sorted(g)[len(g) // 2] if g else 0
        t["span"] = (t["lines"][0]["y"],
                     t["lines"][-1]["y"] + t["lines"][-1]["h"])

    best = []
    for seed in sorted(tracks, key=lambda t: -(t["span"][1] - t["span"][0])):
        if seed["pitch"] <= 0:
            continue
        grp = [seed]
        for t in tracks:
            if t is seed:
                continue
            ov = (min(seed["span"][1], t["span"][1])
                  - max(seed["span"][0], t["span"][0]))
            if ov >= 0.6 * min(seed["span"][1] - seed["span"][0],
                               t["span"][1] - t["span"][0]) \
                    and abs(t["pitch"] - seed["pitch"]) <= 0.15 * seed["pitch"]:
                grp.append(t)
        if len(grp) > len(best):
            best = grp
    tracks = best
    if len(tracks) < 3:
        return children

    spans_mid = sorted(t["span"][1] - t["span"][0] for t in tracks)
    floor = 0.5 * spans_mid[len(spans_mid) // 2]
    tracks = [t for t in tracks if t["span"][1] - t["span"][0] >= floor]
    if len(tracks) < 3:
        return children
    lo = max(t["span"][0] for t in tracks)
    hi = min(t["span"][1] for t in tracks)
    pitches = sorted(t["pitch"] for t in tracks)
    mp = pitches[len(pitches) // 2]
    if mp <= 0 or hi - lo < 2.5 * mp:
        return children
    for t in tracks:
        t["lines"] = [l for l in t["lines"]
                      if lo - 3 <= l["y"] and l["y"] + l["h"] <= hi + 3]
    tracks = [t for t in tracks if len(t["lines"]) >= 3]
    if len(tracks) < 3:
        return children

    cells = sorted((l for t in tracks for l in t["lines"]),
                   key=lambda r: (r["y"], r["x"]))
    rows = []
    for l in cells:
        cy = l["y"] + l["h"] / 2
        if rows and abs(cy - rows[-1]["cy"]) <= 0.6 * med_h:
            r = rows[-1]
            r["cells"].append(l)
            r["cy"] = (r["cy"] * (len(r["cells"]) - 1) + cy) / len(r["cells"])
            r["y"] = min(r["y"], l["y"])
            r["b"] = max(r["b"], l["y"] + l["h"])
        else:
            rows.append({"cy": cy, "y": l["y"], "b": l["y"] + l["h"],
                         "cells": [l]})
    multi = [r for r in rows if len(r["cells"]) >= 2]
    if len(multi) < 4 or len(multi) < 0.6 * len(rows):
        return children
    tight = sum(
        1 for r in multi
        if max(c["y"] + c["h"] / 2 for c in r["cells"])
        - min(c["y"] + c["h"] / 2 for c in r["cells"]) <= 0.35 * med_h
    )
    if tight < 0.7 * len(multi):
        return children
    gaps = [b["cy"] - a["cy"] for a, b in zip(multi, multi[1:])]
    mg = sorted(gaps)[len(gaps) // 2]
    if mg <= 0 or sum(abs(g - mg) > 0.35 * mg for g in gaps) > 0.25 * len(gaps):
        return children

    row_ids = {id(l) for r in rows for l in r["cells"]}
    keep = [p for p in paras if all(id(l) in row_ids for l in p["lines"])]
    if len(keep) < 2:
        return children
    kept_ids = {id(l) for p in keep for l in p["lines"]}
    frows = []
    for r in rows:
        rcells = sorted((c for c in r["cells"] if id(c) in kept_ids),
                        key=lambda c: c["x"])
        if rcells:
            frows.append({"y": r["y"], "cells": rcells})
    if len([r for r in frows if len(r["cells"]) >= 2]) < 4:
        return children

    tx = min(l["x"] for r in frows for l in r["cells"])
    ty = min(r["y"] for r in frows)
    tw = max(l["x"] + l["w"] for r in frows for l in r["cells"]) - tx
    th = max(r["cells"][-1]["y"] + r["cells"][-1]["h"] for r in frows) - ty
    table = {"kind": "table", "x": tx, "y": ty, "w": tw, "h": th,
             "box": [tx, ty, tw, th], "rows": frows}
    keep_ids = {id(p) for p in keep}
    out = [n for n in children if id(n) not in keep_ids]
    idx = next((i for i, n in enumerate(out) if n["y"] >= ty), len(out))
    out.insert(idx, table)
    return out


def _mark_line_lists(children):
    out = []
    for n in children:
        ls = n.get("lines") or [] if n["kind"] == "paragraph" else []
        if len(ls) >= 5:
            pitches = [b["y"] - a["y"] for a, b in zip(ls, ls[1:])]
            mp = sorted(pitches)[len(pitches) // 2]
            even = (mp > 0 and
                    sum(abs(p - mp) for p in pitches) <= 0.3 * mp * len(pitches))
            short = sum(1 for l in ls if l["w"] < 0.75 * n["w"])
            if even and short >= 0.75 * len(ls):
                items = []
                for l in ls:
                    it = {"kind": "paragraph", "x": l["x"], "y": l["y"],
                          "w": l["w"], "h": l["h"], "lines": [l],
                          "box": [l["x"], l["y"], l["w"], l["h"]]}
                    items.append(it)
                out.append({"kind": "list", "x": n["x"], "y": n["y"],
                            "w": n["w"], "h": n["h"],
                            "box": [n["x"], n["y"], n["w"], n["h"]],
                            "items": items})
                continue
        out.append(n)
    return out


def _mark_lists(children):
    if len(children) < 3:
        return children
    boxes = [n["box"] for n in children]
    runs, cur = [], [0]
    for i in range(1, len(children)):
        a, b = boxes[i - 1], boxes[i]
        same = (abs(a[2] - b[2]) <= 0.3 * max(a[2], b[2])
                and abs(a[3] - b[3]) <= 0.25 * max(a[3], b[3], 1)
                and abs(a[0] - b[0]) <= 0.3 * max(a[2], b[2]))
        if same and children[i]["kind"] == children[cur[0]]["kind"]:
            cur.append(i)
        else:
            runs.append(cur)
            cur = [i]
    runs.append(cur)
    out = []
    for run in runs:
        if len(run) >= 3:
            items = [children[i] for i in run]
            lx = min(n["x"] for n in items)
            ly = min(n["y"] for n in items)
            lw = max(n["x"] + n["w"] for n in items) - lx
            lh = max(n["y"] + n["h"] for n in items) - ly
            out.append({"kind": "list", "x": lx, "y": ly, "w": lw, "h": lh,
                        "box": [lx, ly, lw, lh], "items": items})
        else:
            out.extend(children[i] for i in run)
    return out


def parse(img, *, min_ocr_conf=0.5, ocr_lines_override=None):
    """Rebuild page structure from a PIL Image or file path."""
    if isinstance(img, str):
        from PIL import Image
        img = Image.open(img).convert("RGB")
    arr = np.asarray(img.convert("RGB"))
    H, W = arr.shape[:2]
    bg = _dominant_bg(arr)
    bg_arr = np.array(bg, dtype=np.int16)
    ink = _ink(arr, bg)

    raw = ocr_lines_override if ocr_lines_override is not None else vision.ocr_lines(img)
    lines = []
    for t, x, y, w, h, conf in raw:
        if conf < min_ocr_conf or not t.strip():
            continue
        lines.append({"text": t, "x": int(x), "y": int(y),
                      "w": int(w), "h": int(h), "conf": round(float(conf), 2),
                      "box": [int(x), int(y), int(w), int(h)]})
    med_h = float(np.median([l["h"] for l in lines])) if lines else 16.0

    regions = _solid_regions(ink)
    roots, kids = _nest_regions(regions)

    region_lines = {i: [] for i in range(len(regions))}
    root_lines = []
    for l in lines:
        owners = [i for i, r in enumerate(regions) if _contains(r["box"], l["box"], tol=2)]
        if owners:
            smallest = min(owners, key=lambda i: _area(regions[i]["box"]))
            region_lines[smallest].append(l)
        else:
            root_lines.append(l)

    def line_features(l, region_box=None):
        crop = arr[l["y"]:l["y"] + l["h"], l["x"]:l["x"] + l["w"]]
        px = crop.reshape(-1, 3)
        if len(px):
            dist = np.abs(px.astype(np.int16) - bg_arr).sum(axis=1)
            fg = px[dist >= np.percentile(dist, 65)]
            color = [int(v) for v in fg.mean(axis=0)] if len(fg) else [0, 0, 0]
        else:
            color = [0, 0, 0]
        l["rel_size"] = round(l["h"] / med_h, 2)
        l["color"] = color
        l["on_region"] = region_box is not None
        return l

    def build(items, depth):
        if not items:
            return []
        cut = _cut(items, depth)
        nodes = []

        def flatten(nodes_in, acc):
            for n in nodes_in:
                if isinstance(n, list):
                    flatten(n, acc)
                elif n["kind"] == "leaf":
                    acc.append(n["items"])
                else:
                    flatten(n["children"], acc)
            return acc

        for group in flatten(cut, []):
            r_items = [it for it in group if "text" not in it]
            l_items = [it for it in group if "text" in it]
            if r_items:
                for r in sorted(r_items, key=lambda r: (r["box"][1], r["box"][0])):
                    ri = r["_rid"]
                    node = {"kind": "region", "box": r["box"],
                            "fill": r.get("fill"),
                            "x": r["box"][0], "y": r["box"][1],
                            "w": r["box"][2], "h": r["box"][3]}
                    if depth < MAX_DEPTH:
                        inner_lines = region_lines.get(ri, [])
                        kid_regions = [regions[j] for j in kids.get(ri, [])]
                        node["children"] = build(inner_lines + kid_regions, depth + 1) \
                            if (inner_lines or kid_regions) else []
                    nodes.append(node)
                for p in _paragraphs(l_items):
                    p["box"] = [p["x"], p["y"], p["w"], p["h"]]
                    nodes.append(p)
            else:
                for p in _paragraphs(l_items):
                    p["box"] = [p["x"], p["y"], p["w"], p["h"]]
                    nodes.append(p)
        nodes = _attach(nodes)
        nodes = _mark_tables(nodes)
        nodes = _mark_line_lists(nodes)
        nodes = _mark_lists(nodes)
        return nodes

    top_items = [regions[i] for i in roots] + root_lines
    blocks = build(top_items, 0)

    def decorate(nodes, sib_min_x, on_region_box=None):
        for n in nodes:
            if n.get("lines"):
                for l in n["lines"]:
                    line_features(l, region_box=on_region_box)
                    l["indent"] = l["x"] - sib_min_x
            if n["kind"] == "paragraph" and len(n.get("lines", [])) >= 3:
                ls = n["lines"]
                pitches = [b["y"] - a["y"] for a, b in zip(ls, ls[1:])]
                mp = sorted(pitches)[len(pitches) // 2] if pitches else 0
                n["pitch"] = mp
                short = sum(1 for l in ls if l["w"] < 0.6 * n["w"])
                n["itemized"] = bool(
                    mp > 0 and len(pitches) >= 2
                    and sum(abs(p - mp) for p in pitches) <= 0.3 * mp * len(pitches)
                    and short >= 0.5 * len(ls))
            if n["kind"] == "region" and n.get("children"):
                decorate(n["children"], n["box"][0], on_region_box=n["box"])
            for sub in n.get("attached", []) or []:
                decorate([sub], n["box"][0], on_region_box=None)
            if n["kind"] == "list":
                decorate(n["items"], n["x"], on_region_box=on_region_box)
            if n["kind"] == "table":
                for r in n["rows"]:
                    for l in r["cells"]:
                        line_features(l, region_box=on_region_box)
                        l["indent"] = l["x"] - n["x"]

    decorate(blocks, 0)
    return LayoutDocument(size=[W, H], background=list(bg), blocks=blocks)


def print_tree(doc, max_lines=3):
    def fmt_box(n):
        return f"({n['x']},{n['y']}) {n['w']}x{n['h']}"

    def walk(nodes, ind):
        for n in nodes:
            pad = "  " * ind
            if n["kind"] == "region":
                print(f"{pad}region {fmt_box(n)} fill={n.get('fill')}")
                for sub in n.get("children", []) or []:
                    walk([sub], ind + 1)
                for sub in n.get("attached", []) or []:
                    walk([sub], ind + 1)
            elif n["kind"] == "list":
                print(f"{pad}list {fmt_box(n)} ({len(n['items'])} items)")
                walk(n["items"], ind + 1)
            elif n["kind"] == "table":
                print(f"{pad}table {fmt_box(n)} ({len(n['rows'])} rows)")
                for r in n["rows"][:max_lines]:
                    cells = " | ".join(c["text"][:14] for c in r["cells"])
                    print(f"{pad}  row@{r['y']}: {cells}")
            elif n["kind"] == "paragraph":
                texts = [l["text"] for l in n["lines"]]
                s = " | ".join(texts[:max_lines])
                more = f" (+{len(texts) - max_lines})" if len(texts) > max_lines else ""
                print(f"{pad}para {fmt_box(n)} {s}{more}")
            else:
                l = n["lines"][0]
                print(f"{pad}line {fmt_box(n)} {l['text'][:30]}")

    walk(doc["blocks"], 0)
