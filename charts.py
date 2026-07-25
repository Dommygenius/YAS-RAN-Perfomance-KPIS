"""
Excel-style multi-RBS KPI charts (plain — no field-button boxes).

  - Plain KPI title top-left
  - Dual X axis: hour_id labels + DATE_ID blocks with vertical dividers
  - Thick smoothed lines per site
  - RBS legend on the right (all sites, no box)
"""

from __future__ import annotations

import io
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.ticker import MultipleLocator

import config

LOGGER = logging.getLogger("ran_kpi.charts")

# Crisp rendering for email PNGs
plt.rcParams.update(
    {
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.facecolor": "white",
        "savefig.edgecolor": "none",
        "savefig.bbox": "tight",
        "lines.antialiased": True,
        "patch.antialiased": True,
        "text.antialiased": True,
        "path.simplify": True,
        "path.simplify_threshold": 0.05,
        "axes.unicode_minus": False,
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "Calibri", "DejaVu Sans", "sans-serif"],
        "font.size": 11,
        "axes.titlesize": 14,
        "axes.labelsize": 11,
        "xtick.labelsize": 10,
        "ytick.labelsize": 11,
        "legend.fontsize": 10,
        "figure.dpi": 100,
    }
)

try:
    from scipy.interpolate import make_interp_spline

    _HAS_SCIPY = True
except Exception:  # pragma: no cover
    _HAS_SCIPY = False

# Excel-like palette (DAR262 blue / DAR387 orange / LND272 green first)
RBS_COLORS = [
    "#1f4e79",
    "#ed7d31",
    "#1e6823",
    "#7030A0",
    "#C00000",
    "#00B0F0",
    "#FFC000",
    "#5B9BD5",
    "#A5A5A5",
    "#9E480E",
    "#548235",
    "#264478",
    "#C65911",
    "#70AD47",
    "#4472C4",
    "#92D050",
    "#F4B183",
    "#833C0C",
]

HOUR_TICKS = (0, 5, 10, 15, 20)
SPLINE_POINTS_PER_SEGMENT = 120
LINE_WIDTH = getattr(config, "CHART_LINE_WIDTH", 2.6)
ISSUE_LINE_WIDTH = getattr(config, "CHART_ISSUE_LINE_WIDTH", 3.4)
ISSUE_DIP_THRESHOLD = getattr(config, "CHART_ISSUE_DIP_THRESHOLD", 1.5)


@dataclass(frozen=True)
class ChartSpec:
    tech: str
    title: str
    column: str
    ylabel: str = ""


# All KPIs from reference SQL script — same order as SELECT list (35 KPI columns)
FULL_CHART_SPECS: List[ChartSpec] = [
    # 2G
    ChartSpec("2G", "2G Avail", "2G_Avail", "%"),
    ChartSpec("2G", "2G CSSR", "2G_CSSR", "%"),
    ChartSpec("2G", "TCH Acc Rate", "TCH_ACC_RATE", "%"),
    ChartSpec("2G", "SDCCH Acc Rate", "SDCCH_ACC_RATE", "%"),
    ChartSpec("2G", "TCH Cong", "TCH_CONG", "%"),
    ChartSpec("2G", "SDCCH Cong", "SDCCH_CONG", "%"),
    ChartSpec("2G", "TCH Drop", "TCH_DROP", "%"),
    ChartSpec("2G", "SDCCH Drop", "SDCCH_DROP", "%"),
    ChartSpec("2G", "SDCCH Traffic", "SDCCH_TRAFFIC", "Erl"),
    ChartSpec("2G", "TCH Traffic", "TCH_TRAFFIC", "Erl"),
    ChartSpec("2G", "Total SMS", "TOT_SMS", "Count"),
    # 3G
    ChartSpec("3G", "3G Avail", "3G_Avail", "%"),
    ChartSpec("3G", "3G CSSR", "3G_CSSR_SR", "%"),
    ChartSpec("3G", "HS RAB DR", "HS_RAB_DR", "%"),
    ChartSpec("3G", "3G Call Drop", "3G_CALL_DROP", "%"),
    ChartSpec("3G", "IUB Rejection DL", "Iub_rejection_DL", "Ratio"),
    ChartSpec("3G", "IUB Rejection UL", "Iub_rejection_UL", "Ratio"),
    ChartSpec("3G", "DCH Frames Too Late", "DCH_FramesTooLate", "%"),
    ChartSpec("3G", "3G User Thrput", "3G_User_Thrput_Kbps", "Kbps"),
    ChartSpec("3G", "CS Voice Erlang 3G", "CS_VOICE_ERL_3G", "Erl"),
    ChartSpec("3G", "Total Vol MB 3G", "TOT_VOL_MB_3G", "MB"),
    # 4G
    ChartSpec("4G", "4G Avail", "4G_Avail", "%"),
    ChartSpec("4G", "4G CSSR", "CSSR_4G", "%"),
    ChartSpec("4G", "ERAB SR", "ERAB_SR", "%"),
    ChartSpec("4G", "ERAB DR", "ERAB_DR", "%"),
    ChartSpec("4G", "UE UL Thrput", "UE_UL_Thrput_Mbps", "Mbps"),
    ChartSpec("4G", "UE DL Thrput", "UE_DL_Thrput_Mbps", "Mbps"),
    ChartSpec("4G", "Total Data Vol MB 4G", "TOT_DATA_VOL_MB_4G", "MB"),
    # 5G
    ChartSpec("5G", "5G Avail", "5G_Avail", "%"),
    ChartSpec("5G", "5G Sess SR", "5G_Sess_SR", "%"),
    ChartSpec("5G", "5G Ses DR", "5G_Ses_DR", "%"),
    ChartSpec("5G", "5G Tot Data Vol GB", "5G_Tot_Data_Vol_GB", "GB"),
    ChartSpec("5G", "UL Thrput", "UL_thrput_Mbps", "Mbps"),
    ChartSpec("5G", "DL Thrput", "DL_thrput_Mbps", "Mbps"),
    ChartSpec("5G", "DL Max Actv Users", "DL_Max_Actv_Users", "Users"),
]

