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
    # Time (all UTC)
    "start_time": UTC_TS,
    "end_time": UTC_TS,
    "time_source": "string",       # how start/end were derived (see README)
    "time_flags": "string",        # ';'-separated quality flags, empty if none
    "first_notification": UTC_TS,  # first provider update, if known
    "last_notification": UTC_TS,   # last provider update, if known
    "first_seen": UTC_TS,          # first snapshot containing the incident (snapshot sources)
    "last_seen": UTC_TS,           # last snapshot containing the incident
    # Location
    "regions": "string",           # ';'-separated canonical region codes, empty if unspecified
    "location_raw": "string",      # location text as found in the source
    "location_source": "string",   # service_id | title | text | feed_field | dashboard_cell | none
    "scope": "string",             # regional | multi_region | global | unspecified
}

TIME_COLUMNS = [c for c, t in COLUMNS.items() if t == UTC_TS]

SCOPES = {"regional", "multi_region", "global", "unspecified"}
LOCATION_SOURCES = {"service_id", "title", "text", "feed_field", "dashboard_cell", "none"}


def empty() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in COLUMNS.items()})


def conform(df: pd.DataFrame) -> pd.DataFrame:
    """Add missing columns, order them, and cast to the schema types."""
    out = df.copy()
    for c, t in COLUMNS.items():
        if c not in out:
            out[c] = pd.NaT if t == UTC_TS else ""
    out = out[list(COLUMNS)]
    for c, t in COLUMNS.items():
        if t == UTC_TS:
            out[c] = pd.to_datetime(out[c], utc=True)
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
    unspecified_with_regions = ((df["scope"] == "unspecified") & (df["regions"] != "") & (df["location_source"] == "none")).sum()
    if unspecified_with_regions:
        problems.append(f"{unspecified_with_regions} rows with regions but location_source=none")
    return problems
