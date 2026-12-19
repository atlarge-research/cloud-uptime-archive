"""Compare output/gcp_status_feed.parquet with the published files and known incidents.

    python -m cloud_rebuild.sources.gcp_compare <dir with 20xx_fixed_infra_cloud.parquet>

Published GCP rows are matched to rebuilt incidents on first_notification (within 2 min) plus
service id or name: the feed's ``created`` / first update time never changes between versions,
while begin/end/text do.
"""

import sys
from pathlib import Path

import pandas as pd

from .. import config

KNOWN = Path(__file__).resolve().parents[2] / "tests" / "known_incidents.csv"


def load_published(trace_dir: Path) -> pd.DataFrame:
    parts = []
    for y in (2018, 2019, 2020):
        p = pd.read_parquet(trace_dir / f"{y}_fixed_infra_cloud.parquet")
        p = p[p["vendor"] == "GCP"].copy()
        p["file_year"] = y
        parts.append(p)
    pub = pd.concat(parts, ignore_index=True)
    for c in ("event_start_time", "event_end_time", "first_notification", "last_notification"):
        pub[c] = pd.to_datetime(pub[c]).dt.tz_localize("UTC")
    return pub


def compare_published(df: pd.DataFrame, pub: pd.DataFrame) -> str:
    out = []
    # Published first_notification is the feed's 'created'; the rebuild uses the first update
    # time, which differs from 'created' by seconds (5 incidents by > 1 h). Match within 2 min,
    # preferring the same service_id, then the same service_name, then the nearest time.
    mine = df[["service_id", "service_name", "first_notification", "incident_id", "start_time", "end_time",
               "regions", "scope"]].rename(columns={"service_id": "service_id_r", "service_name": "service_name_r"})
    pub = pub.reset_index()
    m = pub.assign(_k=1).merge(mine.assign(_k=1), on="_k", suffixes=("", "_r")).drop(columns="_k")
    m["_dt"] = (m["first_notification"] - m["first_notification_r"]).abs()
    m = m[m["_dt"] <= pd.Timedelta(minutes=2)]
    same_id = (m["service_id"].astype(object) == m["service_id_r"].astype(object)).astype(int)
    same_name = (m["service_name"].astype(str).str.strip() == m["service_name_r"].astype(object)).astype(int)
    m["_rank"] = -(2 * same_id + same_name)
    m = m.sort_values(["index", "_rank", "_dt"]).drop_duplicates("index")
    m = pub.merge(m[["index", "incident_id", "start_time", "end_time", "regions", "scope", "_rank", "_dt"]],
                  on="index", how="left")
    # Fallback for rows whose 'created' is far from every update time (backdated updates):
    # same service_id and published start within 1 day of the final begin, nearest.
    un = m["incident_id"].isna()
    fb = m.loc[un, ["index", "service_id", "event_start_time"]].merge(mine, left_on="service_id", right_on="service_id_r")
    fb["_ds"] = (fb["event_start_time"] - fb["start_time"]).abs()
    fb = fb[fb["_ds"] <= pd.Timedelta(days=1)].sort_values(["index", "_ds"]).drop_duplicates("index").set_index("index")
    for c in ("incident_id", "start_time", "end_time", "regions", "scope"):
        m.loc[m["index"].isin(fb.index), c] = m.loc[m["index"].isin(fb.index), "index"].map(fb[c])
    by_start = len(fb)
    by_time_only = int(((m["_rank"] == 0) & m["incident_id"].notna()).sum())
    out.append("| year | published rows | matched rows | distinct incidents matched | rebuilt incidents (start year) | rebuilt not in published |")
    out.append("|---|---|---|---|---|---|")
    for y in (2018, 2019, 2020):
        py = m[m["file_year"] == y]
        ids = set(py["incident_id"].dropna())
        ry = df[df["start_time"].dt.year == y]
        out.append(f"| {y} | {len(py)} | {py['incident_id'].notna().sum()} | {len(ids)} | {len(ry)} | "
                   f"{(~ry['incident_id'].isin(set(m['incident_id'].dropna()))).sum()} |")
    mm = m[m["incident_id"].notna()]
    ds = (mm["event_start_time"] - mm["start_time"]).abs()
    de = (mm["event_end_time"] - mm["end_time"]).abs()
    out.append("")
    out.append(f"Matched on time only (service renamed): {by_time_only}; exact first_notification: "
               f"{int((m['_dt'] == pd.Timedelta(0)).sum())}, within 2 min: {int(m['_dt'].notna().sum())}, "
               f"by service + start (fallback): {by_start}")
    out.append(f"Matched published rows: {len(mm)}; rows per matched incident: "
               f"{mm.groupby('incident_id').size().value_counts().sort_index().to_dict()}")
    out.append(f"Start equal to final feed begin: {(ds == pd.Timedelta(0)).sum()}, differs: {(ds > pd.Timedelta(0)).sum()} "
               f"(median diff of differing rows {ds[ds > pd.Timedelta(0)].median()}, max {ds.max()})")
    out.append(f"End equal to final feed end: {(de == pd.Timedelta(0)).sum()}, differs: {(de > pd.Timedelta(0)).sum()}, "
               f"published end missing/rebuilt end missing: {de.isna().sum()}")
    one = mm.groupby("incident_id").apply(lambda g: (g["event_start_time"] == g["start_time"]).any(), include_groups=False)
    out.append(f"Matched incidents with at least one published row having the final start: {one.sum()} of {len(one)}")
    out.append(f"Published location values: {pub['location'].fillna('<NA>').value_counts().to_dict()}")
    un = m[m["incident_id"].isna()]
    out.append(f"Unmatched published rows: {len(un)}")
    for r in un.head(10).itertuples():
        out.append(f"  - {r.service_id} {r.event_start_time} {str(r.description)[:80]!r}")
    return "\n".join(out)


