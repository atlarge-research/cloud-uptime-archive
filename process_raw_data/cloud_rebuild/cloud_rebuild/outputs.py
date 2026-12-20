"""Stage 4: write the release files from the per-source outputs.

Comparable sources are combined into one file per provider; sources that are not
comparable stay separate:

- aws_incidents.parquet: aws_status_feed + aws_health_dashboard. The two are the same
  public AWS posts (identical keys and times over their May 2022 - Apr 2023 overlap), so
  the old feed is used up to its end and the Health Dashboard pulls after that.
- gcp_incidents.parquet: gcp_status_feed.
- azure_status_posts.parquet: azure_status_history + azure_pir_history. Both are the posts on
  Azure's public status history (identical text, times and regions where they overlap); the
  snapshots also hold posts Azure removed later, so their version is kept when both have it.
- azure_dashboard.parquet, azure_dashboard_cells.parquet: reconstructed from status icons, with
  polling precision, kept apart from the posts.
"""

import shutil

import pandas as pd

from . import config, schema

RELEASE = config.OUTPUT / "release"


def _read(source: str) -> pd.DataFrame:
    return pd.read_parquet(config.OUTPUT / f"{source}.parquet")


def aws() -> pd.DataFrame:
    feed = _read("aws_status_feed")
    hd = _read("aws_health_dashboard")
    # Keys are service|post-time in both, so overlapping incidents have the same incident_id.
    return pd.concat([feed, hd[~hd["incident_id"].isin(feed["incident_id"])]], ignore_index=True)


def azure_posts() -> pd.DataFrame:
    history = _read("azure_status_history")
    pir = _read("azure_pir_history")
    # Tracking-ID posts have the same incident_id (azure:<tracking id>) in both.
    return pd.concat([history, pir[~pir["incident_id"].isin(history["incident_id"])]], ignore_index=True)


def run() -> None:
    shutil.rmtree(RELEASE, ignore_errors=True)
    RELEASE.mkdir(parents=True)
    files = {
        "aws_incidents": aws(),
        "gcp_incidents": _read("gcp_status_feed"),
        "azure_status_posts": azure_posts(),
        "azure_dashboard": _read("azure_dashboard"),
        "azure_dashboard_cells": _read("azure_dashboard_cells"),
    }
    for name, df in files.items():
        df = schema.conform(df).sort_values(["start_time", "incident_id"], na_position="last").reset_index(drop=True)
        problems = schema.validate(df)
        assert not problems, f"{name}: {problems}"
        df.to_parquet(RELEASE / f"{name}.parquet", index=False)
        years = df["start_time"].fillna(df["first_seen"]).dt.year.value_counts().sort_index()
        print(f"{name}: {len(df)} rows; " + ", ".join(f"{int(y)}:{n}" for y, n in years.items()))
    shutil.copy(config.OUTPUT.parent / "RELEASE_README.md", RELEASE / "README.md")
