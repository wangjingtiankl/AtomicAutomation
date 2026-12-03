# -*- coding: utf-8 -*-
"""layout.parse use-case suite — synthetic ground truth.

We draw the images ourselves, so the expected structure is known exactly
and can be asserted. Real-app screenshots are exercised separately via
layout_gallery.py (their structure varies; eyeball the trees there).
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageFont
from humanops import layout

FONT_PATH = r"C:\Windows\Fonts\msyh.ttc"


def font(sz):
    return ImageFont.truetype(FONT_PATH, sz)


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


# ------------------------------------------------------- use case A: 文档两栏

def case_two_column():
    """正文多段 + 右侧信息卡：应切成两栏，卡片文字归卡片、说明挂卡片下。"""
    W, H = 920, 720
    img = Image.new("RGB", (W, H), (246, 246, 246))
    d = ImageDraw.Draw(img)
    d.text((60, 40), "年度技术报告摘要", font=font(30), fill=(20, 20, 20))
    f_body = font(19)
    y = 96
    for p in [
        "今年以来，自动化平台完成了拟人化动作层的重构，所有真实输入都经过统一出口，"
        "支持干跑模式与真人校准。",
        "定位层引入了视觉语言模型与可访问性树的双通道设计，在无障碍信息缺失的应用里"
        "也能可靠命中目标。",
        "下一步计划是把版面结构还原推广到更多桌面软件场景，让抓取流程只依赖几何特征"
        "而非站点规则。",
    ]:
        y = draw_block(d, 60, y, wrap(p, f_body, 440), f_body, (60, 60, 60), 32) + 24
    # 右栏：浅紫信息卡（内部文字）+ 紧贴卡片下方的说明行
    d.rounded_rectangle((560, 96, 860, 300), radius=12, fill=(224, 219, 244))
    d.text((580, 116), "数据速览", font=font(22), fill=(70, 50, 130))
    d.text((580, 156), "覆盖应用 24 个", font=f_body, fill=(70, 60, 110))
    d.text((580, 190), "平均命中率 96%", font=f_body, fill=(70, 60, 110))
    d.text((560, 312), "统计截至上周五", font=font(16), fill=(120, 120, 128))

    doc = layout.parse(img)
    layout.print_tree(doc, max_lines=2)

    tops = doc["blocks"]
    assert len(tops) >= 3, f"top blocks = {len(tops)} (期望两栏被切开)"
    big_paras = collect(doc, lambda n: n["kind"] == "paragraph" and len(n["lines"]) >= 2)
    assert len(big_paras) >= 2, "左栏多行段落不足"
    cards = collect(doc, lambda n: n["kind"] == "region" and n.get("children"))
    assert cards, "信息卡未检出或内部文字未归入"
    assert any(c.get("attached") for c in cards), "卡片下方说明未挂靠"
    left_regions = [r for r in collect(doc, lambda n: n["kind"] == "region")
                    if r["box"][0] < 500]
    assert not left_regions, f"密集正文被误认为 region: {left_regions}"
    print(f"A 两栏文档 ok: {len(tops)} top blocks, {len(big_paras)} 多行段落, "
          f"{len(cards)} 带内文卡片\n")


# ------------------------------------------------------- use case B: 深色列表

def case_dark_list():
    """深色背景 + 均匀行：主导背景应为暗色，行应归成一个列表。"""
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
    layout.print_tree(doc, max_lines=2)

    assert max(doc["background"]) < 60, f"主导背景偏亮: {doc['background']}"
    lists = collect(doc, lambda n: n["kind"] == "list")
    assert lists and len(lists[0]["items"]) == 5, \
        f"列表未归拢: {[len(l['items']) for l in lists]}"
    # 特征断言：标题行字号应大于每一行列表项（消费端据此认出标题）
    title_rs = [l["rel_size"] for n in collect(doc, lambda n: n.get("lines"))
                for l in n["lines"] if "夜间模式" in l["text"]]
    row_rs = [ln["rel_size"] for it in lists[0]["items"] for ln in it["lines"]]
    assert title_rs and min(title_rs) > max(row_rs), \
        f"标题 rel_size {title_rs} 未压过列表项 {sorted(row_rs)}"
    print(f"B 深色列表 ok: bg={doc['background']}, {len(lists[0]['items'])} items, "
          f"标题 rel_size={title_rs[0]}\n")


# ---------------------------------------------------- use case C: 表单对话框

def case_form_dialog():
    """对话框：实色输入框/按钮应为 region，内部占位文字归入，标签独立。"""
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
    # 空白输入框：只有细描边、无实色填充 —— 预期检不出（已知局限）
    d.rectangle((140, 228, 520, 268), outline=(150, 150, 150))
    d.rectangle((300, 380, 400, 420), fill=(0, 120, 215))
    d.text((322, 392), "保存", font=f, fill=(255, 255, 255))
    d.rectangle((416, 380, 520, 420), fill=(205, 205, 205))
    d.text((438, 392), "取消", font=f, fill=(60, 60, 60))

    doc = layout.parse(img)
    layout.print_tree(doc, max_lines=2)

    regions = collect(doc, lambda n: n["kind"] == "region")
    assert len(regions) >= 3, f"region = {len(regions)} (期望 ≥3: 两输入框+两按钮)"
    with_text = collect(doc, lambda n: n["kind"] == "region" and n.get("children"))
    assert len(with_text) >= 2, "占位文字未归入输入框/按钮"
    joined = " ".join(ln["text"] for r in with_text
                      for p in collect({"blocks": [r]}, lambda n: n.get("lines"))
                      for ln in p["lines"])
    assert "192.168" in joined and "保存" in joined, f"内文缺失: {joined}"
    labels = collect(doc, lambda n: n["kind"] == "paragraph" and n["lines"]
                     and n["lines"][0]["text"] in ("主机地址", "端口"))
    assert len(labels) == 2, f"输入框左侧标签缺失: {len(labels)}"
    print(f"C 表单对话框 ok: {len(regions)} regions, "
          f"{len(with_text)} 含内文, 空白框检出="
          f"{sum(1 for r in regions if abs(r['box'][0]-140) < 5 and r['box'][1] > 200)}"
          f" (预期 0，已知局限)\n")


# ------------------------------------------------------- use case D: 文件表格

def case_table():
    """三列文件列表：行级重建为 table 节点，每行 3 个单元格。"""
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
    layout.print_tree(doc, max_lines=3)

    tables = collect(doc, lambda n: n["kind"] == "table")
    assert len(tables) == 1, f"table = {len(tables)}"
    t = tables[0]
    multi = [r for r in t["rows"] if len(r["cells"]) >= 3]
    assert len(multi) >= 4, f"满行数 = {len(multi)}"
    texts = [c["text"] for r in t["rows"] for c in r["cells"]]
    assert any("项目计划" in s for s in texts), f"单元格缺内容: {texts}"
    print(f"D 文件表格 ok: {len(t['rows'])} rows, {len(multi)} 行满 3 列\n")


# ----------------------------------------------------- use case E: 目录列表

def case_toc():
    """标题两行满宽正文 + 7 条短行目录：目录应拆成 list，标题保持段落。"""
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
    layout.print_tree(doc, max_lines=2)

    # 等宽短行与窄栏换行文本在几何上不可分：要么拆成 list（参差明显时），
    # 要么保持段落但带 itemized 特征——两种都算认出了条目流。
    toc = [n for n in collect(doc, lambda n: True)
           if (n["kind"] == "list" and len(n.get("items", [])) >= 5)
           or (n["kind"] == "paragraph" and n.get("itemized")
               and len(n.get("lines", [])) >= 5)]
    assert toc, "目录既没拆成 list 也没标记 itemized"
    node = toc[0]
    texts = ([it["lines"][0]["text"] for it in node["items"]]
             if node["kind"] == "list" else [l["text"] for l in node["lines"]])
    assert "序言" in texts[0], f"条目顺序错乱: {texts[:3]}"
    title = collect(doc, lambda n: n["kind"] == "paragraph" and len(n["lines"]) >= 2
                    and not n.get("itemized"))
    assert title, "满宽标题正文被误拆"
    print(f"E 目录列表 ok: {'list' if node['kind'] == 'list' else 'itemized para'}, "
          f"{len(texts)} 条目, 标题保持段落\n")


if __name__ == "__main__":
    case_two_column()
    case_dark_list()
    case_form_dialog()
    case_table()
    case_toc()
    print("all layout use-case tests passed")
