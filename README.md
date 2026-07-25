# RAN Performance KPI Mailer

GUI tool to pull multi-RAT (2G/3G/4G/5G) KPIs for selected sites after
OSN/ML → IPRAN migration and email the report with charts arranged by technology.

## Setup

```bash
cd "d:\Projects Running\RAN Perfomance KPIS"
pip install -r requirements.txt
```

Requires **ODBC Driver 17 (or 18) for SQL Server**.

## Run

```bash
python app.py
```

## GUI fields

| Field | Purpose |
|-------|---------|
| Site IDs | Paste IDs only (`DAR125`, `MTR015`, …) — one per line |
| Date from / to | KPI window |
| Recipient groups | Loaded from `[CONFIG_DATA].[dbo].[users]` |
| Additional TO / CC | Extra individual emails |
| Observations | Bullet comments in the email body |
| TEST mode | Sends only to hardcoded `TO_EMAILS` in `config.py` |

The GUI preloads Brenda’s 13-site batch. Click **Load sample** anytime to restore it.

Paste example:

```
DAR125
DAR270
DAR278
DAR298
DAR361
MSH022
MTR015
MTR039
MTR035
DAR285
DAR415
DAR522
MWZ121
```

Then set dates → pick groups → **Fetch + Send Email**.
Charts (2G/3G/4G/5G) + Excel are created automatically; email site names are filled from the known map (e.g. `DAR125` → `DAR125-GEZAULOLE`).

## Buttons

1. **Preview Recipients** — resolve DB groups + extras (no query)
2. **Fetch KPIs** — run SQL only
3. **Build Preview (no send)** — fetch + build email/charts, save `.eml` under `Reports/`
4. **Fetch + Send Email** — full pipeline

## Notes

- **KPI data** is queried from Ericsson OSS via `ERICSSON_CONN` (`DSN=reader2` → `dwhdb`).
- **Recipients** still load from SQL Server `[CONFIG_DATA].[dbo].[users]`.
- Site filter uses the first 6 characters of the site id as `LIKE 'prefix%'` on cell names.
- Outputs land in `Reports/` (Excel + chart PNGs + dry-run `.eml`).
- Override with env vars: `ERICSSON_CONN`, `SQL_CONN`, `SMTP_USER`, `SMTP_PASS`.
