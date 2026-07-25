"""Build and execute multi-RAT RAN KPI SQL for selected site IDs."""

from __future__ import annotations

import logging
import re
import time
from datetime import date
from typing import Iterable, List, Optional, Sequence, Tuple

import pandas as pd
import numpy as np
import pyodbc

import config

LOGGER = logging.getLogger("ran_kpi.query")

# Excel / data column order — matches reference SQL script layout
KPI_COLUMN_ORDER: List[str] = [
    "DATE_ID", "hour_id", "RBS",
    # 2G
    "2G_Avail", "2G_CSSR", "TCH_ACC_RATE", "SDCCH_ACC_RATE",
    "TCH_CONG", "SDCCH_CONG", "TCH_DROP", "SDCCH_DROP",
    "SDCCH_TRAFFIC", "TCH_TRAFFIC", "TOT_SMS",
    # 3G
    "3G_Avail", "3G_CSSR_SR", "HS_RAB_DR", "3G_CALL_DROP",
    "Iub_rejection_DL", "Iub_rejection_UL", "DCH_FramesTooLate",
    "3G_User_Thrput_Kbps", "CS_VOICE_ERL_3G", "TOT_VOL_MB_3G",
    # 4G
    "4G_Avail", "CSSR_4G", "ERAB_SR", "ERAB_DR",
    "UE_UL_Thrput_Mbps", "UE_DL_Thrput_Mbps", "TOT_DATA_VOL_MB_4G",
    # 5G
    "5G_Avail", "5G_Sess_SR", "5G_Ses_DR", "5G_Tot_Data_Vol_GB",
    "UL_thrput_Mbps", "DL_thrput_Mbps", "DL_Max_Actv_Users",
]

# Site IDs like DAR125, MSH022, MTR015, MWZ121, TNG125, 131569
_SITE_ID_RE = re.compile(r"^([A-Za-z]{2,5}\d{2,4}|\d{5,6})$")


