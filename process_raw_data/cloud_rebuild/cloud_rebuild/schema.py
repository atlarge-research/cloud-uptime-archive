"""Common incident schema for every source.

Each source module returns a DataFrame with exactly these columns (``validate``
enforces it). Sources that are not comparable are written to separate files, but
they share this schema so they can be loaded the same way.
"""

import pandas as pd

UTC_TS = "datetime64[ns, UTC]"

COLUMNS = {
    # Identity
    "provider": "string",          # aws | azure | gcp
    "source": "string",            # e.g. aws_status_feed, azure_dashboard (see README)
    "incident_id": "string",       # stable key within the source
    "service_id": "string",        # provider service key, e.g. ec2-us-east-1, compute
    "service_name": "string",
    "title": "string",
    "description": "string",       # plain text, final version seen
    "severity_raw": "string",      # provider's own level, verbatim (e.g. "2", "medium", "Warning")
    "severity": "string",          # informational | degraded | outage | "" (unknown); see README
    "has_review": "boolean",       # a post-incident review of this event was published (text found)
    "review_url": "string",        # event-specific link to that review, "" if none is known
    # Time (all UTC)
    "start_time": UTC_TS,
    "end_time": UTC_TS,
    "time_source": "string",       # how start/end were derived (see README)
    "time_flags": "string",        # ';'-separated quality flags, empty if none
    "first_notification": UTC_TS,  # first provider update, if known
    "last_notification": UTC_TS,   # last provider update, if known
    "start_precision_min": "Int64",  # how far the true start can be from start_time, in minutes
    "end_precision_min": "Int64",    # same for end_time
    "first_seen": UTC_TS,          # first snapshot containing the incident (snapshot sources)
    "last_seen": UTC_TS,           # last snapshot containing the incident
    # Location
    "regions": "string",           # ';'-separated canonical region codes, empty if unspecified
    "location_raw": "string",      # location text as found in the source
    "location_source": "string",   # service_id | title | text | feed_field | dashboard_cell | none
    "scope": "string",             # regional | multi_region | global | unspecified
}

TIME_COLUMNS = [c for c, t in COLUMNS.items() if t == UTC_TS]

# One row per incident x service x region (region or service empty when the source gives none).
IMPACT_COLUMNS = {
    "provider": "string",
    "incident_id": "string",       # key into the provider's incidents file
    "source_id": "string",         # the original post / record this row comes from (e.g. an AWS post id)
    "service": "string",
    "region": "string",            # canonical region code, empty if unspecified
    "metro": "string",             # filled in by the outputs stage from data/regions.csv
    "subdivision": "string",       # ISO 3166-2 (state/province), e.g. US-VA
    "country": "string",
    "start_time": UTC_TS,
    "end_time": UTC_TS,
    "start_precision_min": "Int64",
    "end_precision_min": "Int64",
    "severity": "string",          # informational | degraded | outage | ""
    "severity_raw": "string",
    "evidence": "string",          # service_id | text | feed_unpaired | dashboard_cell | post
}

SEVERITIES = {"informational", "degraded", "outage", ""}
EVIDENCE = {"service_id", "text", "feed_unpaired", "dashboard_cell", "post"}

SCOPES = {"regional", "multi_region", "global", "unspecified"}
LOCATION_SOURCES = {"service_id", "title", "text", "feed_field", "dashboard_cell", "none"}


def empty(columns: dict = COLUMNS) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in columns.items()})


def conform(df: pd.DataFrame, columns: dict = COLUMNS) -> pd.DataFrame:
    """Add missing columns, order them, and cast to the schema types."""
    out = df.copy()
    for c, t in columns.items():
        if c not in out:
            out[c] = pd.NaT if t == UTC_TS else ({"Int64": pd.NA, "boolean": False}.get(t, ""))
    out = out[list(columns)]
    for c, t in columns.items():
        if t == UTC_TS:
            out[c] = pd.to_datetime(out[c], utc=True)
        elif t == "Int64":
            out[c] = pd.to_numeric(out[c]).astype("Int64")
        elif t == "boolean":
            out[c] = out[c].fillna(False).astype("boolean")
        else:
            out[c] = out[c].fillna("").astype("string")
    return out


def validate(df: pd.DataFrame) -> list[str]:
    """Return a list of schema problems (empty list = valid)."""
    problems = []
    if list(df.columns) != list(COLUMNS):
        problems.append(f"columns differ from schema: {list(df.columns)}")
        return problems
    if df["incident_id"].duplicated().any():
        problems.append(f"{df['incident_id'].duplicated().sum()} duplicate incident_id")
    bad_scope = set(df["scope"]) - SCOPES
    if bad_scope:
        problems.append(f"unknown scope values {bad_scope}")
    bad_ls = set(df["location_source"]) - LOCATION_SOURCES
    if bad_ls:
        problems.append(f"unknown location_source values {bad_ls}")
    both = df["start_time"].notna() & df["end_time"].notna()
    neg = (df.loc[both, "end_time"] < df.loc[both, "start_time"]).sum()
    if neg:
        problems.append(f"{neg} rows with end_time < start_time")
    bad_sev = set(df["severity"]) - SEVERITIES
    if bad_sev:
        problems.append(f"unknown severity values {bad_sev}")
    unspecified_with_regions = ((df["scope"] == "unspecified") & (df["regions"] != "") & (df["location_source"] == "none")).sum()
    if unspecified_with_regions:
        problems.append(f"{unspecified_with_regions} rows with regions but location_source=none")
    return problems


def validate_impacts(df: pd.DataFrame, incidents: pd.DataFrame) -> list[str]:
    """Return a list of problems in an impacts table (empty list = valid)."""
    problems = []
    if list(df.columns) != list(IMPACT_COLUMNS):
        return [f"columns differ from impact schema: {list(df.columns)}"]
    if (df["source_id"] == "").any():
        problems.append(f"{(df['source_id'] == '').sum()} impact rows without source_id")
    orphans = ~df["incident_id"].isin(incidents["incident_id"])
    if orphans.any():
        problems.append(f"{orphans.sum()} impact rows without an incident")
    missing = ~incidents["incident_id"].isin(df["incident_id"])
    if missing.any():
        problems.append(f"{missing.sum()} incidents without an impact row")
    for col, allowed in (("severity", SEVERITIES), ("evidence", EVIDENCE)):
        bad = set(df[col]) - allowed
        if bad:
            problems.append(f"unknown {col} values {bad}")
    if df.duplicated(["incident_id", "source_id", "service", "region", "start_time"]).any():
        problems.append("duplicate (incident_id, source_id, service, region, start_time) rows")
    both = df["start_time"].notna() & df["end_time"].notna()
    if (df.loc[both, "end_time"] < df.loc[both, "start_time"]).any():
        problems.append("impact rows with end_time < start_time")
    return problems
