"""General page-layout reconstruction — no site-specific rules.

OCR returns flat text lines; screens have structure. This module
rebuilds that structure from geometry alone, so it works on any web
page, desktop app, dialog or list — nothing here knows what
"xiaohongshu" (or any product) is:

1. ink mask      every pixel differing from the dominant background
2. regions       solid rectangular blobs = cards, covers, images, panes
                 (dense text is rejected: raw glyph ink covers too little)
3. xy-cut tree   recursive whitespace split around regions and text
4. attachment    text hanging directly under a region joins it
5. paragraphs    lines grouped by proximity/alignment inside leaves
6. tables        sibling lines aligned in >=3 column tracks and even
                 rows rebuild widget tables / file lists
7. item lists    paragraphs of short, evenly pitched lines (nav trees,
                 TOCs, link columns) split into list items
8. lists         siblings with matching geometry and pitch
9. features      per-line relative size / indent / color — hints, not
                 semantic labels; the consumer decides what "author"
                 or "title" means for the app at hand

Deterministic, local, no models. parse(img_or_path) -> dict (JSON-able).
"""

import numpy as np

from . import vision

MAX_DEPTH = 4
GAP_Y = 30        # min vertical whitespace band that justifies a split —
                  # must EXCEED what _paragraphs would bridge (0.9*h+4), or
                  # wrapped lines of one paragraph get split into separate
                  # leaves and mis-marked as a list
GAP_X = 14        # min horizontal whitespace column that justifies a split
MIN_REGION = 3200  # smallest solid blob worth calling a region
ATTACH_GAP = 30    # max gap for text hanging under a region to join it


# ---------------------------------------------------------------- helpers