# Short migration subset (Avail/CSSR/IUB/SR only) — optional via config
MIGRATION_CHART_SPECS: List[ChartSpec] = [
    spec for spec in FULL_CHART_SPECS
    if spec.column in {
        "2G_Avail", "2G_CSSR",
        "3G_Avail", "3G_CSSR_SR", "Iub_rejection_DL", "Iub_rejection_UL",
        "4G_Avail", "CSSR_4G", "ERAB_SR",
        "5G_Avail", "5G_Sess_SR",
    }
]

# Default: every KPI from the script
CHART_SPECS = FULL_CHART_SPECS


def _series_has_data(
    df: pd.DataFrame,
    column: str,
    required_sites: Optional[Sequence[str]] = None,
) -> bool:
    if column not in df.columns:
        return False
    work = df
    if required_sites:
        sites = {str(s).strip().upper() for s in required_sites if str(s).strip()}
        if sites and "RBS" in work.columns:
            work = work[work["RBS"].astype(str).str.upper().isin(sites)]
    return bool(pd.to_numeric(work[column], errors="coerce").notna().any())


def prepare_timeline(df: pd.DataFrame) -> pd.DataFrame:
    work = df.copy()
    work["DATE_ID"] = pd.to_datetime(work["DATE_ID"], errors="coerce")
    work["hour_id"] = pd.to_numeric(work["hour_id"], errors="coerce").fillna(0).astype(int)
    work = work.dropna(subset=["DATE_ID"])
    timeline = (
        work[["DATE_ID", "hour_id"]]
        .drop_duplicates()
        .sort_values(["DATE_ID", "hour_id"])
        .reset_index(drop=True)
    )
    timeline["t_idx"] = np.arange(len(timeline), dtype=float)
    timeline["date_label"] = [
        f"{pd.Timestamp(d).month}/{pd.Timestamp(d).day}/{pd.Timestamp(d).year}"
        for d in timeline["DATE_ID"]
    ]
    return timeline


def _all_sites(df: pd.DataFrame) -> List[str]:
    sites = (
        df["RBS"]
        .astype(str)
        .str.strip()
        .str.upper()
        .replace({"NAN": np.nan, "NONE": np.nan, "NULL": np.nan, "": np.nan})
        .dropna()
        .unique()
        .tolist()
    )
    return sorted(sites)


