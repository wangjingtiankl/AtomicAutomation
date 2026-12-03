"""Eyeball QA for generated movement: plot a recorded trace."""

from ._context import current_context


def start_trace():
    return current_context().start_trace()


def stop_trace():
    return current_context().stop_trace()


def plot_trace(trace=None, out_png="trace.png"):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if trace is None:
        trace = stop_trace()
    moves = [(t, v[0], v[1]) for t, kind, v in trace if kind == "move"]
    clicks = []
    last_xy = (0.0, 0.0)
    for t, kind, v in trace:
        if kind == "move":
            last_xy = (v[0], v[1])
        elif kind in ("click", "mouse_down"):
            if isinstance(v, tuple) and len(v) >= 2 and isinstance(v[0], (int, float)):
                clicks.append((t, v[0], v[1]))
            else:
                clicks.append((t, last_xy[0], last_xy[1]))
    if len(moves) < 3:
        raise ValueError("trace has too few move events to plot")

    t0 = moves[0][0]
    ts = [t - t0 for t, _, _ in moves]
    xs = [x for _, x, _ in moves]
    ys = [y for _, _, y in moves]

    speeds = [0.0]
    for i in range(1, len(moves)):
        dt = ts[i] - ts[i - 1]
        d = ((xs[i] - xs[i - 1]) ** 2 + (ys[i] - ys[i - 1]) ** 2) ** 0.5
        speeds.append(d / dt if dt > 0 else 0.0)
    smooth = _moving_average(speeds, 7)

    tx, xx, yy, ss = [ts[0]], [xs[0]], [ys[0]], [smooth[0]]
    for i in range(1, len(moves)):
        if ts[i] - ts[i - 1] > 0.5:
            tx.append(None), xx.append(None), yy.append(None), ss.append(None)
        tx.append(ts[i]), xx.append(xs[i]), yy.append(ys[i]), ss.append(smooth[i])

    fig, axes = plt.subplots(3, 1, figsize=(10, 9))
    axes[1].sharex(axes[0])
    axes[0].plot(tx, xx, label="x", lw=0.8)
    axes[0].plot(tx, yy, label="y", lw=0.8)
    for t, x, y in clicks:
        axes[0].axvline(t - t0, color="r", alpha=0.3, lw=0.8)
    axes[0].set_ylabel("position (px)")
    axes[0].legend(loc="upper right")

    axes[1].plot(tx, ss, lw=0.9)
    axes[1].set_ylabel("speed (px/s)")
    axes[1].set_ylim(bottom=0)

    axes[2].plot(xs, ys, lw=0.7)
    if clicks:
        axes[2].plot([x for _, x, _ in clicks], [y for _, _, y in clicks],
                     "r*", ms=10, label="clicks")
        axes[2].legend()
    axes[2].set_ylabel("y (px)")
    axes[2].set_xlabel("x (px)")
    axes[2].invert_yaxis()
    axes[2].set_aspect("equal")

    fig.tight_layout()
    fig.savefig(out_png, dpi=110)
    plt.close(fig)
    return out_png


def _moving_average(values, window):
    out = []
    for i in range(len(values)):
        lo = max(0, i - window // 2)
        hi = min(len(values), i + window // 2 + 1)
        out.append(sum(values[lo:hi]) / (hi - lo))
    return out
