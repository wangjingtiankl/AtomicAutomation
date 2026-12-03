"""Statistical QA & behavioral realism gate for humanops traces.

Evaluates recorded dry-run or live traces against physical motor-control
invariants and optional calibrated human baselines:
- Direction reversal rate along active strokes (catches non-monotonic jitter)
- Sampling interval distribution & 15.625ms Windows timer quantization ratio
- Teleport / instantaneous velocity spike count
- Keystroke dwell time distribution & 0ms synthetic key ratio
- 2D spatial dispersion / entropy of repeated clicks on a Target
- Two-sample Kolmogorov-Smirnov (KS) distance against a human baseline
"""

from dataclasses import asdict, dataclass, field
import math
import statistics


@dataclass
class AuditReport:
    move_count: int = 0
    stroke_reversal_rate: float = 0.0
    dt_median_ms: float = 0.0
    dt_p95_ms: float = 0.0
    zero_dt_ratio: float = 0.0
    timer_quantization_ratio: float = 0.0
    teleport_spikes: int = 0
    speed_median_px_s: float = 0.0
    dwell_median_ms: float | None = None
    zero_dwell_ratio: float | None = None
    click_spread_px: float | None = None
    ks_speed_stat: float | None = None
    ks_speed_pvalue: float | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def passed(self):
        return len(self.warnings) == 0

    def to_dict(self):
        return asdict(self)


def ks_2samp(sample_a, sample_b):
    """Two-sample KS statistic (and p-value via scipy when installed)."""
    if not sample_a or not sample_b:
        return (None, None)
    try:
        from scipy.stats import ks_2samp as _scipy_ks

        res = _scipy_ks(sample_a, sample_b)
        return (round(float(res.statistic), 4), round(float(res.pvalue), 4))
    except ImportError:
        a = sorted(sample_a)
        b = sorted(sample_b)
        na, nb = len(a), len(b)
        i = j = 0
        d = 0.0
        while i < na and j < nb:
            if a[i] <= b[j]:
                i += 1
            else:
                j += 1
            d = max(d, abs(i / na - j / nb))
        return (round(d, 4), None)


def audit_trace(trace, *, baseline_speeds=None, max_reversal_rate=0.12,
                max_zero_dwell_ratio=0.35, max_quantization_ratio=0.75,
                teleport_speed_px_s=15000.0):
    """Audit a ``humanops`` trace list ``[(t, kind, val), ...]``."""
    rep = AuditReport()
    moves = [(t, v[0], v[1]) for t, kind, v in trace if kind == "move"]
    rep.move_count = len(moves)

    dts = []
    speeds = []
    reversals = 0
    active_steps = 0
    quantized_hits = 0
    teleports = 0

    for i in range(1, len(moves)):
        dt = moves[i][0] - moves[i - 1][0]
        if dt > 0.3:
            continue
        dt_ms = dt * 1000.0
        dts.append(dt_ms)
        # Detect clustering on 15.625ms Windows default timer grid
        if dt_ms >= 14.0:
            rem = dt_ms % 15.625
            if rem <= 1.0 or (15.625 - rem) <= 1.0:
                quantized_hits += 1
        dx = moves[i][1] - moves[i - 1][1]
        dy = moves[i][2] - moves[i - 1][2]
        dist = math.hypot(dx, dy)
        if dt > 0:
            spd = dist / dt
            speeds.append(spd)
            if spd > teleport_speed_px_s and dist > 20.0:
                teleports += 1
        if i >= 2 and (moves[i - 1][0] - moves[i - 2][0]) <= 0.3:
            pdx = moves[i - 1][1] - moves[i - 2][1]
            pdy = moves[i - 1][2] - moves[i - 2][2]
            if math.hypot(pdx, pdy) > 1.0 and dist > 1.0:
                active_steps += 1
                if (dx * pdx + dy * pdy) < 0:
                    reversals += 1

    if dts:
        s_dts = sorted(dts)
        rep.dt_median_ms = round(statistics.median(s_dts), 2)
        rep.dt_p95_ms = round(s_dts[min(len(s_dts) - 1, int(len(s_dts) * 0.95))], 2)
        rep.zero_dt_ratio = round(sum(1 for d in dts if d < 0.5) / len(dts), 4)
        rep.timer_quantization_ratio = round(quantized_hits / len(dts), 4)
        if len(dts) >= 20 and rep.timer_quantization_ratio > max_quantization_ratio:
            rep.warnings.append(
                f"timer quantization detected ({rep.timer_quantization_ratio:.0%} on 15.6ms grid)"
            )
    rep.teleport_spikes = teleports
    if teleports > 0:
        rep.warnings.append(f"detected {teleports} teleport velocity spike(s)")
    if speeds:
        rep.speed_median_px_s = round(statistics.median(speeds), 1)
    if active_steps:
        rep.stroke_reversal_rate = round(reversals / active_steps, 4)
        if rep.stroke_reversal_rate > max_reversal_rate:
            rep.warnings.append(
                f"high stroke reversal rate ({rep.stroke_reversal_rate:.2%} > {max_reversal_rate:.0%})"
            )

    down_at = {}
    dwells = []
    instant_keys = 0
    for t, kind, val in trace:
        if kind == "key_down":
            down_at[val] = t
        elif kind == "key_up" and val in down_at:
            dwells.append((t - down_at.pop(val)) * 1000.0)
        elif kind in ("write", "press"):
            instant_keys += 1
    total_key_events = len(dwells) + instant_keys
    if dwells:
        rep.dwell_median_ms = round(statistics.median(dwells), 2)
        if rep.dwell_median_ms < 15.0:
            rep.warnings.append(f"unnaturally short key dwell ({rep.dwell_median_ms}ms)")
    if total_key_events > 0:
        zero_cnt = instant_keys + sum(1 for d in dwells if d < 5.0)
        rep.zero_dwell_ratio = round(zero_cnt / total_key_events, 4)
        if dwells and rep.zero_dwell_ratio > max_zero_dwell_ratio:
            rep.warnings.append(
                f"high zero-dwell key ratio ({rep.zero_dwell_ratio:.0%} > {max_zero_dwell_ratio:.0%})"
            )

    click_pts = []
    last_xy = None
    for _, kind, val in trace:
        if kind == "move":
            last_xy = val
        elif kind == "mouse_down" and last_xy is not None:
            click_pts.append(last_xy)
    if len(click_pts) >= 5:
        mx = statistics.mean(p[0] for p in click_pts)
        my = statistics.mean(p[1] for p in click_pts)
        rep.click_spread_px = round(
            statistics.mean(math.hypot(p[0] - mx, p[1] - my) for p in click_pts), 2
        )

    if baseline_speeds and speeds:
        rep.ks_speed_stat, rep.ks_speed_pvalue = ks_2samp(speeds, baseline_speeds)

    return rep
