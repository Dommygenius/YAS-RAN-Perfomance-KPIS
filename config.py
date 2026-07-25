"""SMTP, SQL, and recipient configuration for RAN Performance KPI mailer."""

from __future__ import annotations

import os

# ========================
# ERICSSON OSS (Sybase IQ) — KPI source
# ========================
ERICSSON_CONN = os.environ.get(
    "ERICSSON_CONN",
    "DSN=reader2;dobroad=none;uid=dcbo;pwd=Ersdsson00!;Database=dwhdb",
)

# SQL Server — recipients (CONFIG_DATA) + optional fallback tooling
SQL_CONN = os.environ.get(
    "SQL_CONN",
    (
        "DRIVER={ODBC Driver 17 for SQL Server};"
        f"SERVER={os.environ.get('SQL_SERVER', 'TIGO')};"
        "DATABASE=ENM KPIS;"
        f"UID={os.environ.get('SQL_UID', 'pmuser')};"
        f"PWD={os.environ.get('SQL_PWD', 'Pmuser@123')};"
    ),
)

DEFAULT_SQL_CONN = os.environ.get(
    "DEFAULT_SQL_CONN",
    (
        "DRIVER={ODBC Driver 17 for SQL Server};"
        "SERVER=TIGO;"
        "DATABASE=GSM_KPI;"
        "UID=pmuser;"
        "PWD=Pmuser@123;"
    ),
)

DB_CONN_TIMEOUT_SECONDS = 25
DB_QUERY_TIMEOUT_SECONDS = 300
DB_RETRY_ATTEMPTS = 2
DB_RETRY_DELAY_SECONDS = 4
RECIPIENT_CONN_TIMEOUT_SECONDS = 15
ERICSSON_RETRY_ATTEMPTS = 3
ERICSSON_RETRY_DELAY_SECONDS = 5


# ========================
# SMTP CONFIG
# ========================
SMTP_HOST = os.environ.get("SMTP_HOST", "mail-eu.smtp2go.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "2525"))
SMTP_USER = os.environ.get("SMTP_USER", "huawei.automation@tigo.co.tz")
SMTP_PASS = os.environ.get("SMTP_PASS", "3LG8Knzb7e65pr6!d5H@8XLMCF?ajT")
SMTP_TIMEOUT = 60
SMTP_SEND_RETRIES = 1
SMTP_ENDPOINTS = [
    (SMTP_HOST, SMTP_PORT),
    (SMTP_HOST, 587),
    ("mail.smtp2go.com", 587),
]

FROM_EMAIL = SMTP_USER
FROM_NAME = "YAS HUAWEI-MS"

TO_EMAILS = [
    "dominick.mbise@huawei.co.tz",
    "stigoslaus.renard@huawei.com",
    "edwin.kinyaiya@huawei.co.tz",
]

# TEST mail goes ONLY to TO_EMAILS above (no DB groups, no extra TO/CC).
TEST_ONLY_EMAILS = list(TO_EMAILS)

CC_EMAILS: list[str] = [
    "Gerald.David.Mukasa3@huawei-partners.co.tz",
]

USE_DB_RECIPIENTS = True
TEST_BED_MODE = False
STRICT_TEST_ONLY_MODE = False
TEST_BED_EXCLUDED_EMAILS = {
    "dominick.mbise@huawei.co.tz",
    "stigoslaus.renard@huawei.com",
}
FORCE_ONLY_TO_EMAILS_MODE = False

GROUP_NAMES = [
    "NPM GURU",
    "TEST",
    "PS",
    "CS",
    "Management",
]

PAGING_GROUPS = [
    "NPM GURU",
    "TEST",
    "CS",
    "PS",
    "PE",
    "Management",
    "PE_TX",
    "ERICSSON",
]

TEST_ONLY_GROUPS = ["TEST"]

# Default groups when switching to Production (user can change in group picker)
DEFAULT_PRODUCTION_GROUPS = ["NPM GURU", "PS"]

RECIPIENT_TABLE = "[CONFIG_DATA].[dbo].[users]"
RECIPIENT_EMAIL_COLUMN = "email"
RECIPIENT_GROUP_COLUMN = "[group]"
RECIPIENT_ACTIVE_FLAG_COLUMN = "flag"

# ========================
# REPORT PATHS
# ========================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPORTS_DIR = os.path.join(BASE_DIR, "Reports")
LOGS_DIR = os.path.join(BASE_DIR, "Logs")
CHARTS_DIR = os.path.join(REPORTS_DIR, "charts")

EMAIL_CHART_DPI = 200
EMAIL_CHART_WIDTH = 1120
CHART_FIG_WIDTH = 16.5
CHART_FIG_HEIGHT = 6.6
CHART_LINE_WIDTH = 2.6
CHART_ISSUE_LINE_WIDTH = 3.4
CHART_ISSUE_DIP_THRESHOLD = 1.5
CHART_PNG_COMPRESS = 2
SAVE_CHARTS_TO_DISK = True
PARALLEL_CHART_WORKERS = 4
# False = email includes all 35 KPI charts from the reference SQL script
EMAIL_USE_MIGRATION_CHARTS_ONLY = False

# Severity bands (percentage points vs pre-activity baseline average)
SEVERITY_NORMAL_MAX = 2.0    # 0–2%  = Normal (no comment)
SEVERITY_MINOR_MAX = 4.0     # 2–4%  = Minor
SEVERITY_HIGH_MAX = 8.0      # 4–8%  = High
# >= 8% = Critical

MAX_COMMENT_BULLETS = 5
INCLUDE_EXCEL_ATTACHMENT = True


# Email: skip scorecard table for cleaner reports
INCLUDE_SCORECARD_IN_EMAIL = False

DEFAULT_OBSERVATIONS = "All KPIs are within operational ranges."

DEFAULT_SUBJECT = (
    "{Performance update} after SITE MIGRATION FROM OSN/ML TO IPRAN ROUTERS"
)

# Email body greeting (matches Ops mail style: Hello @Name and Team ,)
DEFAULT_GREETING_NAME = "Brenda Emmanuel Godwin"
EMAIL_INTRO = (
    "Please find below the Performance Update after Site Migration "
    "from OSN/ML to IPRAN Routers"
)

# Paste-ready site IDs (Brenda batch). GUI loads these by default.
DEFAULT_SITE_IDS = [
    "DAR125",
    "DAR270",
    "DAR278",
    "DAR298",
    "DAR361",
    "MSH022",
    "MTR015",
    "MTR039",
    "MTR035",
    "DAR285",
    "DAR415",
    "DAR522",
    "MWZ121",
]

# Optional display names for the email site table
SITE_DISPLAY_NAMES = {
    "DAR125": "DAR125-GEZAULOLE",
    "DAR270": "DAR270-NGAMIANI",
    "DAR278": "DAR278-KISARAWE II",
    "DAR298": "DAR298-SOMANGIRA_NEW",
    "DAR361": "DAR361-MBWAMAJI",
    "MSH022": "MSH022-KIBOROLONI",
    "MTR015": "MTR015-MADABA-MTWARA",
    "MTR039": "MTR039-NANGWALA",
    "MTR035": "MTR035-LUCHINGU",
    "DAR285": "DAR285-MBEZI_GOLDSTAR",
    "DAR415": "DAR415-UNGINDONI",
    "DAR522": "DAR522-MBEZI JUU_HTT",
    "MWZ121": "MWZ121-SHIRABELA",
}
