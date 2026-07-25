"""Input sanitization and validation helpers."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional, Tuple


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SAFE_SUBJECT = re.compile(r"[\r\n\x00-\x1f]")


def sanitize_date(value: str, *, field: str = "Date") -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError(f"{field} is required (YYYY-MM-DD).")
    # Accept DD/MM/YYYY or YYYY/MM/DD lightly
    text = text.replace("/", "-").replace(".", "-")
    if not _DATE_RE.match(text):
        # try parse loose formats
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%Y%m%d"):
            try:
                text = datetime.strptime(text, fmt).date().isoformat()
                break
            except ValueError:
                continue
        else:
            raise ValueError(f"{field} must be YYYY-MM-DD (got: {value!r}).")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{field} is not a valid calendar date: {text}") from exc
    if parsed.year < 2020 or parsed.year > 2035:
        raise ValueError(f"{field} year out of range: {parsed.year}")
    return parsed.isoformat()


def sanitize_date_range(date_from: str, date_to: str) -> Tuple[str, str]:
    d_from = sanitize_date(date_from, field="Date from")
    d_to = sanitize_date(date_to, field="Date to")
    if d_from > d_to:
        raise ValueError(f"Date from ({d_from}) cannot be after Date to ({d_to}).")
    # Guard against accidental 3-year scans from old scripts
    start = date.fromisoformat(d_from)
    end = date.fromisoformat(d_to)
    if (end - start).days > 90:
        raise ValueError("Date range cannot exceed 90 days. Narrow the window.")
    return d_from, d_to


def sanitize_subject(value: str, default: str) -> str:
    text = _SAFE_SUBJECT.sub(" ", (value or "").strip())
    text = re.sub(r"\s+", " ", text).strip()
    return text[:180] if text else default


def sanitize_comment(value: str, default: str) -> str:
    text = (value or "").replace("\x00", "").strip()
    if not text:
        return default
    # Cap length to keep email lean (auto analysis can be longer)
    if len(text) > 12000:
        text = text[:12000].rstrip() + "…"
    return text


def friendly_error(exc: BaseException) -> str:
    msg = str(exc).strip() or exc.__class__.__name__
    lower = msg.lower()
    if "login timeout" in lower or "hytt00" in lower or "timed out" in lower:
        return (
            "Database connection timed out.\n"
            "Check VPN / network reachability, then retry."
        )
    if "reader2" in lower or "ericsson" in lower or "dsn=" in lower or "iq" in lower:
        return (
            "Ericsson OSS connection failed (DSN=reader2).\n"
            "Confirm ODBC DSN 'reader2' is installed and reachable.\n"
            f"Detail: {msg}"
        )
    if "im002" in lower or "driver" in lower and "odbc" in lower:
        return (
            "SQL ODBC driver not found.\n"
            "Install 'ODBC Driver 17 for SQL Server' and retry."
        )
    if "login failed" in lower or "28000" in lower:
        return "SQL login failed. Check SQL_UID / SQL_PWD credentials."
    if "smtp" in lower or "connection refused" in lower:
        return f"Email send failed:\n{msg}"
    if len(msg) > 500:
        msg = msg[:500] + "…"
    return msg
