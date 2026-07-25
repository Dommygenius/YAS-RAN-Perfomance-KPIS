"""Generate Excel-Pivot-style sample charts (all 13 sites, smoothed, right legend)."""

from __future__ import annotations

import os
from datetime import date, timedelta

import numpy as np
import pandas as pd

import config
from charts import FULL_CHART_SPECS, ChartSpec, render_chart_png

SAMPLE_SITES = [
    "DAR125", "DAR270", "DAR278", "DAR298", "DAR361",
    "MSH022", "MTR015", "MTR039", "MTR035",
    "DAR285", "DAR415", "DAR522", "MWZ121",
]


def _synth_df() -> pd.DataFrame:
    """Mock data with all script KPI columns (for sample preview when Analyze not run)."""
    start = date(2026, 7, 1)
    hours = [0, 5, 10, 15, 20]
    rows = []
    rng = np.random.default_rng(7)
    for d in range(14):
        day = start + timedelta(days=d)
        for hr in hours:
            for rbs in SAMPLE_SITES:
                avail_4g = 100.0
                cssr_4g = 99.5
                erab_sr = 99.8
                avail_2g = 99.9
                cssr_2g = 99.5
                avail_3g = 99.7
                cssr_3g = 99.2
                avail_5g = 99.5
                sess_5g = 99.0
                iub_dl = 0.05 + rng.random() * 0.08
                iub_ul = 0.04 + rng.random() * 0.07

                if day.day == 12 and hr == 10 and rbs in {"DAR522", "MWZ121", "DAR278"}:
                    avail_4g = 84.5 + rng.random() * 1.5
                    cssr_4g = avail_4g - rng.random() * 0.5
                if day.day == 12 and hr == 10 and rbs in {"DAR278", "DAR522"}:
                    iub_dl = 2.5 + rng.random() * 0.8
                    iub_ul = 1.8 + rng.random() * 0.6

                rows.append(
                    {
                        "DATE_ID": day.isoformat(),
                        "hour_id": hr,
                        "RBS": rbs,
                        "2G_Avail": avail_2g,
                        "2G_CSSR": cssr_2g,
                        "TCH_ACC_RATE": 98.0 + rng.random(),
                        "SDCCH_ACC_RATE": 99.0 + rng.random() * 0.5,
                        "TCH_CONG": rng.random() * 0.5,
                        "SDCCH_CONG": rng.random() * 0.3,
                        "TCH_DROP": 0.1 + rng.random() * 0.2,
                        "SDCCH_DROP": 0.05 + rng.random() * 0.1,
                        "SDCCH_TRAFFIC": 1.0 + rng.random() * 2,
                        "TCH_TRAFFIC": 5.0 + rng.random() * 10,
                        "TOT_SMS": int(100 + rng.random() * 500),
                        "3G_Avail": avail_3g,
                        "3G_CSSR_SR": cssr_3g,
                        "HS_RAB_DR": 0.5 + rng.random() * 0.5,
                        "3G_CALL_DROP": 0.3 + rng.random() * 0.3,
                        "Iub_rejection_DL": iub_dl,
                        "Iub_rejection_UL": iub_ul,
                        "DCH_FramesTooLate": rng.random() * 0.5,
                        "3G_User_Thrput_Kbps": 800 + rng.random() * 400,
                        "CS_VOICE_ERL_3G": 2.0 + rng.random() * 5,
                        "TOT_VOL_MB_3G": 500 + rng.random() * 1000,
                        "4G_Avail": avail_4g,
                        "CSSR_4G": cssr_4g,
                        "ERAB_SR": erab_sr,
                        "ERAB_DR": 0.2 + rng.random() * 0.3,
                        "UE_UL_Thrput_Mbps": 1.0 + rng.random() * 3,
                        "UE_DL_Thrput_Mbps": 5.0 + rng.random() * 15,
                        "TOT_DATA_VOL_MB_4G": 1000 + rng.random() * 5000,
                        "5G_Avail": avail_5g,
                        "5G_Sess_SR": sess_5g,
                        "5G_Ses_DR": 0.3 + rng.random() * 0.4,
                        "5G_Tot_Data_Vol_GB": 10 + rng.random() * 50,
                        "UL_thrput_Mbps": 2.0 + rng.random() * 8,
                        "DL_thrput_Mbps": 20 + rng.random() * 80,
                        "DL_Max_Actv_Users": int(5 + rng.random() * 20),
                    }
                )
    return pd.DataFrame(rows)


def main() -> None:
    out_dir = os.path.join(config.REPORTS_DIR, "samples")
    os.makedirs(out_dir, exist_ok=True)
    df = _synth_df()
    for spec in FULL_CHART_SPECS:
        png = render_chart_png(df, spec, required_sites=SAMPLE_SITES)
        if not png:
            print(f"FAIL {spec.title}")
            continue
        path = os.path.join(out_dir, f"sample_{spec.title}.png")
        with open(path, "wb") as fh:
            fh.write(png)
        print(f"OK  {path}  sites={len(SAMPLE_SITES)}  bytes={len(png)}")


if __name__ == "__main__":
    main()
