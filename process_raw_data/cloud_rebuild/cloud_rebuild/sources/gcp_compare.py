"""Compare output/gcp_status_feed.parquet with the published files and known incidents.

    python -m cloud_rebuild.sources.gcp_compare <dir with 20xx_fixed_infra_cloud.parquet>

Published GCP rows are matched to rebuilt incidents on first_notification plus service id or name:
the feed's ``created`` time never changes between versions, while begin/end/text do.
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
    mine = df.assign(fn=df["first_notification"].dt.floor("s"))
    pub = pub.assign(fn=pub["first_notification"].dt.floor("s"))
    m = pub.reset_index().merge(
        mine[["service_id", "service_name", "fn", "incident_id", "start_time", "end_time", "regions", "scope"]],
        on="fn", how="left", suffixes=("", "_r"))
    # Several rebuilt incidents can share a created time (multi-product outages): prefer the
    # same service_id, then the same service_name. (New-era service ids are opaque product ids.)
    same_id = (m["service_id"].astype(object) == m["service_id_r"].astype(object)).astype(int)
    same_name = (m["service_name"].astype(str).str.strip() == m["service_name_r"].astype(object)).astype(int)
    m["_rank"] = -(2 * same_id + same_name)
    m = m.sort_values(["index", "_rank"]).drop_duplicates("index")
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
    out.append(f"Matched on created time only (service renamed): {by_time_only}")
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
