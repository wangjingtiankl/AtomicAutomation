# -*- coding: utf-8 -*-
"""layout.parse smoke test on real-app crops (fixtures under tests/fixtures).

Generic invariants only — nothing here knows which app the screenshots
came from.
"""
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from humanops import layout

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def collect(doc, pred):
    out = []

    def walk(nodes):
        for n in nodes:
            if pred(n):
                out.append(n)
            for k in ("children", "attached", "items"):
                walk(n.get(k) or [])
    walk(doc["blocks"])
    return out


def test_modal():
    doc = layout.parse(os.path.join(FIX, "layout_modal.png"))
    # 顶部应至少切成两个并排块（左媒体 + 右信息栏）
    tops = doc["blocks"]
    assert len(tops) >= 2, f"modal top-level blocks = {len(tops)}"
    # 有多行段落（正文）
    paras = collect(doc, lambda n: n["kind"] == "paragraph" and len(n["lines"]) >= 2)
    assert paras, "no multi-line paragraph found"
    # 版面树可打印
    layout.print_tree(doc, max_lines=2)
    print(f"modal ok: {len(tops)} top blocks, {len(paras)} paragraphs\n")


def test_feed():
    doc = layout.parse(os.path.join(FIX, "layout_feed.png"))
    # 瀑布流的封面是实色矩形区域
    regions = collect(doc, lambda n: n["kind"] == "region")
    assert len(regions) >= 4, f"regions = {len(regions)}"
    # 有区域挂着文字（封面 -> 卡片元信息）
    attached = collect(doc, lambda n: n["kind"] == "region" and n.get("attached"))
    assert attached, "no region with attached text"
    # 相同形状的兄弟块被识别为列表（或至少存在区域序列）
    lists = collect(doc, lambda n: n["kind"] == "list")
    layout.print_tree(doc, max_lines=2)
    print(f"feed ok: {len(regions)} regions, {len(attached)} with text, "
          f"{len(lists)} lists")


if __name__ == "__main__":
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    test_modal()
    test_feed()
    print("\nall layout smoke tests passed")
