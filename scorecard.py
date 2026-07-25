"""Per-site performance scorecard — every listed site visible with key KPIs."""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

LOGGER = logging.getLogger("ran_kpi.scorecard")

# Columns shown in email scorecard (must exist in KPI query output when available)
SCORECARD_KPIS = [
    ("2G_Avail", "2G Avail"),
    ("2G_CSSR", "2G CSSR"),
    ("3G_Avail", "3G Avail"),
    ("3G_CSSR_SR", "3G CSSR"),
    ("4G_Avail", "4G Avail"),
    ("CSSR_4G", "4G CSSR"),
    ("ERAB_SR", "ERAB SR"),
    ("ERAB_DR", "ERAB DR"),
    ("5G_Avail", "5G Avail"),
    ("5G_Sess_SR", "5G Sess SR"),
]


def _fmt_cell(value: object) -> str:
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return "-"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "-"
    if not np.isfinite(v):
        return "-"
    if abs(v) >= 100:
        return f"{v:.1f}"
    return f"{v:.2f}"


def build_site_scorecard(
    df: pd.DataFrame,
    site_ids: Sequence[str],
    *,
    which: str = "latest",  # latest day mean, or period mean
) -> pd.DataFrame:
    """
    One row per requested site_id with key KPI averages.
    Sites with no data still appear (NaN / '-').
    """
    requested = [str(s).strip().upper() for s in site_ids if str(s).strip()]
    requested = list(dict.fromkeys(requested))
    if not requested:
        return pd.DataFrame()

    cols = [c for c, _ in SCORECARD_KPIS]
    empty = pd.DataFrame({"SITE": requested})
    for c in cols:
        empty[c] = np.nan

    if df is None or df.empty or "RBS" not in df.columns:
        return empty

    work = df.copy()
    work["RBS"] = work["RBS"].astype(str).str.strip().str.upper()
    work["DATE_ID"] = pd.to_datetime(work["DATE_ID"], errors="coerce")
    for c in cols:
        if c in work.columns:
            work[c] = pd.to_numeric(work[c], errors="coerce")

    if which == "latest" and work["DATE_ID"].notna().any():
        last = work["DATE_ID"].max()
        work = work[work["DATE_ID"] == last]
        period_label = pd.Timestamp(last).strftime("%Y-%m-%d")
    else:
        period_label = "period"

    present = [c for c in cols if c in work.columns]
    if not present:
        out = empty.copy()
        out.insert(1, "PERIOD", period_label)
        return out

    agg = work.groupby("RBS", as_index=False)[present].mean()
    agg = agg.rename(columns={"RBS": "SITE"})

    out = pd.DataFrame({"SITE": requested})
    out = out.merge(agg, on="SITE", how="left")
    out.insert(1, "PERIOD", period_label)
    for c in cols:
        if c not in out.columns:
            out[c] = np.nan
    return out[["SITE", "PERIOD"] + cols]


def scorecard_to_html(scorecard: pd.DataFrame) -> str:
    """HTML table — one row per site so performance of ALL sites is readable."""
    if scorecard is None or scorecard.empty:
        return "<p style='font-size:12px;color:#6b7280;'>No site scorecard data.</p>"

    period = ""
    if "PERIOD" in scorecard.columns and len(scorecard):
        period = str(scorecard["PERIOD"].iloc[0])

    headers = ["SITE"] + [label for _, label in SCORECARD_KPIS]
    th = "".join(
        f"<th style='padding:6px 7px; background:#0f3d5c; color:#fff; border:1px solid #0f3d5c; "
        f"font-size:10px; text-align:center; white-space:nowrap;'>{h}</th>"
        for h in headers
    )

    body_rows = []
    for i, row in scorecard.iterrows():
        bg = "#ffffff" if i % 2 == 0 else "#f3f6f9"
        cells = [
            f"<td style='padding:6px 7px; border:1px solid #d1d5db; font-size:11px; "
            f"font-weight:700; color:#111; white-space:nowrap;'>{row['SITE']}</td>"
        ]
        for col, _label in SCORECARD_KPIS:
            cells.append(
                f"<td style='padding:6px 7px; border:1px solid #d1d5db; font-size:11px; "
                f"text-align:right; color:#111;'>{_fmt_cell(row.get(col))}</td>"
            )
        body_rows.append(
            f"<tr style='background:{bg};'>" + "".join(cells) + "</tr>"
        )

    return f"""
<div style="margin:12px 0 16px;">
  <p style="margin:0 0 6px; font-size:14px; font-weight:700; color:#111;">
    Site performance summary{f' — {period}' if period else ''} (all listed sites)
  </p>
  <p style="margin:0 0 8px; font-size:11px; color:#5b6b7c;">
    Daily average for the latest day in the selected period. "-" means no data for that RAT/site.
  </p>
  <table role="presentation" cellpadding="0" cellspacing="0" border="0"
         style="border-collapse:collapse; width:100%; max-width:980px;">
    <tr>{th}</tr>
    {''.join(body_rows)}
  </table>
</div>
""".strip()


def scorecard_to_text(scorecard: pd.DataFrame) -> str:
    if scorecard is None or scorecard.empty:
        return "Site performance: (no data)\n"
    lines = ["Site performance summary (all listed sites):"]
    for _, row in scorecard.iterrows():
        parts = [f"{row['SITE']}"]
        for col, label in SCORECARD_KPIS:
            parts.append(f"{label}={_fmt_cell(row.get(col))}")
        lines.append("  " + " | ".join(parts))
    return "\n".join(lines) + "\n"
