"""Cross-checks for the Azure sources (run after the three stages):

    python -m cloud_rebuild.sources.azure_validate

Prints the comparisons used in output/azure_*.notes.md:
- azure_status_history vs the published *_fixed_infra_cloud.parquet (2018-2020);
- azure_status_history vs azure_dashboard (Nov 2017 - Apr 2020 overlap);
- azure_pir_history vs azure_status_history / azure_dashboard;
- all three vs tests/known_incidents.csv.
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from .. import config
from . import azure_common as ac

ROOT = Path(__file__).resolve().parents[2]
TRACES = Path(os.environ.get("CUA_TRACES", ROOT.parent.parent / "traces"))
KNOWN = ROOT / "tests" / "known_incidents.csv"
TOL = pd.Timedelta(minutes=5)


def load(source: str) -> pd.DataFrame:
    df = pd.read_parquet(config.OUTPUT / f"{source}.parquet")
    x = config.WORK / f"{source}.extra.parquet"
    if x.exists():
        df = df.merge(pd.read_parquet(x), on="incident_id", how="left")
    return df


def published() -> pd.DataFrame:
    parts = []
    for y in (2018, 2019, 2020):
        p = TRACES / f"{y}_fixed_infra_cloud.parquet"
        if p.exists():
            d = pd.read_parquet(p)
            d = d[d["vendor"] == "Azure"].copy()
            d["year"] = y
            parts.append(d)
    d = pd.concat(parts, ignore_index=True)
    d["start"] = pd.to_datetime(d["event_start_time"]).dt.tz_localize("UTC")
    d["end"] = pd.to_datetime(d["event_end_time"]).dt.tz_localize("UTC")
    return d


def history_vs_published(h: pd.DataFrame) -> None:
    p = published()
    print("## history vs published (Azure rows)")
    for y in (2018, 2019, 2020):
        py = p[p["year"] == y]
        hy = h[h["start_time"].dt.year == y]
        hs = hy["start_time"].dropna()
        p_match = py["start"].map(lambda t: ((hs - t).abs() <= TOL).any())
        ps = py["start"]
        h_match = hs.map(lambda t: ((ps - t).abs() <= TOL).any())
        dup_pub = py.duplicated(["start"]).sum()
        print(f"- {y}: published {len(py)} rows ({py['start'].nunique()} distinct start times, {dup_pub} repeated), "
              f"rebuilt {len(hy)}; published rows with a rebuilt incident at the same start (±5 min): "
              f"{int(p_match.sum())}; rebuilt incidents found in published: {int(h_match.sum())}/{len(hs)}")
        miss = py[~p_match]
        for r in miss.head(8).itertuples():
            print(f"    published only: {r.start} {str(r.service_name)[:60]!r} loc={str(r.location)[:40]!r}")
        hm = hy[hy["start_time"].notna()][~h_match.values]
        for r in hm.head(8).itertuples():
            print(f"    rebuilt only:   {r.start_time} {r.title[:70]!r}")
    pl = p["location"].fillna("")
    print(f"- published location values that are not regions: "
          f"{int(pl.isin(['Multi-region', 'Global', 'global', 'Unknown', 'all']).sum())}/{len(p)}; "
          f"locations containing '(Tracking ID': {int(pl.str.contains('Tracking ID').sum())}")


def _overlap(a0, a1, b0, b1, tol=pd.Timedelta(0)):
    return (a0 <= b1 + tol) & (b0 <= a1 + tol)


def history_vs_dashboard(h: pd.DataFrame, d: pd.DataFrame, lo="2017-11-22", hi="2020-04-22") -> None:
    print(f"## history vs dashboard ({lo} - {hi})")
    lo, hi = pd.Timestamp(lo, tz="UTC"), pd.Timestamp(hi, tz="UTC")
    hh = h[(h["start_time"] >= lo) & (h["start_time"] < hi) & h["start_time"].notna()].copy()
    dd = d[(d["start_time"] >= lo) & (d["start_time"] < hi)].copy()
    # the dashboard interval as bounds: (previous snapshot, end]
    dd["lo"] = pd.to_datetime(dd["_prev_snapshot"], utc=True).fillna(dd["start_time"])
    tol = pd.Timedelta(hours=1)
    rows = []
    dmatched = set()
    for r in hh.itertuples():
        end = r.end_time if pd.notna(r.end_time) else r.start_time
        cand = dd[_overlap(dd["lo"], dd["end_time"], r.start_time, end, tol)]
        if r.regions:
            hreg = set(r.regions.split(";"))
            cand = cand[cand["regions"].map(lambda s: bool(set(s.split(";")) & hreg) if s else True)]
        if len(cand):
            dmatched |= set(cand["incident_id"])
            first = cand["start_time"].min()
            last = cand["end_time"].max()
            rows.append({"id": r.incident_id, "n": len(cand), "start_delay_h": (first - r.start_time).total_seconds() / 3600,
                         "end_delay_h": (last - end).total_seconds() / 3600 if pd.notna(r.end_time) else None})
        else:
            rows.append({"id": r.incident_id, "n": 0})
    m = pd.DataFrame(rows)
    got = m[m["n"] > 0]
    print(f"- history incidents with a start time: {len(hh)}; with >=1 overlapping dashboard incident "
          f"(time overlap ±1 h, sharing a region when both have regions): {len(got)} ({len(got) / max(len(hh), 1):.0%})")
    if len(got):
        q = got["start_delay_h"].quantile([0.1, 0.5, 0.9]).round(2).to_dict()
        e = got["end_delay_h"].dropna().quantile([0.1, 0.5, 0.9]).round(2).to_dict()
        print(f"- dashboard first_seen - history start (h), quantiles 10/50/90%: {q}")
        print(f"- dashboard end - history end (h), quantiles 10/50/90%: {e}")
    print(f"- dashboard incidents in the period: {len(dd)}; overlapping a history incident: {len(dmatched)} "
          f"({len(dmatched) / max(len(dd), 1):.0%})")
    # dashboard "events": incidents starting at the same snapshot
    ev = dd.groupby("start_time").size()
    print(f"- dashboard incidents by distinct start snapshot: {len(ev)} distinct start snapshots")


def pir_vs_dashboard(p: pd.DataFrame, d: pd.DataFrame) -> None:
    print("## PIR vs dashboard (all years)")
    d = d.copy()
    d["lo"] = pd.to_datetime(d["_prev_snapshot"], utc=True).fillna(d["start_time"])
    tol = pd.Timedelta(hours=1)
    tids = set()
    for s in d["_banner_tids"].fillna(""):
        tids |= set(x for x in s.split(";") if x)
    out = []
    p = p.rename(columns={"_tracking_id": "tracking_id"})
    for r in p[p["start_time"].notna()].itertuples():
        end = r.end_time if pd.notna(r.end_time) else r.start_time
        cand = d[_overlap(d["lo"], d["end_time"], r.start_time, end, tol)]
        if r.regions:
            hreg = set(r.regions.split(";"))
            cand = cand[cand["regions"].map(lambda s: bool(set(s.split(";")) & hreg) if s else True)]
        out.append({"year": r.start_time.year, "match": len(cand) > 0, "tid_banner": r.tracking_id in tids})
    o = pd.DataFrame(out)
    print(o.groupby("year").agg(pir=("match", "size"), with_dashboard_overlap=("match", "sum"),
                                tracking_id_in_banner=("tid_banner", "sum")).to_string())


def known(h, p, d) -> None:
    if not KNOWN.exists():
        print("known_incidents.csv not found")
        return
    k = pd.read_csv(KNOWN)
    k = k[k["provider"] == "azure"]
    print("## known incidents")
    d = d.copy()
    d["lo"] = pd.to_datetime(d["_prev_snapshot"], utc=True).fillna(d["start_time"])
    for r in k.itertuples():
        s, e = pd.Timestamp(r.start_utc), pd.Timestamp(r.end_utc)
        line = [f"- {r.name} ({s:%Y-%m-%d %H:%M} - {e:%Y-%m-%d %H:%M})"]
        for name, df in (("history", h), ("pir", p)):
            hit = df[(df["start_time"] - s).abs() <= pd.Timedelta(hours=2)]
            if len(hit):
                x = hit.iloc[0]
                line.append(f"{name}: {x['start_time']:%m-%d %H:%M}-{x['end_time']:%m-%d %H:%M} regions={x['regions'] or '-'} scope={x['scope']}"
                            if pd.notna(x["end_time"]) else f"{name}: start {x['start_time']:%m-%d %H:%M}, no end")
            else:
                line.append(f"{name}: -")
        dh = d[_overlap(d["lo"], d["end_time"], s, e)]
        if len(dh):
            line.append(f"dashboard: {len(dh)} incidents, first_seen {dh['start_time'].min():%m-%d %H:%M}, "
                        f"end {dh['end_time'].max():%m-%d %H:%M}, services {', '.join(dh['service_name'].head(4))}")
        else:
            line.append("dashboard: -")
        print("; ".join(line))


def coverage(h, p, d) -> None:
    print("## per-year counts (by start_time)")
    y = lambda df: df["start_time"].dt.year
    ev = d.groupby(y(d))["start_time"].nunique()
    poll = d.assign(p=d["time_flags"].str.split(";").str[0]).groupby([y(d), "p"]).size().unstack(fill_value=0)
    t = pd.DataFrame({
        "history": h.groupby(y(h)).size(),
        "pir": p.groupby(y(p)).size(),
        "dashboard_incidents": d.groupby(y(d)).size(),
        "dashboard_start_snapshots": ev,
        "dashboard_services": d.groupby(y(d))["service_name"].nunique(),
    }).fillna(0).astype(int)
    print(t.join(poll).to_string())
    print("history without start:", int(h["start_time"].isna().sum()), "without end:", int(h["end_time"].isna().sum()))
    print("pir without start:", int(p["start_time"].isna().sum()), "without end:", int(p["end_time"].isna().sum()))
    for name, df in (("history", h), ("pir", p), ("dashboard", d)):
        f = df["time_flags"].str.split(";").explode()
        print(name, "flags:", f[f != ""].value_counts().to_dict())
        print(name, "location_source:", df["location_source"].value_counts().to_dict(), "scope:", df["scope"].value_counts().to_dict())


def history_not_in_pir(h, p) -> None:
    print("## overlap-period history incidents not in the PIR list")
    tids = set(p["_tracking_id"]) - {""}
    st = set(p["start_time"].dropna())
    for lo, hi in (("2019-11-20", "2020-05-01"), ("2024-07-01", "2025-05-01")):
        hh = h[(h["start_time"] >= pd.Timestamp(lo, tz="UTC")) & (h["start_time"] < pd.Timestamp(hi, tz="UTC"))]
        for tid, start, title in zip(hh["_tracking_id"], hh["start_time"], hh["title"]):
            if tid not in tids and start not in st:
                print(f"- {start} {title[:80]} ({tid or 'no tracking id'})")


def main() -> None:
    h, p, d = load("azure_status_history"), load("azure_pir_history"), load("azure_dashboard")
    coverage(h, p, d)
    history_not_in_pir(h, p)
    history_vs_published(h)
    history_vs_dashboard(h, d)
    pir_vs_dashboard(p, d)
    known(h, p, d)


if __name__ == "__main__":
    main()
