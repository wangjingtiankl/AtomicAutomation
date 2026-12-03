"""Rehearsal demo for humanops — exercises every atomic operation.

Run with no arguments: dry run (logs actions, no screen touched).
Run with --live: actually drives the screen — needs `pip install pyautogui`,
and put the cursor somewhere safe (top-left corner still aborts).
Run with --trace: additionally writes trace.png (needs matplotlib)
showing position/speed/path of every move for eyeball QA.
"""

import sys

import humanops


def main():
    live = "--live" in sys.argv
    trace_on = "--trace" in sys.argv
    humanops.set_dry_run(not live)
    print("=== DRY RUN (no screen input) ===" if not live else "=== LIVE ===")

    trace = visualize_start() if trace_on else None

    session = humanops.start_session()
    print("next natural start:", session.next_start().strftime("%Y-%m-%d %H:%M"))
    print(f"gap between tasks: {session.inter_task_gap():.0f}s")

    # -- mouse atoms ----------------------------------------------------
    humanops.human_click(680, 412, target_size=24)   # a small control
    print("clicked")
    humanops.human_hover(600, 380, dwell=0.4)
    humanops.human_select_word((300, 200))
    humanops.human_select_range((120, 100), (400, 260), mode="shift")
    humanops.human_drag((120, 100), (400, 260))
    print("hover / select / drag done")

    # -- keyboard atoms ---------------------------------------------------
    humanops.human_type("Hello, this is a rehearsal of human-like typing.")
    humanops.human_type_ime("ni hao shi jie")
    humanops.human_press_hold("backspace", seconds=0.5)
    humanops.human_hotkey("ctrl", "a")
    humanops.human_paste("一段通过剪贴板粘贴的较长文本，比逐字打字更像真人。", target=(500, 300))
    print("typing atoms done")

    # -- scroll / wait / find ---------------------------------------------
    humanops.human_scroll(400, direction="down")
    humanops.human_wait_for(lambda: True)          # instantly satisfied
    pos = humanops.human_find(lambda: (350, 220), approx=(300, 200), sweeps=1)
    print(f"scroll/wait/find done, found at {pos}")

    # -- session behaviours -------------------------------------------------
    fired = humanops.maybe_distraction(probability=1.0)  # forced, to show it
    print(f"distraction fired: {fired}")

    humanops.end_session()

    if trace_on:
        visualize_plot(trace)


def visualize_start():
    from humanops import visualize
    return visualize.start_trace()


def visualize_plot(trace):
    from humanops import visualize
    try:
        path = visualize.plot_trace(trace, "trace.png")
        print(f"trace plot -> {path}")
    except ImportError:
        print("trace recording kept in memory; pip install matplotlib to plot")


if __name__ == "__main__":
    main()
