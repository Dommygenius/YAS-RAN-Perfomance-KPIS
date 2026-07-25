"""Recipient resolution from CONFIG_DATA groups + extra emails."""

from __future__ import annotations

import logging
import re
from typing import Iterable, List, Optional, Sequence

import pyodbc

import config
from kpi_query import connect_sql

LOGGER = logging.getLogger("ran_kpi.recipients")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def parse_emails(text: str) -> List[str]:
    emails: List[str] = []
    for token in re.split(r"[,\s;]+", text or ""):
        email = token.strip().lower()
        if _EMAIL_RE.match(email) and email not in emails:
            emails.append(email)
    return emails


def get_group_recipients(
    group_names: Sequence[str],
    *,
    conn_str: Optional[str] = None,
) -> List[str]:
    if not group_names:
        return []
    normalized = [g.strip().lower() for g in group_names if g and g.strip()]
    if not normalized:
        return []

    placeholders = ", ".join(["?"] * len(normalized))
    query = f"""
        SELECT DISTINCT LOWER(LTRIM(RTRIM({config.RECIPIENT_EMAIL_COLUMN}))) AS email
        FROM {config.RECIPIENT_TABLE}
        WHERE LOWER(LTRIM(RTRIM({config.RECIPIENT_GROUP_COLUMN}))) IN ({placeholders})
          AND {config.RECIPIENT_ACTIVE_FLAG_COLUMN} = 1
          AND {config.RECIPIENT_EMAIL_COLUMN} IS NOT NULL
          AND LTRIM(RTRIM({config.RECIPIENT_EMAIL_COLUMN})) <> ''
    """
    with connect_sql(
        conn_str or config.DEFAULT_SQL_CONN,
        timeout=getattr(config, "RECIPIENT_CONN_TIMEOUT_SECONDS", 15),
    ) as conn:
        cursor = conn.cursor()
        cursor.execute(query, normalized)
        rows = cursor.fetchall()

    recipients = []
    for row in rows:
        email = str(row[0]).strip().lower() if row and row[0] else ""
        if _EMAIL_RE.match(email):
            recipients.append(email)
    return list(dict.fromkeys(recipients))


def resolve_recipients(
    *,
    selected_groups: Sequence[str],
    extra_to: Sequence[str] | str = (),
    extra_cc: Sequence[str] | str = (),
    test_mode: bool = False,
    use_db: bool = True,
) -> tuple[List[str], List[str]]:
    """
    Returns (to_list, cc_list).
    test_mode → hardcoded TO_EMAILS only.
    """
    extra_to_list = (
        parse_emails(extra_to) if isinstance(extra_to, str) else list(extra_to)
    )
    extra_cc_list = (
        parse_emails(extra_cc) if isinstance(extra_cc, str) else list(extra_cc)
    )

    if test_mode or config.FORCE_ONLY_TO_EMAILS_MODE:
        # TEST mode → DB group "TEST" only (no other groups, no extras, no CC)
        test_groups = list(getattr(config, "TEST_ONLY_GROUPS", ["TEST"]) or ["TEST"])
        to_list: List[str] = []
        try:
            to_list = get_group_recipients(test_groups)
            LOGGER.info(
                "TEST mode — loaded %d recipient(s) from DB group(s) %s",
                len(to_list),
                test_groups,
            )
        except Exception:
            LOGGER.exception("TEST group lookup failed; falling back to TO_EMAILS.")

        if not to_list:
            to_list = list(
                dict.fromkeys(
                    e.strip().lower()
                    for e in getattr(config, "TEST_ONLY_EMAILS", config.TO_EMAILS)
                    if e and str(e).strip()
                )
            )
            LOGGER.warning("TEST group empty — fallback TO_EMAILS: %s", to_list)

        LOGGER.info("TEST mode — mail ONLY to: %s", to_list)
        return to_list, []

    to_list: List[str] = []
    if use_db and config.USE_DB_RECIPIENTS and selected_groups:
        try:
            db = get_group_recipients(selected_groups)
            to_list.extend(db)
            LOGGER.info(
                "Loaded %d DB recipient(s) from groups %s",
                len(db),
                list(selected_groups),
            )
        except Exception:
            LOGGER.exception("DB recipient lookup failed; using fallback TO_EMAILS.")
            to_list.extend(e.lower() for e in config.TO_EMAILS)
    else:
        to_list.extend(e.lower() for e in config.TO_EMAILS)

    to_list.extend(extra_to_list)
    to_list = list(dict.fromkeys([e for e in to_list if e]))

    cc_list = list(dict.fromkeys(
        [e.lower() for e in config.CC_EMAILS] + extra_cc_list
    ))
    # Avoid duplicate presence in both TO and CC
    to_set = set(to_list)
    cc_list = [e for e in cc_list if e not in to_set]

    if config.TEST_BED_MODE:
        exclude = {e.lower() for e in config.TEST_BED_EXCLUDED_EMAILS}
        to_list = [e for e in to_list if e not in exclude]
        cc_list = [e for e in cc_list if e not in exclude]

    return to_list, cc_list


