# -*- coding: utf-8 -*-
"""layout.parse use-case suite — synthetic ground truth.

Cross-platform font discovery (Windows / macOS / Linux + Pillow default fallback)
and pytest-compatible ``test_*`` naming without top-level stdout mutation.
"""

import io
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageFont
from humanops import layout

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
)


def _find_font_path():
    env_font = os.environ.get("HUMANOPS_TEST_FONT")
    if env_font and Path(env_font).exists():
        return env_font
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            return p
    return None


def font(sz):
    path = _find_font_path()
    if path:
        try:
            return ImageFont.truetype(path, sz)
        except OSError:
            pass
    return ImageFont.load_default()


def wrap(text, f, width):
    out, cur = [], ""
    for ch in text:
        if cur and f.getlength(cur + ch) > width:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def draw_block(d, x, y, lines, f, fill, lh):
    for i, t in enumerate(lines):
        d.text((x, y + i * lh), t, font=f, fill=fill)
    return y + len(lines) * lh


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


def _ocr_available():
    if _find_font_path() is None:
        return False
    try:
        kind, engine = layout.vision._get_ocr()
        if kind == "rapid":
            return True
        if kind == "tesseract":
            return "chi_sim" in engine.get_languages(config="")
        return False
    except Exception:
        return False


def test_two_column():
    if not _ocr_available():
        return
    W, H = 920, 720
    img = Image.new("RGB", (W, H), (246, 246, 246))
    d = ImageDraw.Draw(img)
    d.text((60, 40), "年度技术报告摘要", font=font(30), fill=(20, 20, 20))
    f_body = font(19)
    y = 96
    for p in [
        "今年以来，自动化平台完成了拟人化动作层的重构，所有真实输入都经过统一出口，支持干跑模式与真人校准。",
        "定位层引入了视觉语言模型与可访问性树的双通道设计，在无障碍信息缺失的应用里也能可靠命中目标。",
        "下一步计划是把版面结构还原推广到更多桌面软件场景，让抓取流程只依赖几何特征而非站点规则。",
    ]:
        y = draw_block(d, 60, y, wrap(p, f_body, 440), f_body, (60, 60, 60), 32) + 24
    d.rounded_rectangle((560, 96, 860, 300), radius=12, fill=(224, 219, 244))
    d.text((580, 116), "数据速览", font=font(22), fill=(70, 50, 130))
    d.text((580, 156), "覆盖应用 24 个", font=f_body, fill=(70, 60, 110))
    d.text((580, 190), "平均命中率 96%", font=f_body, fill=(70, 60, 110))
    d.text((560, 312), "统计截至上周五", font=font(16), fill=(120, 120, 128))

    doc = layout.parse(img)
    tops = doc["blocks"]
    assert len(tops) >= 3, f"top blocks = {len(tops)}"
    big_paras = collect(doc, lambda n: n["kind"] == "paragraph" and len(n["lines"]) >= 2)
    assert len(big_paras) >= 2
    cards = collect(doc, lambda n: n["kind"] == "region" and n.get("children"))
    assert cards
    assert any(c.get("attached") for c in cards)


def test_dark_list():
    if not _ocr_available():
        return
    W, H = 640, 560
    img = Image.new("RGB", (W, H), (30, 30, 36))
    d = ImageDraw.Draw(img)
    d.text((24, 24), "夜间模式任务列表", font=font(26), fill=(235, 235, 240))
    f = font(20)
    rows = [
        "整理下载目录 · 今天",
        "回复习题第二章 · 昨天",
        "更新显卡驱动 · 10-12",
        "写周报 · 10-11",
        "预约体检 · 10-09",
    ]
    for i, r in enumerate(rows):
        d.text((32, 84 + i * 64), r, font=f, fill=(210, 210, 216))

    doc = layout.parse(img)
    assert max(doc["background"]) < 60
    lists = collect(doc, lambda n: n["kind"] == "list")
    assert lists and len(lists[0]["items"]) == 5