def _pivot_rbs_series(
    df: pd.DataFrame,
    column: str,
    timeline: pd.DataFrame,
    sites: Sequence[str],
) -> Dict[str, np.ndarray]:
    work = df.copy()
    work["DATE_ID"] = pd.to_datetime(work["DATE_ID"], errors="coerce")
    work["hour_id"] = pd.to_numeric(work["hour_id"], errors="coerce").fillna(0).astype(int)
    work["RBS"] = work["RBS"].astype(str).str.strip().str.upper()
    work[column] = pd.to_numeric(work[column], errors="coerce")
    work = work.dropna(subset=["DATE_ID", "RBS"])

    key = timeline[["DATE_ID", "hour_id"]].copy()
    key["DATE_ID"] = pd.to_datetime(key["DATE_ID"], errors="coerce")

    series: Dict[str, np.ndarray] = {}
    for rbs in sites:
        grp = work[work["RBS"] == rbs]
        if grp.empty:
            series[rbs] = np.full(len(timeline), np.nan, dtype=float)
            continue
        g = grp.groupby(["DATE_ID", "hour_id"], as_index=False)[column].mean()
        joined = key.merge(g, on=["DATE_ID", "hour_id"], how="left")
        series[rbs] = joined[column].to_numpy(dtype=float)
    return series


def _contiguous_segments(y: np.ndarray) -> List[Tuple[np.ndarray, np.ndarray]]:
    segments: List[Tuple[np.ndarray, np.ndarray]] = []
    xs: List[float] = []
    ys: List[float] = []
    for i, v in enumerate(y):
        if np.isfinite(v):
            xs.append(float(i))
            ys.append(float(v))
        else:
            if xs:
                segments.append((np.asarray(xs), np.asarray(ys)))
            xs, ys = [], []
    if xs:
        segments.append((np.asarray(xs), np.asarray(ys)))
    return segments


