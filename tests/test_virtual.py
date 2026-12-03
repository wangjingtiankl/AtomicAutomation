# -*- coding: utf-8 -*-
"""Virtual-mode dry run & double-click message sequence verification."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import humanops
from humanops import virtual
from humanops._target import Target


def test_virtual_dry_run():
    with humanops.HumanOpsContext(dry_run=True):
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


def test_double_click_posts_exact_win32_sequence():
    posted = []
    orig_resolve = virtual._resolve
    orig_hwnd = virtual._hwnd
    orig_client_pt = virtual._client_pt
    orig_post = virtual._post
    virtual._resolve = lambda t: object()
    virtual._hwnd = lambda c: 12345
    virtual._client_pt = lambda h, x, y: (x, y)
    virtual._post = lambda h, msg, wp, lp: posted.append(msg)
    try:
        t = Target(10, 20, 40, 20, label="btn")
        how = virtual._click_via_messages(t, clicks=2, button="left")
        assert how == "msg:left_dblclick"
        assert posted == [
            virtual.WM_MOUSEMOVE,
            virtual.WM_LBUTTONDOWN,
            virtual.WM_LBUTTONUP,
            virtual.WM_LBUTTONDBLCLK,
            virtual.WM_LBUTTONUP,
        ], f"unexpected double-click sequence: {posted}"
    finally:
        virtual._resolve = orig_resolve
        virtual._hwnd = orig_hwnd
        virtual._client_pt = orig_client_pt
        virtual._post = orig_post


if __name__ == "__main__":
    test_virtual_dry_run()
    test_double_click_posts_exact_win32_sequence()
    print("virtual tests passed")
