"""Build and send RAN KPI migration performance email."""

from __future__ import annotations

import logging
import os
import re
import smtplib
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

import config
from charts import ChartSpec, FULL_CHART_SPECS, MIGRATION_CHART_SPECS, build_all_charts, chart_cid
from scorecard import build_site_scorecard, scorecard_to_html, scorecard_to_text

LOGGER = logging.getLogger("ran_kpi.email")


def format_greeting(tag_name: str = "") -> str:
    """Build Ops-style greeting: Hello @Name and Team ,"""
    name = (tag_name or "").strip().lstrip("@").strip() or config.DEFAULT_GREETING_NAME
    return f"Hello @{name} and Team ,"


def _html_escape(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _observations_html(comment: str) -> str:
    """Render comment lines as clean Outlook-style bullets under Observations:."""
    lines = [ln.strip() for ln in (comment or "").splitlines() if ln.strip()]
    if not lines:
        lines = [ln.strip() for ln in config.DEFAULT_OBSERVATIONS.splitlines() if ln.strip()]

    items: List[str] = []
    for ln in lines:
        text = ln
        # Strip leading bullet / dash markers from editable GUI text
        if text.startswith(("•", "-", "*", "–")):
            text = text[1:].strip()
        # Skip a redundant "Observations:" line if pasted into the comment box
        if text.lower().rstrip(":") == "observations":
            continue
        items.append(
            f"<li style='margin:0 0 6px; padding:0; font-size:14px; line-height:1.45; "
            f"color:#111111;'>{_html_escape(text)}</li>"
        )
    if not items:
        return ""
    return (
        "<ul style='margin:8px 0 0 22px; padding:0; list-style-type:disc;'>"
        + "".join(items)
        + "</ul>"
    )


def _greeting_html(greeting: str) -> str:
    """
    Hello @Name and Team ,
    Soft @mention highlight for the primary name (Outlook-like).
    """
    raw = (greeting or "").strip() or f"Hello @{config.DEFAULT_GREETING_NAME} and Team ,"
    # Highlight @Name when present
    if "@" in raw:
        # e.g. Hello @Brenda Emmanuel Godwin and Team ,
        m = re.match(r"^(.*?@)(.+?)(\s+and\s+Team\s*,?\s*)$", raw, flags=re.IGNORECASE)
        if m:
            before, name, after = m.group(1), m.group(2), m.group(3)
            return (
                f"{_html_escape(before)}"
                f"<span style='background:#cce8ff; color:#111111; padding:1px 4px; "
                f"border-radius:3px;'>{_html_escape(name)}</span>"
                f"{_html_escape(after)}"
            )
    return _html_escape(raw)


def _sites_table_html(site_lines: Sequence[str]) -> str:
    items = [(_html_escape((line or "").strip())) for line in site_lines if (line or "").strip()]
    if not items:
        return ""
    joined = ", ".join(items)
    return (
        f"<p style='margin:14px 0 6px; font-size:13px; color:#374151;'>"
        f"<strong>Sites:</strong> {joined}"
        f"</p>"
    )


def _section_html(tech: str, charts: List[Tuple[ChartSpec, bytes]]) -> str:
    if not charts:
        return (
            f"<h3 style='margin:18px 0 8px; font-size:15px; color:#111;'>{tech} KPIs</h3>"
            f"<p style='font-size:12px; color:#6b7280;'>No {tech} data for selected sites/period.</p>"
        )
    blocks = [
        f"<h3 style='margin:18px 0 8px; font-size:15px; color:#111;'>{tech} KPIs</h3>"
    ]
    for idx, (spec, _png) in enumerate(charts):
        cid = chart_cid(tech, idx)
        blocks.append(
            f"<div style='margin:0 0 16px;'>"
            f"<img src='cid:{cid}' alt='{_html_escape(spec.title)}' "
            f"width='{config.EMAIL_CHART_WIDTH}' "
            f"style='display:block; width:100%; max-width:{config.EMAIL_CHART_WIDTH}px; "
            f"height:auto; border:1px solid #e5e7eb; image-rendering:auto;'>"
            f"</div>"
        )
    return "\n".join(blocks)


def build_email_html(
    *,
    sites: Sequence[str],
    date_from: str,
    date_to: str,
    comment: str,
    charts_by_tech: Dict[str, List[Tuple[ChartSpec, bytes]]],
    scorecard_html: str = "",
    greeting: str = "",
) -> str:
    if not (greeting or "").strip():
        greeting = f"Hello @{config.DEFAULT_GREETING_NAME} and Team ,"
    intro = getattr(config, "EMAIL_INTRO", None) or (
        "Please find below the Performance Update after Site Migration "
        "from OSN/ML to IPRAN Routers"
    )
    obs = _observations_html(comment)
    sites_html = _sites_table_html(sites)
    sections = "\n".join(
        _section_html(tech, charts_by_tech.get(tech, []))
        for tech in ("2G", "3G", "4G", "5G")
    )
    return f"""\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta http-equiv="Content-Type" content="text/html; charset=UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>RAN Performance Update</title>
</head>
<body style="margin:0; padding:0; background:#ffffff;
             font-family:Calibri,Arial,'Segoe UI',sans-serif; color:#111111;">
  <div style="padding:12px 8px; max-width:1120px;">
    <p style="margin:0 0 14px; font-size:15px; line-height:1.5;">
      {_greeting_html(greeting)}
    </p>

    <p style="margin:0 0 16px; font-size:15px; line-height:1.5;">
      {_html_escape(intro)}
    </p>

    <p style="margin:0 0 0; font-size:15px; line-height:1.5; font-weight:700;">
      Observations:
    </p>
    {obs}

    {sites_html}

    {scorecard_html if scorecard_html else ""}

    <p style="margin:20px 0 8px; font-size:15px; font-weight:700; color:#111;">
      KPI charts
    </p>

    {sections}

    <p style="margin:22px 0 0; font-size:14px; line-height:1.5;">
      Regards,<br>YAS Huawei MS - NPM Automation
    </p>
  </div>
</body>
</html>
"""


def build_email_text(
    *,
    sites: Sequence[str],
    date_from: str,
    date_to: str,
    comment: str,
    scorecard_text: str = "",
    greeting: str = "",
) -> str:
    if not (greeting or "").strip():
        greeting = f"Hello @{config.DEFAULT_GREETING_NAME} and Team ,"
    intro = getattr(config, "EMAIL_INTRO", None) or (
        "Please find below the Performance Update after Site Migration "
        "from OSN/ML to IPRAN Routers"
    )
    obs_lines = [ln.strip() for ln in (comment or config.DEFAULT_OBSERVATIONS).splitlines() if ln.strip()]
    obs_block = "\n".join(f"- {ln.lstrip('•-* ').strip()}" for ln in obs_lines)
    site_list = "\n".join(f"  - {s}" for s in sites if s.strip())
    return (
        f"{greeting}\n\n"
        f"{intro}\n\n"
        f"Observations:\n{obs_block}\n\n"
        f"Period: {date_from} to {date_to}\n"
        f"Sites:\n{site_list}\n\n"
        f"{scorecard_text}\n"
        "KPI charts for 2G / 3G / 4G / 5G are included in the HTML version of this email.\n"
    )


def save_excel(df: pd.DataFrame, path: str) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    df.to_excel(path, index=False)
    return path


def send_kpi_email(
    *,
    subject: str,
    to_emails: Sequence[str],
    cc_emails: Sequence[str],
    html_body: str,
    text_body: str,
    charts_by_tech: Dict[str, List[Tuple[ChartSpec, bytes]]],
    attachment_path: Optional[str] = None,
    dry_run: bool = False,
) -> None:
    if not to_emails:
        raise ValueError("No TO recipients configured.")

    msg = EmailMessage()
    msg["From"] = formataddr((config.FROM_NAME, config.FROM_EMAIL))
    msg["To"] = ", ".join(to_emails)
    if cc_emails:
        msg["Cc"] = ", ".join(cc_emails)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    html_part = msg.get_payload()[-1]
    for tech in ("2G", "3G", "4G", "5G"):
        for idx, (_spec, png) in enumerate(charts_by_tech.get(tech, [])):
            html_part.add_related(
                png,
                maintype="image",
                subtype="png",
                cid=chart_cid(tech, idx),
            )

    if attachment_path and os.path.isfile(attachment_path):
        if getattr(config, "INCLUDE_EXCEL_ATTACHMENT", True):
            with open(attachment_path, "rb") as fh:
                data = fh.read()
            filename = os.path.basename(attachment_path)
            msg.add_attachment(
                data,
                maintype="application",
                subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                filename=filename,
            )
        else:
            LOGGER.info("Excel attachment skipped (INCLUDE_EXCEL_ATTACHMENT=False)")

    all_rcpt = list(dict.fromkeys(list(to_emails) + list(cc_emails)))
    LOGGER.info(
        "Email ready | TO=%d CC=%d | subject=%s | dry_run=%s",
        len(to_emails),
        len(cc_emails),
        subject,
        dry_run,
    )

    if dry_run:
        preview = os.path.join(
            config.REPORTS_DIR,
            f"preview_{datetime.now().strftime('%Y%m%d_%H%M%S')}.eml",
        )
        os.makedirs(config.REPORTS_DIR, exist_ok=True)
        with open(preview, "wb") as fh:
            fh.write(bytes(msg))
        LOGGER.info("DRY RUN — message saved: %s", preview)
        return

    last_error: Optional[Exception] = None
    endpoints = list(config.SMTP_ENDPOINTS)
    for host, port in endpoints:
        try:
            LOGGER.info("SMTP send via %s:%d", host, port)
            with smtplib.SMTP(host, port, timeout=config.SMTP_TIMEOUT, local_hostname="localhost") as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(config.SMTP_USER, config.SMTP_PASS)
                server.send_message(msg, from_addr=config.FROM_EMAIL, to_addrs=all_rcpt)
            LOGGER.info("Email sent via %s:%d to %d recipient(s).", host, port, len(all_rcpt))
            return
        except Exception as exc:
            last_error = exc
            LOGGER.warning("SMTP failed %s:%d: %s", host, port, exc)
    raise RuntimeError(f"SMTP send failed: {last_error}") from last_error


def prepare_report_package(
    raw_df: pd.DataFrame,
    agg_df: pd.DataFrame,
    *,
    stamp: Optional[str] = None,
    required_sites: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, List[Tuple[ChartSpec, bytes]]], Optional[str], Optional[pd.DataFrame]]:
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    charts_dir = os.path.join(config.CHARTS_DIR, stamp)

    charts: Dict[str, List[Tuple[ChartSpec, bytes]]] = {
        "2G": [], "3G": [], "4G": [], "5G": [],
    }
    scorecard = None
    try:
        if required_sites:
            scorecard = build_site_scorecard(raw_df, required_sites, which="latest")
        chart_source = raw_df if raw_df is not None and not raw_df.empty else agg_df
        if chart_source is not None and not chart_source.empty:
            email_specs = (
                MIGRATION_CHART_SPECS
                if getattr(config, "EMAIL_USE_MIGRATION_CHARTS_ONLY", False)
                else FULL_CHART_SPECS
            )
            # All script KPI charts — email + Reports/charts/<stamp>/
            charts = build_all_charts(
                chart_source,
                save_dir=charts_dir,
                required_sites=required_sites,
                specs=email_specs,
            )
    except Exception:
        LOGGER.exception("Chart/scorecard build failed — continuing.")

    xlsx_path = None
    if raw_df is not None and not raw_df.empty:
        xlsx_path = os.path.join(config.REPORTS_DIR, f"RAN_KPI_{stamp}.xlsx")
        os.makedirs(config.REPORTS_DIR, exist_ok=True)
        try:
            with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
                raw_df.to_excel(writer, sheet_name="Hourly_Site", index=False)
                if scorecard is not None and not scorecard.empty:
                    scorecard.to_excel(writer, sheet_name="Site_Scorecard", index=False)
                if agg_df is not None and not agg_df.empty:
                    agg_df.to_excel(writer, sheet_name="Chart_Aggregate", index=False)
            LOGGER.info("Excel saved: %s", xlsx_path)
        except Exception:
            LOGGER.exception("Excel export failed.")
            xlsx_path = None

    return charts, xlsx_path, scorecard