def _smooth_segment(xs: np.ndarray, ys: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    if len(xs) <= 1:
        return xs, ys
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    uniq_x, idx = np.unique(xs, return_index=True)
    uniq_y = ys[idx]
    if len(uniq_x) < 2:
        return uniq_x, uniq_y

    n_dense = max(SPLINE_POINTS_PER_SEGMENT, len(uniq_x) * 6)
    x_dense = np.linspace(float(uniq_x[0]), float(uniq_x[-1]), n_dense)

    if _HAS_SCIPY:
        try:
            k = min(3, len(uniq_x) - 1)
            y_dense = make_interp_spline(uniq_x, uniq_y, k=k)(x_dense)
            return x_dense, y_dense
        except Exception:
            pass
    return x_dense, np.interp(x_dense, uniq_x, uniq_y)


def _plot_smooth_site(
    ax,
    y: np.ndarray,
    color: str,
    *,
    zorder: int = 2,
    linewidth: float = LINE_WIDTH,
) -> List[float]:
    collected: List[float] = []
    for xs, ys in _contiguous_segments(y):
        if len(xs) == 1:
            ax.plot(xs, ys, "o", color=color, markersize=4, zorder=zorder + 1)
            collected.append(float(ys[0]))
            continue
        x_dense, y_dense = _smooth_segment(xs, ys)
        ax.plot(
            x_dense,
            y_dense,
            color=color,
            linewidth=linewidth,
            antialiased=True,
            solid_capstyle="round",
            solid_joinstyle="round",
            zorder=zorder,
            alpha=0.96,
        )
        collected.extend(float(v) for v in y_dense if np.isfinite(v))
    return collected


def _is_high_percent_kpi(spec: ChartSpec) -> bool:
    """Avail / CSSR / SR — typically sit near 100%."""
    col = spec.column
    return any(
        col == s or col.endswith(s)
        for s in (
            "2G_Avail", "3G_Avail", "4G_Avail", "5G_Avail",
            "2G_CSSR", "3G_CSSR_SR", "CSSR_4G", "ERAB_SR", "5G_Sess_SR",
            "TCH_ACC_RATE", "SDCCH_ACC_RATE",
        )
    )


def _is_percent_kpi(spec: ChartSpec) -> bool:
    return spec.ylabel == "%" or _is_high_percent_kpi(spec) or any(
        spec.column.endswith(s) or spec.column == s
        for s in (
            "ERAB_DR", "_DR", "CONG", "DROP", "HS_RAB_DR", "5G_Ses_DR",
            "DCH_FramesTooLate", "3G_CALL_DROP",
            "Iub_rejection_DL", "Iub_rejection_UL",
        )
    )


def _nice_ticks(lo: float, hi: float, target: int = 6) -> List[float]:
    """Build readable tick marks between lo and hi."""
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        return [lo, hi]
    span = hi - lo
    raw = span / max(target - 1, 1)
    if raw <= 0:
        return [lo, hi]
    # Round step to 1 / 2 / 5 * 10^n
    exp = np.floor(np.log10(raw))
    base = raw / (10 ** exp)
    if base <= 1.5:
        step = 1.0 * (10 ** exp)
    elif base <= 3.5:
        step = 2.0 * (10 ** exp)
    elif base <= 7.5:
        step = 5.0 * (10 ** exp)
    else:
        step = 10.0 * (10 ** exp)
    start = np.floor(lo / step) * step
    ticks = list(np.arange(start, hi + step * 0.5, step))
    return [float(t) for t in ticks if lo - step * 0.01 <= t <= hi + step * 0.01]


def _y_limits(values: Sequence[float], *, percent_like: bool, high_percent: bool = False) -> Tuple[float, float, List[float]]:
    """
    Auto-scale Y so dips and low-range KPIs are visible.
    Lower bound is always 0 (never negative).
    """
    y_min = float(np.nanmin(values))
    y_max = float(np.nanmax(values))
    if not np.isfinite(y_min) or not np.isfinite(y_max):
        return 0.0, 1.0, [0.0, 1.0]

    lo = 0.0  # all KPI charts begin at 0

    # Near-100% KPIs — readable band from 0 up past 100
    if high_percent and y_min >= 70 and y_max <= 105:
        return 0.0, 105.0, [0, 20, 40, 60, 80, 100]

    # Deep Avail/CSSR dip — from 0 up with headroom above max
    if high_percent and y_max <= 120:
        hi = min(110.0, max(y_max * 1.05 + 2.0, 105.0 if y_max >= 90 else y_max + 5.0))
        hi = max(hi, 5.0)
        return lo, hi, _nice_ticks(lo, hi)

    # Low-range % / ratios (IUB, cong, drop) — 0 to data max + pad
    if percent_like and not high_percent:
        pad = max((y_max - 0.0) * 0.12, max(abs(y_max) * 0.08, 0.05))
        hi = max(y_max + pad, 0.5)
        return lo, hi, _nice_ticks(lo, hi)

    # Throughput / traffic / volume — 0 to max + pad
    pad = max(y_max * 0.12 if y_max > 0 else 0.05, 0.02)
    hi = max(y_max + pad, 1.0)
    return lo, hi, _nice_ticks(lo, hi)


def _draw_excel_dual_axis(
    ax,
    timeline: pd.DataFrame,
    y_lo: float,
    y_hi: float,
    *,
    draw_day_boxes: bool = False,
) -> None:
    """Hour labels on ticks + date labels below (plain — no square grid boxes)."""
    n = len(timeline)
    if n == 0:
        return

    hour_positions: List[float] = []
    hour_labels: List[str] = []
    for i, hr in enumerate(timeline["hour_id"].tolist()):
        if int(hr) in HOUR_TICKS:
            hour_positions.append(float(i))
            hour_labels.append(str(int(hr)))
    if not hour_positions:
        step = max(1, n // 20)
        hour_positions = [float(i) for i in range(0, n, step)]
        hour_labels = [str(int(timeline.iloc[int(i)]["hour_id"])) for i in hour_positions]

    ax.set_xticks(hour_positions)
    ax.set_xticklabels(hour_labels, fontsize=10, color="#1a1a1a")
    ax.tick_params(axis="x", length=0, pad=3)

    dates = pd.to_datetime(timeline["DATE_ID"])
    day_starts: List[int] = []
    for i, d in enumerate(dates):
        if i == 0 or d.date() != dates.iloc[i - 1].date():
            day_starts.append(i)
    day_starts.append(n)

    date_y = y_lo - (y_hi - y_lo) * 0.10

    for j in range(len(day_starts) - 1):
        start = day_starts[j]
        end = day_starts[j + 1] - 1
        center = start + (end - start) / 2.0
        if draw_day_boxes:
            ax.axvline(x=start - 0.5, color="#c0c0c0", linewidth=0.9, ymin=0, ymax=1, zorder=0)
        label = timeline.iloc[start]["date_label"]
        ax.text(
            center,
            date_y,
            label,
            ha="center",
            va="top",
            fontsize=10,
            color="#1a1a1a",
            clip_on=False,
        )


def render_chart_png(
    df: pd.DataFrame,
    spec: ChartSpec,
    *,
    width: Optional[float] = None,
    height: Optional[float] = None,
    required_sites: Optional[Sequence[str]] = None,
) -> Optional[bytes]:
    if df is None or getattr(df, "empty", True):
        return None
    if "RBS" not in df.columns or "DATE_ID" not in df.columns:
        return None
    if not _series_has_data(df, spec.column, required_sites):
        return None

    if width is None:
        width = float(getattr(config, "CHART_FIG_WIDTH", 15.5))
    if height is None:
        height = float(getattr(config, "CHART_FIG_HEIGHT", 6.2))

    fig = None
    try:
        timeline = prepare_timeline(df)
        if timeline.empty:
            return None

        if required_sites:
            sites = list(dict.fromkeys(str(s).strip().upper() for s in required_sites if str(s).strip()))
        else:
            sites = _all_sites(df)
        if not sites:
            return None

        series = _pivot_rbs_series(df, spec.column, timeline, sites)
        active = [s for s in sites if np.isfinite(series.get(s, np.array([np.nan]))).any()]
        if not active:
            return None

        n_sites = len(active)
        fig_w = max(width, 14.0 + max(0, n_sites - 8) * 0.22)
        fig_h = max(height, 6.2)

        dpi = int(getattr(config, "EMAIL_CHART_DPI", 200))
        fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=dpi)
        fig.patch.set_facecolor("white")
        ax.set_facecolor("white")
        # Higher internal resolution for sharper vector→raster
        try:
            fig.set_dpi(dpi)
        except Exception:
            pass

        all_y: List[float] = []
        legend_handles: List[Line2D] = []

        # Plot sites with larger dips on top (more visible)
        def _dip_score(rbs: str) -> float:
            y = series[rbs]
            finite = y[np.isfinite(y)]
            if finite.size == 0:
                return 0.0
            return float(np.nanmax(finite) - np.nanmin(finite))

        issue_sites = {rbs for rbs in active if _dip_score(rbs) >= ISSUE_DIP_THRESHOLD}
        plot_order = sorted(active, key=_dip_score)  # calm lines first, dips last (on top)
        color_map = {rbs: RBS_COLORS[i % len(RBS_COLORS)] for i, rbs in enumerate(active)}

        for rbs in plot_order:
            color = color_map[rbs]
            # Slightly thicker for sites with larger swing so dips read clearly
            lw = ISSUE_LINE_WIDTH if rbs in issue_sites else LINE_WIDTH
            vals = _plot_smooth_site(
                ax,
                series[rbs],
                color,
                zorder=2 + int(_dip_score(rbs)),
                linewidth=lw,
            )
            all_y.extend(vals)

        # Legend in original site order (requested list)
        for rbs in active:
            legend_handles.append(
                Line2D([0], [0], color=color_map[rbs], linewidth=LINE_WIDTH, label=rbs)
            )
        for rbs in sites:
            if rbs not in active:
                legend_handles.append(
                    Line2D(
                        [0], [0], color="#bbbbbb", linewidth=1.4,
                        linestyle="--", label=f"{rbs} (no data)",
                    )
                )

        percent_like = _is_percent_kpi(spec)
        high_percent = _is_high_percent_kpi(spec)
        if all_y:
            y_lo, y_hi, y_ticks = _y_limits(
                all_y, percent_like=percent_like, high_percent=high_percent
            )
        else:
            y_lo, y_hi, y_ticks = 0.0, 105.0, [0, 20, 40, 60, 80, 100]

        ax.set_ylim(y_lo, y_hi)
        if y_ticks:
            ax.set_yticks(y_ticks)
        elif percent_like:
            ax.yaxis.set_major_locator(MultipleLocator(5))

        # Plain background — no squared grid
        ax.grid(False)
        ax.set_axisbelow(True)
        for spine in ("top", "right", "left", "bottom"):
            ax.spines[spine].set_visible(False)
        ax.tick_params(axis="y", labelsize=11, colors="#1a1a1a", length=0, pad=5)
        ax.tick_params(axis="x", length=0)

        n = len(timeline)
        ax.set_xlim(0.0, max(float(n - 1), 0.0))
        _draw_excel_dual_axis(ax, timeline, y_lo, y_hi, draw_day_boxes=False)

        ax.set_title(spec.title, fontsize=14, fontweight="bold", loc="left", pad=14, color="#111111")

        legend = ax.legend(
            handles=legend_handles,
            title="RBS",
            loc="center left",
            bbox_to_anchor=(1.01, 0.55),
            frameon=False,
            fontsize=10 if n_sites <= 14 else 9,
            title_fontsize=11,
            borderpad=0.45,
            labelspacing=0.42 if n_sites <= 14 else 0.28,
            handlelength=2.2,
            handletextpad=0.6,
        )
        legend.get_title().set_fontweight("bold")

        fig.subplots_adjust(
            left=0.05,
            right=0.79 if n_sites <= 12 else 0.75,
            top=0.90,
            bottom=0.14,
        )

        buf = io.BytesIO()
        save_kwargs = dict(
            format="png",
            dpi=dpi,
            facecolor="white",
            edgecolor="none",
            bbox_inches="tight",
            pad_inches=0.22,
        )
        compress = int(getattr(config, "CHART_PNG_COMPRESS", 6))
        try:
            fig.savefig(buf, pil_kwargs={"compress_level": compress}, **save_kwargs)
        except TypeError:
            fig.savefig(buf, **save_kwargs)
        buf.seek(0)
        return buf.getvalue()
    except Exception:
        LOGGER.exception("Failed rendering chart %s", spec.title)
        return None
    finally:
        if fig is not None:
            try:
                plt.close(fig)
            except Exception:
                pass
        try:
            plt.close("all")
        except Exception:
            pass


def prepare_chart_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """
    Keep hourly grain (Excel sample style).
    Only downsample hours if the timeline is extremely long (> 14 days * 24).
    """
    if df is None or df.empty:
        return df
    work = df.copy()
    work["DATE_ID"] = pd.to_datetime(work["DATE_ID"], errors="coerce")
    work["hour_id"] = pd.to_numeric(work["hour_id"], errors="coerce").fillna(0).astype(int)
    work = work.dropna(subset=["DATE_ID", "RBS"])
    if work.empty:
        return work

    n_days = int(work["DATE_ID"].dt.normalize().nunique())
    # For very long windows, keep hours 0/5/10/15/20 only (matches Excel tick density)
    if n_days > 10:
        work = work[work["hour_id"].isin(HOUR_TICKS)].copy()
        LOGGER.info("Chart grain: hours %s across %d days (Excel density)", HOUR_TICKS, n_days)
    return work


def build_all_charts(
    df: pd.DataFrame,
    *,
    save_dir: Optional[str] = None,
    required_sites: Optional[Sequence[str]] = None,
    specs: Optional[Sequence[ChartSpec]] = None,
) -> Dict[str, List[Tuple[ChartSpec, bytes]]]:
    """Build charts for email and/or Reports folder (default: all script KPIs)."""
    chart_specs = list(specs or FULL_CHART_SPECS)
    result: Dict[str, List[Tuple[ChartSpec, bytes]]] = {
        "2G": [], "3G": [], "4G": [], "5G": [],
    }
    save_disk = bool(save_dir) and bool(getattr(config, "SAVE_CHARTS_TO_DISK", True))
    if save_disk:
        os.makedirs(save_dir, exist_ok=True)
    if df is None or getattr(df, "empty", True):
        return result

    chart_df = prepare_chart_dataframe(df)
    workers = max(1, int(getattr(config, "PARALLEL_CHART_WORKERS", 4)))

    def _render_one(spec: ChartSpec) -> Optional[tuple[ChartSpec, bytes]]:
        try:
            png = render_chart_png(chart_df, spec, required_sites=required_sites)
        except Exception:
            LOGGER.exception("Chart crash: %s", spec.title)
            return None
        if not png:
            LOGGER.info("Skip chart (no data): %s / %s", spec.tech, spec.column)
            return None
        return spec, png

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_render_one, spec): spec for spec in chart_specs}
        rendered: dict[tuple[str, str], Tuple[ChartSpec, bytes]] = {}
        for fut in as_completed(futures):
            item = fut.result()
            if not item:
                continue
            spec, png = item
            rendered[(spec.tech, spec.column)] = (spec, png)

    # Preserve spec order within each tech (2G → 3G → 4G → 5G)
    for spec in chart_specs:
        item = rendered.get((spec.tech, spec.column))
        if not item:
            continue
        spec, png = item
        result[spec.tech].append((spec, png))
        if save_disk and save_dir:
            path = os.path.join(save_dir, f"{spec.tech}_{re_safe(spec.title)}.png")
            try:
                with open(path, "wb") as fh:
                    fh.write(png)
                LOGGER.info("Saved chart: %s", path)
            except Exception:
                LOGGER.exception("Could not save chart %s", path)

    return result


def re_safe(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text)[:80]


def chart_cid(tech: str, index: int) -> str:
    return f"kpi_{tech.lower()}_{index}@yas.local"
