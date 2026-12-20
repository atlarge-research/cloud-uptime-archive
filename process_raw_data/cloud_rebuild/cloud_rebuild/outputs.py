"""Stage 5: write the release files from the per-source outputs.

Per provider, an incidents file (one row per incident as the provider published it) and an
impacts file (one row per incident x service x region, keyed by incident_id):

- aws: aws_status_feed + aws_health_dashboard. The two are the same public AWS posts (identical
  keys and times over their May 2022 - Apr 2023 overlap), so the old feed is used up to its end
  and the Health Dashboard pulls after that.
- gcp: gcp_status_feed.
- azure: azure_incidents (status posts, matched with the dashboard, plus dashboard-only outages).

The impacts files get metro, subdivision and country from data/regions.csv.
"""

import shutil
from pathlib import Path

import pandas as pd

from . import config, schema

RELEASE = config.OUTPUT / "release"
REGIONS = Path(__file__).resolve().parent / "data" / "regions.csv"


def _read(name: str) -> pd.DataFrame:
    return pd.read_parquet(config.OUTPUT / f"{name}.parquet")


def aws() -> tuple[pd.DataFrame, pd.DataFrame]:
    feed, hd = _read("aws_status_feed"), _read("aws_health_dashboard")
    # Keys are service|post-time in both, so overlapping incidents have the same incident_id.
    hd = hd[~hd["incident_id"].isin(feed["incident_id"])]
    hd_impacts = _read("aws_health_dashboard_impacts")
    impacts = pd.concat([_read("aws_status_feed_impacts"), hd_impacts[hd_impacts["incident_id"].isin(hd["incident_id"])]])
    return pd.concat([feed, hd], ignore_index=True), impacts


def add_geography(impacts: pd.DataFrame) -> pd.DataFrame:
    geo = pd.read_csv(REGIONS, dtype=str, keep_default_na=False)[["provider", "region", "metro", "subdivision", "country"]]
    out = impacts.drop(columns=["metro", "subdivision", "country"]).merge(geo, on=["provider", "region"], how="left")
    unknown = out.loc[(out["region"] != "") & out["country"].isna(), ["provider", "region"]].drop_duplicates()
    assert unknown.empty, f"regions missing from {REGIONS.name}: {unknown.values.tolist()}"
    return out


def run() -> None:
    shutil.rmtree(RELEASE, ignore_errors=True)
    RELEASE.mkdir(parents=True)
    providers = {
        "aws": aws(),
        "gcp": (_read("gcp_status_feed"), _read("gcp_status_feed_impacts")),
        "azure": (_read("azure_incidents"), _read("azure_impacts")),
    }
    for provider, (incidents, impacts) in providers.items():
        incidents = schema.conform(incidents).sort_values(["start_time", "incident_id"], na_position="last").reset_index(drop=True)
        impacts = schema.conform(add_geography(impacts), schema.IMPACT_COLUMNS)
        impacts = impacts.sort_values(["start_time", "incident_id", "service", "region"], na_position="last").reset_index(drop=True)
        problems = schema.validate(incidents) + schema.validate_impacts(impacts, incidents)
        assert not problems, f"{provider}: {problems}"
        incidents.to_parquet(RELEASE / f"{provider}_incidents.parquet", index=False)
        impacts.to_parquet(RELEASE / f"{provider}_impacts.parquet", index=False)
        years = incidents["start_time"].fillna(incidents["first_seen"]).dt.year.value_counts().sort_index()
        print(f"{provider}: {len(incidents)} incidents, {len(impacts)} impact rows; "
              + ", ".join(f"{int(y)}:{n}" for y, n in years.items()))
    shutil.copy(config.OUTPUT.parent / "RELEASE_README.md", RELEASE / "README.md")
