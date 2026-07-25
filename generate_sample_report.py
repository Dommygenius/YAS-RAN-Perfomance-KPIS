"""
Build a browser sample of the migration performance email
(so you can see greeting, Observations, and charts before sending).
"""

from __future__ import annotations

import base64
import os
import webbrowser
from typing import Any, Dict, Optional

import config
from charts import build_all_charts, chart_cid
from email_builder import build_email_html, format_greeting
from generate_sample_charts import SAMPLE_SITES, _synth_df


def _embed_charts_as_data_uri(html: str, charts_by_tech: dict) -> str:
    """Replace cid: chart references with inline base64 images for browser preview."""
    out = html
    for tech in ("2G", "3G", "4G", "5G"):
        for idx, (_spec, png) in enumerate(charts_by_tech.get(tech, [])):
            cid = chart_cid(tech, idx)
            b64 = base64.b64encode(png).decode("ascii")
            out = out.replace(f"cid:{cid}", f"data:image/png;base64,{b64}")
    return out


def build_sample_report(
    *,
    tag_name: str = "",
    comment: str = "",
    package: Optional[Dict[str, Any]] = None,
) -> str:
    out_dir = os.path.join(config.REPORTS_DIR, "samples")
    os.makedirs(out_dir, exist_ok=True)

    using_real = bool(package and package.get("charts"))
    if using_real:
        charts = package["charts"]
        form = package["form"]
        sites = form["sites"]
        date_from = form["date_from"]
        date_to = form["date_to"]
        banner_title = "REAL DATA PREVIEW"
        banner_detail = (
            "Charts and comments from your last <strong>Analyze KPIs</strong> run — "
            "this matches what Confirm &amp; Send will use."
        )
    else:
        df = _synth_df()
        charts = build_all_charts(df, save_dir=out_dir, required_sites=SAMPLE_SITES)
        sites = list(SAMPLE_SITES)
        date_from = "2026-07-01"
        date_to = "2026-07-14"
        banner_title = "SAMPLE PREVIEW"
        banner_detail = (
            "Dummy data for layout only. Click <strong>Analyze KPIs</strong> first, "
            "then open sample again to see your real charts."
        )

    comment = (comment or "").strip() or (
        "DAR278 was highly impacted by poor 4G call setup after migration at 10:00 (avg 84.40%).\n"
        "MWZ121 was highly impacted by poor 4G call setup after migration at 10:00 (avg 84.90%)."
    )
    greeting = format_greeting(tag_name or config.DEFAULT_GREETING_NAME)
    html = build_email_html(
        sites=sites,
        date_from=date_from,
        date_to=date_to,
        comment=comment,
        charts_by_tech=charts,
        scorecard_html="",
        greeting=greeting,
    )
    html = _embed_charts_as_data_uri(html, charts)

    banner = (
        "<div style='margin:0 0 14px; padding:10px 12px; background:#fff7ed; "
        "border:1px solid #fdba74; border-radius:6px; font-family:Calibri,Arial,sans-serif; "
        "font-size:13px; color:#9a3412;'>"
        f"<strong>{banner_title}</strong> — {banner_detail} "
        f"Subject: <em>{config.DEFAULT_SUBJECT}</em>"
        "</div>"
    )
    html = html.replace("<div style=\"padding:12px 8px;", banner + "<div style=\"padding:12px 8px;", 1)

    out_path = os.path.join(out_dir, "sample_report.html")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out_path


def main() -> str:
    out_path = build_sample_report()
    print(f"OK  {out_path}")
    print(f"Subject: {config.DEFAULT_SUBJECT}")
    print(f"Greeting: {format_greeting(config.DEFAULT_GREETING_NAME)}")
    try:
        webbrowser.open(out_path)
    except Exception as exc:
        print(f"Open browser manually: {out_path} ({exc})")
    return out_path


if __name__ == "__main__":
    main()
