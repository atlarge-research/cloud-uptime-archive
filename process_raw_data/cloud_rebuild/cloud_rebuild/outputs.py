"""Stage 5: write the release files from the per-source outputs.

Per provider, an incidents file (one row per event as the provider reported it) and an impacts
file (one row per event x service x region, keyed by incident_id; source_id = the original post):

- aws: aws_events, which groups the per-service posts of the old feed into events and keeps the
  Health Dashboard events (already one per event) after the feed ends.
- gcp: gcp_events, written by the gcp_status_feed stage (posts that GCP links to one parent
  incident are joined).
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


def add_geography(impacts: pd.DataFrame) -> pd.DataFrame:
    geo = pd.read_csv(REGIONS, dtype=str, keep_default_na=False)[["provider", "region", "metro", "subdivision", "country"]]
    out = impacts.drop(columns=["metro", "subdivision", "country"]).merge(geo, on=["provider", "region"], how="left")
    unknown = out.loc[(out["region"] != "") & out["country"].isna(), ["provider", "region"]].drop_duplicates()
    assert unknown.empty, f"regions missing from {REGIONS.name}: {unknown.values.tolist()}"
    return out


def run() -> None:
    providers = {
        "aws": (_read("aws_events"), _read("aws_events_impacts")),
        "gcp": (_read("gcp_events"), _read("gcp_events_impacts")),
        "azure": (_read("azure_incidents"), _read("azure_impacts")),
    }
    # Build and validate everything before replacing the existing release.
    tables = {}
    for provider, (incidents, impacts) in providers.items():
        incidents = schema.conform(incidents).sort_values(["start_time", "incident_id"], na_position="last").reset_index(drop=True)
        impacts = schema.conform(add_geography(impacts), schema.IMPACT_COLUMNS)
        impacts = impacts.sort_values(["start_time", "incident_id", "source_id", "service", "region"], na_position="last").reset_index(drop=True)
        problems = schema.validate(incidents) + schema.validate_impacts(impacts, incidents)
        assert not problems, f"{provider}: {problems}"
        tables[provider] = incidents, impacts
    shutil.rmtree(RELEASE, ignore_errors=True)
    RELEASE.mkdir(parents=True)
    for provider, (incidents, impacts) in tables.items():
        incidents.to_parquet(RELEASE / f"{provider}_incidents.parquet", index=False)
        impacts.to_parquet(RELEASE / f"{provider}_impacts.parquet", index=False)
        years = incidents["start_time"].fillna(incidents["first_seen"]).dt.year.value_counts().sort_index()
        print(f"{provider}: {len(incidents)} incidents ({int(incidents['has_review'].sum())} with review), "
              f"{len(impacts)} impact rows; " + ", ".join(f"{int(y)}:{n}" for y, n in years.items()))
    shutil.copy(config.OUTPUT.parent / "RELEASE_README.md", RELEASE / "README.md")
