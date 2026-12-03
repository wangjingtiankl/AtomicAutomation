# -*- coding: utf-8 -*-
"""virtual-mode dry run: plans are logged, nothing touches the screen.

Real-app validation lives in scripts run against live windows (notepad
edit control etc.) — the deterministic contract checked here is that
dry runs never resolve controls, never inject, and report "dry".
"""
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import humanops
from humanops._target import Target

humanops.set_dry_run(True)
t = Target(100, 200, 80, 30, kind="button", label="保存", source="ocr")
assert humanops.vclick(t) == "dry"
assert humanops.vclick(t, clicks=2) == "dry"
assert humanops.vtype(t, "hello 世界") == "dry"
assert humanops.vscroll(t, -3) == "dry"
try:
    humanops.vclick("not a target")
except TypeError:
    pass
else:
    raise AssertionError("non-Target input must raise TypeError")
print("virtual dry-run ok")