def list_available_groups(conn_str: Optional[str] = None) -> List[str]:
    """Distinct active groups from CONFIG_DATA users table."""
    query = f"""
        SELECT DISTINCT LTRIM(RTRIM({config.RECIPIENT_GROUP_COLUMN})) AS grp
        FROM {config.RECIPIENT_TABLE}
        WHERE {config.RECIPIENT_ACTIVE_FLAG_COLUMN} = 1
          AND {config.RECIPIENT_GROUP_COLUMN} IS NOT NULL
          AND LTRIM(RTRIM({config.RECIPIENT_GROUP_COLUMN})) <> ''
        ORDER BY 1
    """
    try:
        with connect_sql(
            conn_str or config.DEFAULT_SQL_CONN,
            timeout=getattr(config, "RECIPIENT_CONN_TIMEOUT_SECONDS", 15),
        ) as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
        groups = [str(r[0]).strip() for r in rows if r and r[0]]
        return groups or list(config.PAGING_GROUPS)
    except Exception:
        LOGGER.exception("Could not list groups from DB.")
        return list(config.PAGING_GROUPS)


def get_group_member_counts(
    group_names: Optional[Sequence[str]] = None,
    *,
    conn_str: Optional[str] = None,
) -> dict[str, int]:
    """Return {group_name: active_member_count} from DB."""
    query = f"""
        SELECT LTRIM(RTRIM({config.RECIPIENT_GROUP_COLUMN})) AS grp,
               COUNT(DISTINCT LOWER(LTRIM(RTRIM({config.RECIPIENT_EMAIL_COLUMN})))) AS n
        FROM {config.RECIPIENT_TABLE}
        WHERE {config.RECIPIENT_ACTIVE_FLAG_COLUMN} = 1
          AND {config.RECIPIENT_GROUP_COLUMN} IS NOT NULL
          AND LTRIM(RTRIM({config.RECIPIENT_GROUP_COLUMN})) <> ''
          AND {config.RECIPIENT_EMAIL_COLUMN} IS NOT NULL
          AND LTRIM(RTRIM({config.RECIPIENT_EMAIL_COLUMN})) <> ''
        GROUP BY LTRIM(RTRIM({config.RECIPIENT_GROUP_COLUMN}))
        ORDER BY 1
    """
    try:
        with connect_sql(
            conn_str or config.DEFAULT_SQL_CONN,
            timeout=getattr(config, "RECIPIENT_CONN_TIMEOUT_SECONDS", 15),
        ) as conn:
            cursor = conn.cursor()
            cursor.execute(query)
            rows = cursor.fetchall()
        counts = {str(r[0]).strip(): int(r[1]) for r in rows if r and r[0]}
        if group_names:
            return {g: counts.get(g, 0) for g in group_names}
        return counts
    except Exception:
        LOGGER.exception("Could not load group member counts.")
        return {}


def preview_recipients(
    *,
    selected_groups: Sequence[str],
    extra_to: str = "",
    extra_cc: str = "",
    test_mode: bool = False,
) -> tuple[List[str], List[str], str]:
    """Resolve recipients and return (to, cc, summary line for GUI)."""
    to_list, cc_list = resolve_recipients(
        selected_groups=selected_groups,
        extra_to=extra_to,
        extra_cc=extra_cc,
        test_mode=test_mode,
    )
    if test_mode:
        summary = f"TEST — {len(to_list)} recipient(s) from DB group TEST"
    else:
        groups_txt = ", ".join(selected_groups) if selected_groups else "(none)"
        summary = f"Production — {len(to_list)} TO, {len(cc_list)} CC | groups: {groups_txt}"
    return to_list, cc_list, summary


def preview_groups_breakdown(
    selected_groups: Sequence[str],
) -> tuple[List[str], List[str], dict[str, List[str]]]:
    """
    Recipients for each selected production group plus combined TO/CC lists.
    Used by the group picker so multi-select shows who receives the mail.
    """
    per_group: dict[str, List[str]] = {}
    for name in selected_groups:
        try:
            per_group[name] = get_group_recipients([name])
        except Exception:
            LOGGER.exception("Could not load recipients for group %s", name)
            per_group[name] = []

    combined_to: List[str] = []
    for emails in per_group.values():
        combined_to.extend(emails)
    combined_to = list(dict.fromkeys(combined_to))

    cc_list = list(dict.fromkeys(e.lower() for e in config.CC_EMAILS if e))
    cc_list = [e for e in cc_list if e not in set(combined_to)]
    return combined_to, cc_list, per_group