def compare_known(df: pd.DataFrame) -> str:
    if not KNOWN.exists():
        return "known_incidents.csv not found"
    k = pd.read_csv(KNOWN)
    k = k[k["provider"] == "gcp"]
    out = ["| known incident | official start-end (UTC) | rebuilt id | feed start-end (UTC) | regions / scope (rebuilt) | known regions / scope |",
           "|---|---|---|---|---|---|"]
    for r in k.itertuples():
        key = str(r.official_url).rstrip("/").split("/incident/")[-1].split("/incidents/")[-1]
        hit = df[df["incident_id"] == key]
        s, e = pd.Timestamp(r.start_utc), pd.Timestamp(r.end_utc)
        if hit.empty:
            out.append(f"| {r.name} | {s:%Y-%m-%d %H:%M}-{e:%H:%M} | not in feed ({key}) | | | {r.regions if isinstance(r.regions, str) else ''} / {r.scope} |")
            continue
        h = hit.iloc[0]
        fs = "NaT" if pd.isna(h.start_time) else f"{h.start_time:%Y-%m-%d %H:%M}"
        fe = "NaT" if pd.isna(h.end_time) else f"{h.end_time:%Y-%m-%d %H:%M}"
        out.append(f"| {r.name} | {s:%Y-%m-%d %H:%M} - {e:%Y-%m-%d %H:%M} | {key} | {fs} - {fe} | "
                   f"{h.regions or '-'} / {h.scope} ({h.location_source}) | {r.regions if isinstance(r.regions, str) else '-'} / {r.scope} |")
    return "\n".join(out)


def location_table(df: pd.DataFrame) -> str:
    y = df["start_time"].dt.year.rename("year")
    has = df["regions"].ne("") | df["scope"].ne("unspecified")
    t = pd.crosstab(y, df["location_source"].where(has, "none"))
    return t.to_markdown()


def main(argv):
    df = pd.read_parquet(config.OUTPUT / "gcp_status_feed.parquet")
    if argv:
        print(compare_published(df, load_published(Path(argv[0]))))
        print()
    print(compare_known(df))
    print()
    print(location_table(df))


if __name__ == "__main__":
    main(sys.argv[1:])
