"""
Auto-detect KPI impact AFTER migration activity only.

Charts may show a multi-day window for context, but Observations/comments
only evaluate hours from activity start (date + hour, default 00:00).
Pre-activity / days-back dips are ignored for commenting — they are not
migration impact.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

import config

LOGGER = logging.getLogger("ran_kpi.analysis")


@dataclass(frozen=True)
class KpiRule:
    column: str
    label: str
    tech: str
    higher_is_better: bool
    abs_threshold: float
    rel_threshold: float = 0.0
    dip_vs_baseline: float = 0.0


# Observations/comments — Avail & CSSR/SR only (NOT IUB — charts only)
KPI_RULES: List[KpiRule] = [
    KpiRule("2G_Avail", "2G Availability", "2G", True, abs_threshold=0.8, dip_vs_baseline=2.0),
    KpiRule("2G_CSSR", "2G CSSR", "2G", True, abs_threshold=1.0, dip_vs_baseline=3.0),
    KpiRule("3G_Avail", "3G Availability", "3G", True, abs_threshold=0.8, dip_vs_baseline=1.5),
    KpiRule("3G_CSSR_SR", "3G CSSR/SR", "3G", True, abs_threshold=1.0, dip_vs_baseline=3.0),
    KpiRule("4G_Avail", "4G Availability", "4G", True, abs_threshold=0.8, dip_vs_baseline=2.0),
    KpiRule("CSSR_4G", "4G CSSR", "4G", True, abs_threshold=1.0, dip_vs_baseline=3.0),
    KpiRule("ERAB_SR", "ERAB Setup Success", "4G", True, abs_threshold=0.5, dip_vs_baseline=1.5),
    KpiRule("5G_Avail", "5G Availability", "5G", True, abs_threshold=0.8, dip_vs_baseline=2.0),
    KpiRule("5G_Sess_SR", "5G Sess / ENDC Setup SR", "5G", True, abs_threshold=1.0, dip_vs_baseline=3.0),
]


@dataclass
class Finding:
    site: str
    kpi: str
    tech: str
    kind: str  # "dip" | "spike" | "deep"
    recent: float
    baseline: float
    delta: float
    when: str
    detail: str
    severity: str = "normal"  # normal | minor | high | critical

    def as_bullet(self) -> str:
        return self.detail

    def short_bullet(self) -> str:
        """Plain English — escalates by severity."""
        return _plain_comment(self)


def _severity_limits() -> tuple[float, float, float]:
    return (
        float(getattr(config, "SEVERITY_NORMAL_MAX", 2.0)),
        float(getattr(config, "SEVERITY_MINOR_MAX", 4.0)),
        float(getattr(config, "SEVERITY_HIGH_MAX", 8.0)),
    )


def classify_severity(
    impact_pp: float,
    *,
    post_avg: Optional[float] = None,
    is_iub: bool = False,
) -> str:
    """
    Classify post-migration impact using overall average vs baseline.
    Normal 0–2% | Minor 2–4% | High 4–8% | Critical ≥8%
    IUB: use rejection level only when it is a valid 0–100 ratio.
    """
    normal_max, minor_max, high_max = _severity_limits()
    impact = abs(float(impact_pp))

    if is_iub and post_avg is not None and np.isfinite(post_avg):
        level = abs(float(post_avg))
        # Valid IUB rejection is 0–100%; ignore corrupt spikes (e.g. 262)
        if 0 <= level <= 100:
            impact = max(impact, level)

    if impact >= high_max:
        return "critical"
    if impact >= minor_max:
        return "high"
    if impact >= normal_max:
        return "minor"
    return "normal"


def severity_rank(severity: str) -> int:
    return {"normal": 0, "minor": 1, "high": 2, "critical": 3}.get(severity, 0)


def _rule_severity(rule: KpiRule, delta: float, recent: float) -> str:
    is_iub = "iub" in rule.label.lower()
    return classify_severity(delta, post_avg=recent if is_iub else None, is_iub=is_iub)


def _plain_time(when: str) -> str:
    """Return ' at 10:00' for comments about the exact moment on the chart."""
    if not when or " " not in when:
        return ""
    try:
        hour = when.split(" ", 1)[1][:5]
        return f" at {hour}"
    except Exception:
        return ""


def _issue_topic(label: str) -> str:
    """Short human topic for the KPI (no severity wording)."""
    if "IUB Rejection DL" in label:
        return "downlink IUB rejection"
    if "IUB Rejection UL" in label:
        return "uplink IUB rejection"
    if "2G CSSR" in label:
        return "2G call setup"
    if "2G Availability" in label:
        return "2G availability"
    if "3G CSSR" in label:
        return "3G call setup"
    if "3G Availability" in label:
        return "3G availability"
    if "4G CSSR" in label:
        return "4G call setup"
    if "4G Availability" in label:
        return "4G availability"
    if "ERAB" in label:
        return "4G data session setup"
    if "5G Sess" in label or "ENDC" in label:
        return "5G session setup"
    if "5G Availability" in label:
        return "5G availability"
    return label.lower()


def _plain_comment(f: Finding) -> str:
    """
    Softer Ops-style wording (still severity-aware).
    Normal 0–2% = no comment | Minor | High | Critical (≥8%)
    """
    site = f.site
    topic = _issue_topic(f.kpi)
    val = _fmt(f.recent)
    sev = f.severity if f.severity != "normal" else "minor"
    moment = _plain_time(f.when) if f.kind == "deep" else ""
    pct_kpis = ("availability", "cssr", "erab", "sess", "setup", "call", "rejection")
    show_pct = any(x in f.kpi.lower() for x in pct_kpis) or any(
        x in topic for x in ("availability", "setup", "rejection")
    )
    value_note = f", around {val}%" if show_pct else f", around {val}"

    if sev == "critical":
        return (
            f"{site} saw a sharp drop in {topic} after migration{moment}{value_note} "
            f"- needs urgent check."
        )
    if sev == "high":
        return (
            f"{site} showed a clear drop in {topic} after migration{moment}{value_note}; "
            f"please review."
        )
    # minor
    return (
        f"{site} had a slight dip in {topic} after migration{moment}{value_note}."
    )


def _short_kpi(label: str) -> str:
    m = {
        "2G Availability": "2G Avail",
        "2G CSSR": "2G CSSR",
        "3G Availability": "3G Avail",
        "3G CSSR/SR": "3G CSSR",
        "4G Availability": "4G Avail",
        "4G CSSR": "4G CSSR",
        "ERAB Setup Success": "ERAB SR",
        "ERAB Drop Rate": "ERAB DR",
        "5G Availability": "5G Avail",
        "5G Sess / ENDC Setup SR": "5G SR",
        "5G Session Drop Rate": "5G DR",
        "HS RAB Drop Rate": "HS RAB DR",
        "IUB Rejection DL": "IUB DL Rej",
        "IUB Rejection UL": "IUB UL Rej",
        "TCH Congestion": "TCH Cong",
        "SDCCH Congestion": "SDCCH Cong",
        "TCH Drop": "TCH Drop",
        "SDCCH Drop": "SDCCH Drop",
    }
    return m.get(label, label)


def _short_when(when: str) -> str:
    """2026-07-12 10:00 -> 12-Jul 10:00"""
    try:
        if " " in when:
            day_part, time_part = when.split(" ", 1)
            ts = pd.Timestamp(day_part)
            return f"{ts.strftime('%d-%b')} {time_part}"
        ts = pd.Timestamp(when)
        return ts.strftime("%d-%b")
    except Exception:
        return when


def is_critical(finding: Finding) -> bool:
    """Comment when severity is not Normal (Minor / High / Critical)."""
    return finding.severity != "normal"


def _dedupe_findings(findings: Sequence[Finding]) -> List[Finding]:
    """One worst finding per site + KPI (internal ranking)."""
    best: dict[tuple[str, str], Finding] = {}
    for f in findings:
        key = (f.site, f.kpi)
        if key not in best or abs(f.delta) > abs(best[key].delta):
            best[key] = f
    return sorted(best.values(), key=lambda f: (-abs(f.delta), f.site, f.kpi))


def _dedupe_by_site(findings: Sequence[Finding]) -> List[Finding]:
    """One comment line per site — worst severity, then largest delta."""
    best: dict[str, Finding] = {}
    for f in findings:
        if f.site not in best:
            best[f.site] = f
            continue
        cur = best[f.site]
        if severity_rank(f.severity) > severity_rank(cur.severity):
            best[f.site] = f
        elif severity_rank(f.severity) == severity_rank(cur.severity) and abs(f.delta) > abs(cur.delta):
            best[f.site] = f
    return sorted(
        best.values(),
        key=lambda f: (-severity_rank(f.severity), -abs(f.delta), f.site),
    )


def _fmt(v: float) -> str:
    if abs(v) >= 100:
        return f"{v:.1f}"
    if abs(v) >= 10:
        return f"{v:.2f}"
    return f"{v:.2f}"


def _parse_activity(
    activity_date: Optional[str],
    activity_hour: int = 0,
    fallback_date: Optional[str] = None,
) -> Tuple[pd.Timestamp, int]:
    """Return (activity day normalized, hour 0-23). Default hour = 00."""
    hour = int(activity_hour) if activity_hour is not None else 0
    hour = max(0, min(23, hour))
    raw = (activity_date or fallback_date or "").strip()
    day = pd.to_datetime(raw, errors="coerce")
    if pd.isna(day):
        day = pd.Timestamp.today().normalize()
    else:
        day = pd.Timestamp(day).normalize()
    return day, hour


def _prepare_work(df: pd.DataFrame, column: str) -> pd.DataFrame:
    work = df.copy()
    work["DATE_ID"] = pd.to_datetime(work["DATE_ID"], errors="coerce").dt.normalize()
    work["hour_id"] = pd.to_numeric(work.get("hour_id"), errors="coerce").fillna(0).astype(int)
    work["RBS"] = work["RBS"].astype(str).str.strip().str.upper()
    work[column] = pd.to_numeric(work[column], errors="coerce")
    work = work.dropna(subset=["DATE_ID", "RBS", column])
    return work


def _post_activity_mask(work: pd.DataFrame, act_day: pd.Timestamp, act_hour: int) -> pd.Series:
    """True only for hours at/after activity (impact window)."""
    return (work["DATE_ID"] > act_day) | (
        (work["DATE_ID"] == act_day) & (work["hour_id"] >= act_hour)
    )


def _pre_activity_mask(work: pd.DataFrame, act_day: pd.Timestamp, act_hour: int) -> pd.Series:
    """True for hours before activity (baseline only — never commented as impact)."""
    return (work["DATE_ID"] < act_day) | (
        (work["DATE_ID"] == act_day) & (work["hour_id"] < act_hour)
    )


def _analyze_rule(
    df: pd.DataFrame,
    rule: KpiRule,
    *,
    activity_date: Optional[str] = None,
    activity_hour: int = 0,
) -> List[Finding]:
    if rule.column not in df.columns:
        return []

    work = _prepare_work(df, rule.column)
    if work.empty:
        return []

    # Default activity = last day in data at 00:00
    last_day = work["DATE_ID"].max()
    act_day, act_hour = _parse_activity(
        activity_date,
        activity_hour,
        fallback_date=pd.Timestamp(last_day).strftime("%Y-%m-%d"),
    )

    post = work[_post_activity_mask(work, act_day, act_hour)]
    pre = work[_pre_activity_mask(work, act_day, act_hour)]
    if post.empty or pre.empty:
        return []

    act_label = f"{act_day.strftime('%Y-%m-%d')} {act_hour:02d}:00"
    findings: List[Finding] = []

    for site, post_grp in post.groupby("RBS"):
        pre_grp = pre[pre["RBS"] == site]
        if pre_grp.empty or post_grp.empty:
            continue

        baseline = float(pre_grp[rule.column].mean())
        recent = float(post_grp[rule.column].mean())
        if not np.isfinite(baseline) or not np.isfinite(recent):
            continue

        if rule.higher_is_better:
            delta = baseline - recent
            if delta <= 0:
                # KPI improved or unchanged — not a migration degradation
                pass
            else:
                sev = _rule_severity(rule, delta, recent)
                if sev != "normal":
                    findings.append(
                        Finding(
                            site=str(site),
                            kpi=rule.label,
                            tech=rule.tech,
                            kind="dip",
                            recent=recent,
                            baseline=baseline,
                            delta=delta,
                            when=act_label,
                            severity=sev,
                            detail=(
                                f"{site}: {rule.label} post-activity avg {_fmt(recent)} "
                                f"vs pre-activity {_fmt(baseline)} ({sev}, drop {_fmt(delta)} pp)"
                            ),
                        )
                    )
        else:
            delta = recent - baseline
            is_iub = "iub" in rule.label.lower()
            if delta <= 0:
                pass
            elif is_iub and (recent > 100 or baseline > 100):
                pass
            else:
                sev = _rule_severity(rule, delta, recent)
                if sev != "normal":
                    findings.append(
                        Finding(
                            site=str(site),
                            kpi=rule.label,
                            tech=rule.tech,
                            kind="spike",
                            recent=recent,
                            baseline=baseline,
                            delta=delta,
                            when=act_label,
                            severity=sev,
                            detail=(
                                f"{site}: {rule.label} post-activity avg {_fmt(recent)} "
                                f"vs pre-activity {_fmt(baseline)} ({sev}, rise {_fmt(delta)} pp)"
                            ),
                        )
                    )

        # Deep hourly dip/spike — chart moment inside post-activity hours
        if rule.higher_is_better and rule.dip_vs_baseline > 0:
            idx = post_grp[rule.column].idxmin()
            if pd.notna(idx):
                row = post_grp.loc[idx]
                deep = float(row[rule.column])
                if np.isfinite(deep):
                    drop = baseline - deep
                    if drop > 0:
                        sev = classify_severity(drop, post_avg=deep, is_iub=False)
                        if sev != "normal":
                            hour = int(row["hour_id"])
                            day_s = pd.Timestamp(row["DATE_ID"]).strftime("%Y-%m-%d")
                            findings.append(
                                Finding(
                                    site=str(site),
                                    kpi=rule.label,
                                    tech=rule.tech,
                                    kind="deep",
                                    recent=deep,
                                    baseline=baseline,
                                    delta=drop,
                                    when=f"{day_s} {hour:02d}:00",
                                    severity=sev,
                                    detail=(
                                        f"{site}: deep {rule.label} to {_fmt(deep)} "
                                        f"at {day_s} {hour:02d}:00 ({sev}, drop {_fmt(drop)} pp)"
                                    ),
                                )
                            )
        elif not rule.higher_is_better:
            idx = post_grp[rule.column].idxmax()
            if pd.notna(idx):
                row = post_grp.loc[idx]
                peak = float(row[rule.column])
                if np.isfinite(peak):
                    is_iub = "iub" in rule.label.lower()
                    if is_iub and peak > 100:
                        pass
                    else:
                        rise = peak - baseline
                        if rise > 0:
                            sev = classify_severity(rise, post_avg=peak, is_iub=is_iub)
                            if sev != "normal":
                                hour = int(row["hour_id"])
                                day_s = pd.Timestamp(row["DATE_ID"]).strftime("%Y-%m-%d")
                                findings.append(
                                    Finding(
                                        site=str(site),
                                        kpi=rule.label,
                                        tech=rule.tech,
                                        kind="deep",
                                        recent=peak,
                                        baseline=baseline,
                                        delta=rise,
                                        when=f"{day_s} {hour:02d}:00",
                                        severity=sev,
                                        detail=(
                                            f"{site}: {rule.label} peak {_fmt(peak)} "
                                            f"at {day_s} {hour:02d}:00 ({sev}, rise {_fmt(rise)} pp)"
                                        ),
                                    )
                                )

    return findings


def analyze_kpi_dips(
    df: pd.DataFrame,
    *,
    activity_date: Optional[str] = None,
    activity_hour: int = 0,
    recent_days: int = 1,  # kept for call-site compat; ignored (post-activity window used)
    max_findings: int = 25,
) -> List[Finding]:
    """
    Compare post-activity hours vs pre-activity baseline.
    Pre-activity / older-day dips are never commented as migration impact.
    """
    del recent_days  # unused — impact window is activity datetime onward
    if df is None or df.empty:
        return []

    all_findings: List[Finding] = []
    for rule in KPI_RULES:
        try:
            all_findings.extend(
                _analyze_rule(
                    df,
                    rule,
                    activity_date=activity_date,
                    activity_hour=activity_hour,
                )
            )
        except Exception:
            LOGGER.exception("Analysis failed for %s", rule.column)

    all_findings.sort(key=lambda f: (-abs(f.delta), f.tech, f.site, f.kpi))
    return all_findings[:max_findings]


def build_auto_observations(
    df: pd.DataFrame,
    *,
    user_comment: str = "",
    activity_date: Optional[str] = None,
    activity_hour: int = 0,
    recent_days: int = 1,
) -> str:
    """
    Observations for the mail.
    Issues only — if nothing critical, one short all-OK line. No filler.
    """
    findings = analyze_kpi_dips(
        df,
        activity_date=activity_date,
        activity_hour=activity_hour,
        recent_days=recent_days,
    )
    user_lines = [ln.strip() for ln in (user_comment or "").splitlines() if ln.strip()]
    ok_line = config.DEFAULT_OBSERVATIONS.strip()
    generic = {
        ok_line.lower().rstrip("."),
        "all kpis are within operational ranges",
        "all sites performing normally after maintenance",
        "monitoring is ongoing",
        "other sites are within normal ranges",
    }

    critical = _dedupe_by_site([f for f in findings if is_critical(f)])
    max_bullets = int(getattr(config, "MAX_COMMENT_BULLETS", 5))

    if critical:
        lines = [f.short_bullet() for f in critical[:max_bullets]]
        for ln in user_lines:
            cleaned = ln.lstrip("•-* ").strip()
            if cleaned and cleaned.lower().rstrip(".") not in generic and cleaned not in lines:
                lines.append(cleaned)
        return "\n".join(lines)

    # No issues — single clean line, nothing else
    for ln in user_lines:
        cleaned = ln.lstrip("•-* ").strip()
        if cleaned and cleaned.lower().rstrip(".") not in generic:
            return cleaned
    return ok_line


def findings_summary(findings: Sequence[Finding]) -> str:
    if not findings:
        return "No issues detected — mail will say all KPIs are within range."
    issues = _dedupe_by_site([f for f in findings if is_critical(f)])
    if not issues:
        return "All KPIs normal (0–2%) — mail will say all KPIs are within range."
    n_crit = sum(1 for f in issues if f.severity == "critical")
    n_high = sum(1 for f in issues if f.severity == "high")
    parts = []
    if n_crit:
        parts.append(f"{n_crit} critical")
    if n_high:
        parts.append(f"{n_high} high")
    if len(issues) - n_crit - n_high:
        parts.append(f"{len(issues) - n_crit - n_high} minor")
    return (
        f"{len(issues)} site(s) with issues ({', '.join(parts)}): "
        + "; ".join(f.short_bullet() for f in issues[:3])
        + ("..." if len(issues) > 3 else "")
    )


def findings_confirm_block(findings: Sequence[Finding], max_lines: int = 5) -> str:
    """Short block for the pre-send confirmation dialog."""
    issues = _dedupe_by_site([f for f in findings if is_critical(f)])
    if not issues:
        return "All KPIs normal — mail will use the standard all-OK line only."
    lines = [f"{len(issues)} site(s) with issues:"]
    for f in issues[:max_lines]:
        tag = f.severity.upper()
        lines.append(f"  • [{tag}] {f.short_bullet()}")
    if len(issues) > max_lines:
        lines.append(f"  ... and {len(issues) - max_lines} more")
    return "\n".join(lines)
