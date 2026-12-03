# -*- coding: utf-8 -*-
"""layout.parse gallery — run the parser on real screenshots, print trees.

Usage:
    python tests/layout_gallery.py img1.png [img2.png ...]

No assertions: real screens vary; the point is eyeballing whether columns,
cards, lists and attachments come out sane on arbitrary apps.
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from humanops import layout

for p in sys.argv[1:]:
    print("=" * 28, Path(p).name, "=" * 28)
    doc = layout.parse(p)
    layout.print_tree(doc, max_lines=4)
    print()