def normalize_site_id(raw: str) -> Optional[str]:
    """
    Accept pasted values such as:
      DAR125
      DAR125-GEZAULOLE
      DAR125_GUL
      'DAR125'
    Returns clean site id used as cell-name prefix (e.g. DAR125).
    """
    text = (raw or "").strip().upper()
    if not text:
        return None
    # Drop Excel junk / quotes
    text = text.strip("'\"` \t")
    # Take first token (before space, tab, hyphen, underscore cell suffix)
    text = re.split(r"[\s|/]+", text, maxsplit=1)[0]
    text = text.split("-", 1)[0]
    # Strip radio suffixes if pasted as DAR125_GUL
    for suffix in ("_GUL", "_UL", "_GU", "_U", "_G", "_L"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    text = re.sub(r"[^A-Z0-9]", "", text)
    if len(text) < 5:
        return None
    # Prefer letter+digits site id (DAR125) — keep full id, max 8
    m = _SITE_ID_RE.match(text[:8])
    if m:
        return m.group(1)
    # Fallback: first 6 chars (legacy Ericsson RBS style)
    prefix = text[:6]
    return prefix if len(prefix) >= 5 else None


def parse_sites(text: str) -> List[str]:
    """Parse pasted site IDs from lines, commas, or Excel multi-column paste."""
    sites: List[str] = []
    blob = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    for line in blob.replace(",", "\n").splitlines():
        # Excel paste may include empty columns → take first non-empty cell
        cells = re.split(r"[\t;|]+", line)
        candidate = ""
        for cell in cells:
            cell = cell.strip()
            if cell:
                candidate = cell
                break
        site = normalize_site_id(candidate)
        if site and site not in sites:
            sites.append(site)
    return sites


def display_site_name(site_id: str) -> str:
    return config.SITE_DISPLAY_NAMES.get(site_id.upper(), site_id.upper())


def site_lines_for_email(site_ids: Sequence[str]) -> List[str]:
    return [display_site_name(s) for s in site_ids]


def _like_clause(column: str, site_ids: Sequence[str]) -> str:
    """Match cells belonging to site: DAR125%, DAR125_%, etc."""
    parts = [f"{column} LIKE '{s}%'" for s in site_ids]
    return "(" + " OR ".join(parts) + ")"


def _rbs_expr(column: str) -> str:
    """Physical site id from cell name (Ericsson IQ: first 6 chars)."""
    return f"UPPER(SUBSTRING({column}, 1, 6))"


def build_kpi_sql(
    site_ids: Sequence[str],
    date_from: str,
    date_to: str,
) -> str:
    """
    Multi-RAT hourly KPI query (SQL Server).
    Keys come from UNION of all RATs so a site is kept even if 2G is missing.
    """
    from sanitize import sanitize_date_range

    if not site_ids:
        raise ValueError("At least one site ID is required.")

    # Re-sanitize at SQL boundary (defense in depth)
    date_from, date_to = sanitize_date_range(date_from, date_to)
    for s in site_ids:
        if not re.fullmatch(r"[A-Z0-9]{5,8}", s):
            raise ValueError(f"Unsafe site id blocked: {s!r}")

    like_2g = _like_clause("cell_name", site_ids)
    like_3g = _like_clause("utrancell", site_ids)
    like_4g = _like_clause("EUTRANCELLFDD", site_ids)
    like_5g_du = _like_clause("NRCellDU", site_ids)
    like_5g_cu = _like_clause("NRCellCU", site_ids)
    like_iub = _like_clause("RBS", site_ids)
    like_3g_hs = _like_clause("UTRANCELL", site_ids)
    rbs2 = _rbs_expr("cell_name")
    rbs3 = _rbs_expr("utrancell")
    rbs4 = _rbs_expr("eutrancellfdd")
    rbs5d = _rbs_expr("NRCellDU")
    rbs5c = _rbs_expr("NRCellCU")
    rbs7 = _rbs_expr("utrancell")

    return f"""
WITH
t2g AS (
    SELECT
        DATE_ID,
        hour_id,
        {rbs2} AS RBS,
        100 * (1 - SUM(DOWNTIME_TDWNACC) / NULLIF(SUM(DOWNTIME_TDWNSCAN), 0)) AS [2G_Avail],
        100 * (SUM(CLSDCCH_CMSESTAB - CLSDCCH_CLUMSESTAB)
             / NULLIF(SUM(CLSDCCH_CCALLS - RANDOMACC_RAOTHER), 0))
           * (1 - ((SUM(CLSDCCH_CNDROP - CLSDCCH_CLUNDROP) - SUM(CLSDCCH_CNRELCONG))
                 / NULLIF(SUM(CLSDCCH_CMSESTAB - CLSDCCH_CLUMSESTAB), 0)))
           * (SUM(CLTCH_TCASSALL) / NULLIF(SUM(CLTCH_TASSALL), 0)) AS [2G_CSSR],
        100 * (SUM(CELTCHF_TFNRELCONG + CELTCHH_THNRELCONG + CLSDCCH_CNRELCONG)
             / NULLIF(SUM(CLTCH_TASSALL), 0)) AS TCH_CONG,
        100 * (SUM(CLSDCCH_CCONGS)
             / NULLIF(SUM(CLSDCCH_CCALLS - RANDOMACC_RAOTHER), 0)) AS SDCCH_CONG,
        100 * (SUM(CELTCHF_TFNCEDROP + CELTCHF_TFNCEDROPSUB + CELTCHH_THNCEDROP + CELTCHH_THNCEDROPSUB)
             / NULLIF(SUM(CELTCHF_TFNCEDROP + CELTCHF_TFNCEDROPSUB + CELTCHH_THNCEDROP
                        + CELTCHH_THNCEDROPSUB + CELEVENTD_DISNORM), 0)) AS TCH_DROP,
        100 * ((SUM(CLSDCCH_CNDROP - CLSDCCH_CLUNDROP) - SUM(CLSDCCH_CNRELCONG))
             / NULLIF(SUM(CLSDCCH_CMSESTAB - CLSDCCH_CLUMSESTAB), 0)) AS SDCCH_DROP,
        100 * (SUM(CLSDCCH_CMSESTAB - CLSDCCH_CLUMSESTAB)
             / NULLIF(SUM(CLSDCCH_CCALLS - RANDOMACC_RAOTHER), 0)) AS SDCCH_ACC_RATE,
        100 * (SUM(CLTCH_TCASSALL) / NULLIF(SUM(CLTCH_TASSALL), 0)) AS TCH_ACC_RATE,
        SUM((CELTCHF_TFTRALACC + CELTCHH_THTRALACC) / 360.0) AS TCH_TRAFFIC,
        ROUND(SUM(CLSDCCH_CTRALACC / NULLIF(CLSDCCH_CNSCAN, 0)), 2) AS SDCCH_TRAFFIC,
        SUM(CLSMS_TSMSUP + CLSMS_TSMSDWN + CLSMS_CSMSUP + CLSMS_CSMSDWN) AS TOT_SMS
    FROM dc.DC_E_BSS_CELL_CS_raw
    WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
      AND {like_2g}
    GROUP BY DATE_ID, hour_id, {rbs2}
),
t3g AS (
    SELECT
        DATE_ID,
        hour_id,
        {rbs3} AS RBS,
        (1 - (SUM(pmCellDowntimeAuto)
             / NULLIF(((COUNT(utrancell) / 4.0) * 3600.0), 0))) * 100.0 AS [3G_Avail],
        SUM(pmSumBestCs12Establish + pmSumBestAmr12200RabEstablish) / 720.0 AS CS_VOICE_ERL_3G,
        SUM(
            pmUlTrafficVolumePsIntEul + pmDlTrafficVolumePsIntHs + pmDlTrafficVolumePsCommon
          + pmDlTrafficVolumePs8 + pmDlTrafficVolumePs16 + pmDlTrafficVolumePs64
          + pmDlTrafficVolumePs384 + pmDlTrafficVolumePs128 + pmUlTrafficVolumePsCommon
          + pmUlTrafficVolumePs8 + pmUlTrafficVolumePs16 + pmUlTrafficVolumePs64
          + pmUlTrafficVolumePs384 + pmUlTrafficVolumePs128
        ) / 8192.0 AS TOT_VOL_MB_3G,
        100 * SUM(pmNoSystemRbReleaseHs)
          / NULLIF(SUM(pmNoNormalRbReleaseHs + pmNoSystemRbReleaseHs
                     + pmNoSuccRbReconfPsIntDch + pmPsIntHsToFachSucc), 0) AS HS_RAB_DR,
        100 * SUM(
            pmTotNoRrcConnectReqCsSucc + pmNoNormalNasSignReleaseCs
          + pmNoRabEstablishSuccessSpeech + pmTotNoRrcConnectReqPsSucc
          + pmNoNormalNasSignReleasePs + pmNoRabEstablishSuccessPacketInteractiveHs
        ) / NULLIF(SUM(
            pmTotNoRrcConnectReqCs - pmNoLoadSharingRrcConnCs
          + pmNoNormalNasSignReleaseCs + pmNoSystemNasSignReleaseCs
          + pmNoRabEstablishAttemptSpeech + pmTotNoRrcConnectReqPs
          - pmNoLoadSharingRrcConnPs + pmNoNormalNasSignReleasePs
          + pmNoSystemNasSignReleasePs + pmNoRabEstablishAttemptPacketInteractiveHs
        ), 0) AS [3G_CSSR_SR],
        100 * SUM(pmNoSystemRabReleaseSpeech)
          / NULLIF(SUM(pmNoRabEstablishAttemptSpeech), 0) AS [3G_CALL_DROP]
    FROM dc.DC_E_RAN_UCELL_raw
    WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
      AND {like_3g}
    GROUP BY DATE_ID, hour_id, {rbs3}
),
t4g AS (
    SELECT
        DATE_ID,
        hour_id,
        {rbs4} AS RBS,
        100 * (1 - (SUM(pmcelldowntimeAuto)
             / NULLIF((3600.0 * (COUNT(eutrancellfdd) / 4.0)), 0))) AS [4G_Avail],
        100 * SUM(pmErabEstabSuccInit + pmErabEstabSuccAdded)
          / NULLIF(SUM(pmErabEstabAttInit + pmErabEstabAttAdded), 0) AS ERAB_SR,
        100 * SUM(pmErabRelAbnormalEnbAct + pmErabRelAbnormalMmeAct)
          / NULLIF(SUM(pmErabRelAbnormalEnbAct + pmErabRelAbnormalMmeAct
                     + pmErabRelMme + pmErabRelNormalEnb + pmErabRelAbnormalEnb), 0) AS ERAB_DR,
        SUM(pmPdcpVolUlDrb + pmPdcpVolUlSrb) / (1000.0 * 8)
          + SUM(pmPdcpVolDlDrb + pmPdcpVolDlSrb) / (1000.0 * 8) AS TOT_DATA_VOL_MB_4G,
        100 * SUM(pmS1SigConnEstabSucc * pmErabEstabSuccInit)
          / NULLIF(SUM((pmRrcConnEstabAtt - pmRrcConnEstabAttReatt) * pmErabEstabAttInit), 0) AS CSSR_4G,
        AVG(CASE WHEN pmUeThpTimeUl > 0 THEN pmUeThpVolUl / pmUeThpTimeUl END) AS UE_UL_Thrput_Mbps,
        AVG(CASE WHEN pmUeThpTimeDl > 0
                 THEN (pmPdcpVolDlDrb - pmPdcpVolDlDrbLastTTI) / pmUeThpTimeDl END) AS UE_DL_Thrput_Mbps
    FROM dc.DC_E_ERBS_EUTRANCELLFDD_raw
    WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
      AND {like_4g}
    GROUP BY DATE_ID, hour_id, {rbs4}
),
t5du AS (
    SELECT
        date_id AS DATE_ID,
        hour_id,
        {rbs5d} AS RBS,
        (8.0 * SUM(pmMacVolUl)) / (900.0 * 1000 * 1000) AS [UL_thrput_Mbps],
        (8.0 * SUM(pmMacVolDl)) / (900.0 * 1000 * 1000) AS [DL_thrput_Mbps],
        SUM(pmActiveUeDlMax) AS [DL_Max_Actv_Users],
        SUM(
            PmMacVolUl + pmMacVolUl
          + pmMacVolDlDrb + pmMacVolDlDrbLastSlot + pmMacVolDlDrbSingleBurst
        ) / (1000.0 * 1000 * 1000) AS [5G_Tot_Data_Vol_GB],
        100 * (1 - (SUM(pmcelldowntimeAuto)
             / NULLIF((3600.0 * COUNT(NRCellDU) / 4.0), 0))) AS [5G_Avail]
    FROM dc.DC_E_NR_NRCELLDU_raw
    WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
      AND {like_5g_du}
    GROUP BY date_id, hour_id, {rbs5d}
),
t5cu AS (
    SELECT
        date_id AS DATE_ID,
        hour_id,
        {rbs5c} AS RBS,
        100 * SUM(pmEndcSetupUeSucc)
          / NULLIF(SUM(pmEndcSetupUeAtt), 0) AS [5G_Sess_SR],
        100 * SUM(pmEndcRelUeAbnormalMenbAct + pmEndcRelUeAbnormalSgnbAct)
          / NULLIF(SUM(pmEndcRelUeNormal + pmEndcRelUeAbnormalMenb
                     + pmEndcRelUeAbnormalSgnb), 0) AS [5G_Ses_DR]
    FROM dc.DC_E_NR_NRCELLCU_raw
    WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
      AND {like_5g_cu}
    GROUP BY date_id, hour_id, {rbs5c}
),
tiub AS (
    SELECT
        DATE_ID,
        HOUR_ID AS hour_id,
        site_rbs AS RBS,
        AVG(Iub_rejection_DL) AS Iub_rejection_DL,
        AVG(Iub_rejection_UL) AS Iub_rejection_UL,
        AVG(DCH_FramesTooLate) AS DCH_FramesTooLate
    FROM (
        SELECT
            DATE_ID,
            HOUR_ID,
            site_rbs,
            Iub_rejection_DL,
            Iub_rejection_UL,
            DCH_FramesTooLate,
            RANK() OVER (
                PARTITION BY DATE_ID, HOUR_ID, site_rbs
                ORDER BY Iub_rejection_DL DESC
            ) AS rk
        FROM (
            SELECT
                DATE_ID,
                HOUR_ID,
                min_id,
                UPPER(SUBSTRING(RBS, 1, 6)) AS site_rbs,
                AVG(pmCapAllocIubHsLimitingRatioSpi03) AS Iub_rejection_DL,
                AVG(pmEdchIubLimitingRatio) AS Iub_rejection_UL,
                100 * SUM(pmDchFramesTooLate)
                  / NULLIF(SUM(pmDchFramesReceived) * 1000, 0) AS DCH_FramesTooLate
            FROM dc.DC_E_RBS_IUBDATASTREAMS_raw
            WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
              AND {like_iub}
            GROUP BY
                DATE_ID,
                HOUR_ID,
                min_id,
                UPPER(SUBSTRING(RBS, 1, 6))
        ) iub_stream
    ) ranked
    WHERE rk = 1
    GROUP BY DATE_ID, HOUR_ID, site_rbs
),
t3g_hs AS (
    SELECT
        DATE_ID,
        hour_id,
        {rbs7} AS RBS,
        SUM(pmSumHsDlRlcUserPacketThp)
          / NULLIF(SUM(pmSamplesHsDlRlcUserPacketThp), 0) AS [3G_User_Thrput_Kbps]
    FROM (
        SELECT
            DATE_ID,
            hour_id,
            utrancell,
            SUM(pmSumHsDlRlcUserPacketThp) AS pmSumHsDlRlcUserPacketThp,
            SUM(pmSamplesHsDlRlcUserPacketThp) AS pmSamplesHsDlRlcUserPacketThp
        FROM dc.DC_E_RAN_HSDSCH_raw
        WHERE DATE_ID BETWEEN '{date_from}' AND '{date_to}'
          AND {like_3g_hs}
        GROUP BY DATE_ID, hour_id, utrancell, RNC
    ) hs_cell
    GROUP BY DATE_ID, hour_id, {rbs7}
),
keys AS (
    SELECT DATE_ID, hour_id, RBS FROM t2g
    UNION
    SELECT DATE_ID, hour_id, RBS FROM t3g
    UNION
    SELECT DATE_ID, hour_id, RBS FROM t4g
    UNION
    SELECT DATE_ID, hour_id, RBS FROM t5du
    UNION
    SELECT DATE_ID, hour_id, RBS FROM t5cu
    UNION
    SELECT DATE_ID, hour_id, RBS FROM tiub
    UNION
    SELECT DATE_ID, hour_id, RBS FROM t3g_hs
)
SELECT
    k.DATE_ID,
    k.hour_id,
    k.RBS,
    t2g.[2G_Avail],
    t2g.[2G_CSSR],
    t2g.TCH_ACC_RATE,
    t2g.SDCCH_ACC_RATE,
    t2g.TCH_CONG,
    t2g.SDCCH_CONG,
    t2g.TCH_DROP,
    t2g.SDCCH_DROP,
    t2g.SDCCH_TRAFFIC,
    t2g.TCH_TRAFFIC,
    t2g.TOT_SMS,
    t3g.[3G_Avail],
    t3g.[3G_CSSR_SR],
    t3g.HS_RAB_DR,
    t3g.[3G_CALL_DROP],
    tiub.Iub_rejection_DL,
    tiub.Iub_rejection_UL,
    tiub.DCH_FramesTooLate,
    t3g_hs.[3G_User_Thrput_Kbps],
    t3g.CS_VOICE_ERL_3G,
    t3g.TOT_VOL_MB_3G,
    t4g.[4G_Avail],
    t4g.CSSR_4G,
    t4g.ERAB_SR,
    t4g.ERAB_DR,
    t4g.UE_UL_Thrput_Mbps,
    t4g.UE_DL_Thrput_Mbps,
    t4g.TOT_DATA_VOL_MB_4G,
    t5du.[5G_Avail],
    t5cu.[5G_Sess_SR],
    t5cu.[5G_Ses_DR],
    t5du.[5G_Tot_Data_Vol_GB],
    t5du.[UL_thrput_Mbps],
    t5du.[DL_thrput_Mbps],
    t5du.[DL_Max_Actv_Users]
FROM keys k
LEFT JOIN t2g
  ON k.DATE_ID = t2g.DATE_ID AND k.hour_id = t2g.hour_id AND k.RBS = t2g.RBS
LEFT JOIN t3g
  ON k.DATE_ID = t3g.DATE_ID AND k.hour_id = t3g.hour_id AND k.RBS = t3g.RBS
LEFT JOIN tiub
  ON k.DATE_ID = tiub.DATE_ID AND k.hour_id = tiub.hour_id AND k.RBS = tiub.RBS
LEFT JOIN t3g_hs
  ON k.DATE_ID = t3g_hs.DATE_ID AND k.hour_id = t3g_hs.hour_id AND k.RBS = t3g_hs.RBS
LEFT JOIN t4g
  ON k.DATE_ID = t4g.DATE_ID AND k.hour_id = t4g.hour_id AND k.RBS = t4g.RBS
LEFT JOIN t5du
  ON k.DATE_ID = t5du.DATE_ID AND k.hour_id = t5du.hour_id AND k.RBS = t5du.RBS
LEFT JOIN t5cu
  ON k.DATE_ID = t5cu.DATE_ID AND k.hour_id = t5cu.hour_id AND k.RBS = t5cu.RBS
ORDER BY k.DATE_ID, k.hour_id, k.RBS
""".strip()


def _odbc_drivers() -> List[str]:
    try:
        return list(pyodbc.drivers())
    except Exception:
        return []


def connect_ericsson(conn_str: Optional[str] = None) -> pyodbc.Connection:
    """Connect to Ericsson ENIQ / Sybase IQ (DSN=reader2)."""
    cs = (conn_str or config.ERICSSON_CONN).strip()
    try:
        conn = pyodbc.connect(cs)
        try:
            # Some IQ drivers expose timeout; ignore if unsupported
            conn.timeout = config.DB_QUERY_TIMEOUT_SECONDS
        except Exception:
            pass
        return conn
    except Exception as exc:
        raise RuntimeError(f"Could not connect to Ericsson OSS (reader2): {exc}") from exc


def connect_sql(
    conn_str: Optional[str] = None,
    *,
    timeout: Optional[int] = None,
) -> pyodbc.Connection:
    """SQL Server connection (recipients / CONFIG_DATA)."""
    primary = conn_str or config.DEFAULT_SQL_CONN
    login_timeout = int(timeout if timeout is not None else config.DB_CONN_TIMEOUT_SECONDS)

    def _with_login_timeout(cs: str) -> str:
        if "LoginTimeout=" in cs or "Connection Timeout=" in cs:
            return cs
        if cs.upper().startswith("DSN="):
            return cs  # never inject SQL Server options into Ericsson DSN
        sep = "" if cs.endswith(";") else ";"
        return f"{cs}{sep}LoginTimeout={login_timeout};Connection Timeout={login_timeout};"

    candidates = [_with_login_timeout(primary)]
    drivers = _odbc_drivers()
    for drv in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", "SQL Server"):
        if drv in drivers and "ODBC Driver 17 for SQL Server" in primary:
            swapped = primary.replace("ODBC Driver 17 for SQL Server", drv)
            candidates.append(_with_login_timeout(swapped))

    last_err: Optional[Exception] = None
    seen: set[str] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            conn = pyodbc.connect(candidate, timeout=login_timeout)
            try:
                conn.timeout = config.DB_QUERY_TIMEOUT_SECONDS
            except Exception:
                pass
            return conn
        except Exception as exc:
            last_err = exc
            LOGGER.warning("SQL Server connect failed: %s", exc)
    raise RuntimeError(f"Could not connect to SQL Server: {last_err}") from last_err


def _fetch_dataframe(conn: pyodbc.Connection, sql: str) -> pd.DataFrame:
    """Execute via cursor — more reliable on Sybase IQ than pandas.read_sql alone."""
    cur = conn.cursor()
    try:
        cur.execute(sql)
        if cur.description is None:
            return pd.DataFrame()
        columns = [c[0] for c in cur.description]
        rows = cur.fetchall()
        return pd.DataFrame.from_records(rows, columns=columns)
    finally:
        try:
            cur.close()
        except Exception:
            pass


def fetch_kpis(
    site_ids: Sequence[str],
    date_from: str,
    date_to: str,
    *,
    conn_str: Optional[str] = None,
) -> pd.DataFrame:
    """Pull multi-RAT KPIs from Ericsson OSS (ERICSSON_CONN / DSN=reader2)."""
    sql = build_kpi_sql(site_ids, date_from, date_to)
    retries = getattr(config, "ERICSSON_RETRY_ATTEMPTS", config.DB_RETRY_ATTEMPTS)
    delay = getattr(config, "ERICSSON_RETRY_DELAY_SECONDS", config.DB_RETRY_DELAY_SECONDS)
    last_err: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        try:
            LOGGER.info(
                "Fetching KPIs from Ericsson OSS attempt %d/%d | sites=%s | %s → %s",
                attempt,
                retries,
                list(site_ids),
                date_from,
                date_to,
            )
            conn = connect_ericsson(conn_str)
            try:
                df = _fetch_dataframe(conn, sql)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
            LOGGER.info("Fetched %d KPI row(s) from Ericsson.", len(df))
            return _normalize_dataframe(df)
        except Exception as exc:
            last_err = exc
            LOGGER.warning("Ericsson KPI fetch failed (%d): %s", attempt, exc)
            if attempt < retries:
                time.sleep(delay)
    raise RuntimeError(f"Ericsson KPI fetch failed: {last_err}") from last_err


def _canonical_column_name(name: str) -> str:
    """Map ODBC/SQL aliases to stable pandas column names."""
    key = (
        str(name)
        .strip()
        .lower()
        .replace(" ", "_")
        .replace("(", "")
        .replace(")", "")
        .replace("%", "")
        .replace("__", "_")
    )
    aliases = {
        "2g_avail": "2G_Avail",
        "2g_cssr": "2G_CSSR",
        "3g_avail": "3G_Avail",
        "3g_cssr_sr": "3G_CSSR_SR",
        "3g_user_thrput_kbps": "3G_User_Thrput_Kbps",
        "4g_avail": "4G_Avail",
        "cssr_4g": "CSSR_4G",
        "5g_avail": "5G_Avail",
        "5g_sess_sr_or_endc_setup_sr": "5G_Sess_SR",
        "5g_sess_sr": "5G_Sess_SR",
        "5g_ses_dr": "5G_Ses_DR",
        "5g_tot_data_vol_gb": "5G_Tot_Data_Vol_GB",
        "tot_data_vol_mb_4g": "TOT_DATA_VOL_MB_4G",
        "tot_vol_mb_3g": "TOT_VOL_MB_3G",
        "cs_voice_erl_3g": "CS_VOICE_ERL_3G",
        "ul_thrput_mbps": "UL_thrput_Mbps",
        "dl_thrput_mbps": "DL_thrput_Mbps",
        "dl_max_actv_users": "DL_Max_Actv_Users",
        "rate_of_dch_framestoolate": "DCH_FramesTooLate",
        "_dch_framestoolate_new": "DCH_FramesTooLate",
    }
    return aliases.get(key, str(name).strip())


def _normalize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out.columns = [_canonical_column_name(c) for c in out.columns]
    if "DATE_ID" in out.columns:
        out["DATE_ID"] = pd.to_datetime(out["DATE_ID"], errors="coerce").dt.date
    if "hour_id" in out.columns:
        out["hour_id"] = pd.to_numeric(out["hour_id"], errors="coerce")
    if "RBS" in out.columns:
        out["RBS"] = out["RBS"].astype(str).str.strip().str.upper()
    numeric_cols = [c for c in out.columns if c not in {"DATE_ID", "hour_id", "RBS"}]
    for col in numeric_cols:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    # IUB ratios are 0-100 in Ericsson; drop corrupt counter spikes
    for col in ("Iub_rejection_DL", "Iub_rejection_UL"):
        if col in out.columns:
            s = out[col]
            out[col] = s.where(s.isna() | (s <= 100), np.nan)
    # Keep script column arrangement; append any extra DB columns at the end
    ordered = [c for c in KPI_COLUMN_ORDER if c in out.columns]
    extras = [c for c in out.columns if c not in ordered]
    return out[ordered + extras] if ordered else out


def aggregate_for_charts(df: pd.DataFrame) -> pd.DataFrame:
    """Daily mean for rate KPIs; daily sum for volume/count. One row per day (or hour if 1 day)."""
    if df is None or df.empty:
        return pd.DataFrame()

    mean_cols = [
        "2G_Avail", "2G_CSSR", "TCH_ACC_RATE", "SDCCH_ACC_RATE",
        "TCH_CONG", "SDCCH_CONG", "TCH_DROP", "SDCCH_DROP",
        "SDCCH_TRAFFIC", "TCH_TRAFFIC",
        "3G_Avail", "3G_CSSR_SR", "HS_RAB_DR", "3G_CALL_DROP",
        "Iub_rejection_DL", "Iub_rejection_UL", "DCH_FramesTooLate",
        "3G_User_Thrput_Kbps", "CS_VOICE_ERL_3G",
        "4G_Avail", "CSSR_4G", "ERAB_SR", "ERAB_DR",
        "UE_UL_Thrput_Mbps", "UE_DL_Thrput_Mbps",
        "5G_Avail", "5G_Sess_SR", "5G_Ses_DR",
        "UL_thrput_Mbps", "DL_thrput_Mbps",
    ]
    sum_cols = [
        "TOT_SMS", "TOT_VOL_MB_3G",
        "TOT_DATA_VOL_MB_4G", "5G_Tot_Data_Vol_GB", "DL_Max_Actv_Users",
    ]

    dates = df["DATE_ID"].dropna().unique()
    group_key = ["DATE_ID", "hour_id"] if len(dates) <= 1 else ["DATE_ID"]
    work = df.copy()

    agg: dict = {}
    for c in mean_cols:
        if c in work.columns:
            agg[c] = "mean"
    for c in sum_cols:
        if c in work.columns:
            agg[c] = "sum"
    if not agg:
        return pd.DataFrame()

    out = work.groupby(group_key, as_index=False).agg(agg)
    if "hour_id" in out.columns:
        out = out.sort_values(["DATE_ID", "hour_id"])
        out["label"] = out.apply(
            lambda r: f"{r['DATE_ID']} {int(r['hour_id']):02d}:00"
            if pd.notna(r.get("hour_id")) else str(r["DATE_ID"]),
            axis=1,
        )
    else:
        out = out.sort_values(["DATE_ID"])
        out["label"] = out["DATE_ID"].astype(str)
    return out


def default_date_window(days_back: int = 7) -> Tuple[str, str]:
    today = date.today()
    start = today.fromordinal(today.toordinal() - days_back)
    return start.isoformat(), today.isoformat()


def format_sites_table(site_lines: Iterable[str]) -> str:
    rows = []
    for line in site_lines:
        text = (line or "").strip()
        if not text:
            continue
        rows.append((text, "2G,3G,4G,5G"))
    if not rows:
        return ""
    lines = ["SITE\tTECHNOLOGIES"]
    for site, tech in rows:
        lines.append(f"{site}\t{tech}")
    return "\n".join(lines)