def _dominant_bg(arr):
    q = (arr // 24 * 24).reshape(-1, 3)
    colors, counts = np.unique(q, axis=0, return_counts=True)
    return tuple(int(v) for v in colors[np.argmax(counts)])


def _ink(arr, bg, thr=26, sat_thr=14):
    """Content pixels: darker/lighter than bg OR colorful (pastel cards
    differ from white by less than the noise threshold but have hue)."""
    a = arr.astype(np.int16)
    diff = np.abs(a - np.array(bg, dtype=np.int16)).max(axis=2)
    sat = a.max(axis=2) - a.min(axis=2)
    return (diff > thr) | (sat > sat_thr)


def _solid_regions(ink):
    """Large, dense, rectangular blobs — covers, images, panes, buttons."""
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
            continue  # the whole frame is background, not a card
        if area / float(w * h) < 0.42:
            continue  # sparse = text, not a solid block
        # closing fuses dense text into one blob; a real surface is solid
        # BEFORE closing too — raw glyph ink covers only ~1/3 of a text box
        if ink[y:y + h, x:x + w].mean() < 0.55:
            continue
        out.append({"box": [x, y, w, h], "fill": round(area / (w * h), 2)})
    out.sort(key=lambda r: (r["box"][1], r["box"][0]))
    return out


def _contains(outer, inner, tol=0):
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return (ox - tol <= ix and oy - tol <= iy
            and ox + ow + tol >= ix + iw and oy + oh + tol >= iy + ih)


def _nest_regions(regions):
    """Attach each region to its smallest containing region."""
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


# ---------------------------------------------------------------- xy-cut

def _runs_free(lo, hi, occupied, min_gap, axis=1):
    """Whitespace runs [a,b) fully clear of every occupied box along axis
    (1 = y bands, 0 = x gutters)."""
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
    """Recursive XY-cut: always split along the axis with the widest
    whitespace band — the strongest separator first, so a column gutter
    beats the thin gap between two wrapped lines."""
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


# ------------------------------------------------------- text groupings

def _paragraphs(lines):
    """Group lines into paragraphs by vertical gap + horizontal span
    overlap (wrapped text shares its column; lines from a neighbouring
    pane at the same height must not merge)."""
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
    """Text nodes hanging directly under a region join it — pure geometry:
    the closest region whose bottom sits within ATTACH_GAP above the text
    and horizontally overlaps it. Independent of node order."""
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
    """Sibling paragraphs whose lines line up in >=3 column tracks and >=4
    evenly pitched rows are a widget table / file list — rebuild the rows.
    Works on OCR lines, so paragraphs that bled across rows don't matter.
    Two aligned tracks are left alone: that is just two-column text."""
    paras = [n for n in children
             if n["kind"] == "paragraph" and n.get("lines")]
    if len(paras) < 2:
        return children
    lines = []
    for p in paras:
        lines.extend(p["lines"])
    if len(lines) < 8:
        return children
    med_h = sorted(l["h"] for l in lines)[len(lines) // 2]

    # column tracks: cluster left edges (anchor = running mean, so
    # right-aligned columns drift into one track instead of splitting)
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

    # a table's columns march in LOCKSTEP: same row pitch, mutually covering
    # spans. Pick the biggest group of tracks locked onto one seed — an
    # unrelated tall column elsewhere on the page must neither poison the
    # grid nor be swallowed by it.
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

    # the grid lives where ALL selected tracks overlap — lines outside are
    # a different part of the page riding the same left edge (sidebars,
    # breadcrumbs). Solo lines there would dilute the row structure.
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

    # rows: cluster y-centers across track lines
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
    # final arbiter: widget rows CENTRE their cells on a shared line;
    # flowing text columns never lock (TOC vs body drift several px)
    tight = 0
    for r in multi:
        cys = [c["y"] + c["h"] / 2 for c in r["cells"]]
        if max(cys) - min(cys) <= 0.35 * med_h:
            tight += 1
    if tight < 0.7 * len(multi):
        return children
    gaps = [b["cy"] - a["cy"] for a, b in zip(multi, multi[1:])]
    mg = sorted(gaps)[len(gaps) // 2]
    if mg <= 0 or sum(abs(g - mg) > 0.35 * mg for g in gaps) > 0.25 * len(gaps):
        return children

    # absorb only paragraphs fully inside the grid, then rebuild cells from
    # those alone so no line appears twice in the tree
    row_ids = {id(l) for r in rows for l in r["cells"]}
    keep = [p for p in paras if all(id(l) in row_ids for l in p["lines"])]
    if len(keep) < 2:
        return children
    kept_ids = {id(l) for p in keep for l in p["lines"]}
    frows = []
    for r in rows:
        cells = sorted((c for c in r["cells"] if id(c) in kept_ids),
                       key=lambda c: c["x"])
        if cells:
            frows.append({"y": r["y"], "cells": cells})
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
    """A paragraph of >=5 short, evenly pitched lines is really a list of
    items (nav tree, TOC, link column) — split it into one-line items.
    Only confident cases split: enough lines must be clearly shorter than
    the widest one. Uniform-width item groups are geometrically identical
    to a narrow wrapped paragraph, so those stay paragraphs — decorate()
    marks them `itemized` for the consumer instead."""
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
                          "w": l["w"], "h": l["h"], "lines": [l]}
                    it["box"] = [l["x"], l["y"], l["w"], l["h"]]
                    items.append(it)
                out.append({"kind": "list", "x": n["x"], "y": n["y"],
                            "w": n["w"], "h": n["h"],
                            "box": [n["x"], n["y"], n["w"], n["h"]],
                            "items": items})
                continue
        out.append(n)
    return out


def _mark_lists(children):
    """Wrap runs of same-shaped siblings into list nodes."""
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
    out, seen = [], set()
    for run in runs:
        if len(run) >= 3:
            items = [children[i] for i in run]
            xs = [n["x"] for n in items]
            ys = [n["y"] for n in items]
            lx, ly = min(xs), min(ys)
            lw = max(n["x"] + n["w"] for n in items) - lx
            lh = max(n["y"] + n["h"] for n in items) - ly
            out.append({"kind": "list", "x": lx, "y": ly, "w": lw, "h": lh,
                        "box": [lx, ly, lw, lh], "items": items})
            seen.update(run)
        else:
            out.extend(children[i] for i in run)
    return out


# ---------------------------------------------------------------- parse

def parse(img, *, min_ocr_conf=0.5):
    """Rebuild page structure. Accepts a PIL Image or a file path.

    Returns a dict:
      size, background, blocks[]
      block: {kind: region|paragraph|list|table, box, lines[], features...,
              attached[] (region), children[] (region), items[] (list),
              rows[] (table: {y, cells[]})}
      every line: {text, x, y, w, h, rel_size, indent, color, on_region}
    """
    if isinstance(img, str):
        from PIL import Image
        img = Image.open(img).convert("RGB")
    arr = np.asarray(img.convert("RGB"))
    H, W = arr.shape[:2]
    bg = _dominant_bg(arr)
    ink = _ink(arr, bg)

    # text lines
    lines = []
    raw = vision.ocr_lines(img)
    for t, x, y, w, h, conf in raw:
        if conf < min_ocr_conf or not t.strip():
            continue
        lines.append({"text": t, "x": int(x), "y": int(y),
                      "w": int(w), "h": int(h), "conf": round(float(conf), 2),
                      "box": [int(x), int(y), int(w), int(h)]})
    # median line height from KEPT lines only: raw OCR sometimes emits huge
    # low-conf merged boxes that would skew every rel_size otherwise
    med_h = float(np.median([l["h"] for l in lines])) if lines else 16.0

    regions = _solid_regions(ink)
    roots, kids = _nest_regions(regions)

    def line_features(l, region_box=None):
        crop = arr[l["y"]:l["y"] + l["h"], l["x"]:l["x"] + l["w"]]
        px = crop.reshape(-1, 3)
        dark = px[px.mean(axis=1) < np.percentile(px.mean(axis=1), 35)] \
            if len(px) else px
        color = [int(v) for v in dark.mean(axis=0)] if len(dark) else [0, 0, 0]
        l["rel_size"] = round(l["h"] / med_h, 2)
        l["color"] = color
        l["on_region"] = region_box is not None
        return l

    def build(items, depth):
        """items: line dicts + region dicts (with "box"). Returns nodes."""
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
                    ri = regions.index(r) if r in regions else None
                    node = {"kind": "region", "box": r["box"],
                            "fill": r.get("fill")}
                    node["x"], node["y"] = r["box"][0], r["box"][1]
                    node["w"], node["h"] = r["box"][2], r["box"][3]
                    if depth < MAX_DEPTH and ri is not None:
                        inner = [it for it in lines
                                 if _contains(r["box"],
                                              [it["x"], it["y"], it["w"], it["h"]],
                                              tol=2)]
                        kid_regions = [regions[j] for j in kids.get(ri, [])]
                        node["children"] = build(inner + kid_regions, depth + 1) \
                            if (inner or kid_regions) else []
                    nodes.append(node)
                l_rest = [l for l in l_items
                          if not any(_contains(r["box"],
                                               [l["x"], l["y"], l["w"], l["h"]],
                                               tol=2)
                                     for r in r_items)]
                for p in _paragraphs(l_rest):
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

    top_items = []
    for i in roots:
        top_items.append(regions[i])
    top_items += lines
    blocks = build(top_items, 0)

    def decorate(nodes, sib_min_x):
        for n in nodes:
            if n.get("lines"):
                base = min((l["x"] for l in n["lines"]), default=0)
                for l in n["lines"]:
                    line_features(l)
                    l["indent"] = l["x"] - sib_min_x
            if n["kind"] == "paragraph" and len(n.get("lines", [])) >= 3:
                ls = n["lines"]
                pitches = [b["y"] - a["y"] for a, b in zip(ls, ls[1:])]
                mp = sorted(pitches)[len(pitches) // 2] if pitches else 0
                n["pitch"] = mp
                short = sum(1 for l in ls if l["w"] < 0.6 * n["w"])
                n["itemized"] = bool(
                    mp > 0 and len(pitches) >= 2
                    and sum(abs(p - mp) for p in pitches)
                    <= 0.3 * mp * len(pitches)
                    and short >= 0.5 * len(ls))
            if n["kind"] == "region" and n.get("children"):
                decorate(n["children"], n["box"][0])
            for sub in n.get("attached", []) or []:
                decorate([sub], n["box"][0])
            if n["kind"] == "list":
                decorate(n["items"], n["x"])
            if n["kind"] == "table":
                for r in n["rows"]:
                    for l in r["cells"]:
                        line_features(l)
                        l["indent"] = l["x"] - n["x"]
    decorate(blocks, 0)

    return {"size": [W, H], "background": list(bg), "blocks": blocks}


# ------------------------------------------------------------ printing

def print_tree(doc, max_lines=3):
    """Human-readable dump of a parse() result."""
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