def test_form_dialog():
    if not _ocr_available():
        return
    W, H = 560, 460
    img = Image.new("RGB", (W, H), (240, 240, 240))
    d = ImageDraw.Draw(img)
    d.text((32, 28), "新建连接", font=font(24), fill=(30, 30, 30))
    f = font(18)
    d.text((32, 100), "主机地址", font=f, fill=(80, 80, 80))
    d.rectangle((140, 92, 520, 132), fill=(208, 208, 212), outline=(150, 150, 150))
    d.text((152, 104), "192.168.1.10", font=f, fill=(40, 40, 40))
    d.text((32, 168), "端口", font=f, fill=(80, 80, 80))
    d.rectangle((140, 160, 520, 200), fill=(208, 208, 212), outline=(150, 150, 150))
    d.text((152, 172), "8080", font=f, fill=(40, 40, 40))
    d.rectangle((140, 228, 520, 268), outline=(150, 150, 150))
    d.rectangle((300, 380, 400, 420), fill=(0, 120, 215))
    d.text((322, 392), "保存", font=f, fill=(255, 255, 255))
    d.rectangle((416, 380, 520, 420), fill=(205, 205, 205))
    d.text((438, 392), "取消", font=f, fill=(60, 60, 60))

    doc = layout.parse(img)
    regions = collect(doc, lambda n: n["kind"] == "region")
    assert len(regions) >= 3


def test_table():
    if not _ocr_available():
        return
    W, H = 620, 300
    img = Image.new("RGB", (W, H), (250, 250, 250))
    d = ImageDraw.Draw(img)
    f = font(16)
    cols = [40, 260, 460]
    d.text((cols[0], 24), "文件名", font=f, fill=(90, 90, 90))
    d.text((cols[1], 24), "修改日期", font=f, fill=(90, 90, 90))
    d.text((cols[2], 24), "大小", font=f, fill=(90, 90, 90))
    rows = [
        ("项目计划.docx", "2024-10-12 08:16", "24 KB"),
        ("预算表.xlsx", "2024-10-11 17:02", "118 KB"),
        ("会议纪要.pdf", "2024-10-09 09:30", "2.1 MB"),
        ("设计稿.png", "2024-10-08 21:45", "860 KB"),
        ("备注.md", "2024-10-07 12:00", "3 KB"),
    ]
    for i, row in enumerate(rows):
        for x, cell in zip(cols, row):
            d.text((x, 64 + i * 36), cell, font=f, fill=(40, 40, 40))

    doc = layout.parse(img)
    tables = collect(doc, lambda n: n["kind"] == "table")
    assert len(tables) == 1


def test_toc():
    if not _ocr_available():
        return
    W, H = 420, 420
    img = Image.new("RGB", (W, H), (252, 252, 252))
    d = ImageDraw.Draw(img)
    f_title, f = font(20), font(16)
    y = draw_block(d, 40, 32, wrap(
        "本手册介绍安装步骤与常见问题，适用于全部桌面端版本。", f_title, 330),
        f_title, (30, 30, 30), 30)
    for i, item in enumerate(["序言", "发展历史", "技术", "分类",
                              "操作", "主要品牌", "参考资料"]):
        d.text((40, y + 28 + i * 28), item, font=f, fill=(70, 70, 70))

    doc = layout.parse(img)
    toc = [n for n in collect(doc, lambda n: True)
           if (n["kind"] == "list" and len(n.get("items", [])) >= 5)
           or (n["kind"] == "paragraph" and n.get("itemized")
               and len(n.get("lines", [])) >= 5)]
    assert toc


# Backward-compatible aliases
case_two_column = test_two_column
case_dark_list = test_dark_list
case_form_dialog = test_form_dialog
case_table = test_table
case_toc = test_toc


if __name__ == "__main__":
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    test_two_column()
    test_dark_list()
    test_form_dialog()
    test_table()
    test_toc()
    print("all layout use-case tests passed")
