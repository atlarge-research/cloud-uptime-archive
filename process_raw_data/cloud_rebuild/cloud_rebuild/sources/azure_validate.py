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
import re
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


_STOP = {"azure", "rca", "pir", "issue", "issues", "and", "the", "in", "of", "for", "with", "to", "a", "on",
         "mitigated", "investigating", "resolved", "multiple", "services", "service", "post", "incident",
         "review", "preliminary", "final", "us", "via", "using", "impacting", "impacted", "customers",
         "warning", "information", "critical", "non", "regional", "region", "regions", "applying", "mitigation"}


def _words(s: str) -> set[str]:
    return {w for w in ac.title_key(s or "").split() if w not in _STOP and len(w) > 2}


def tids(row) -> set[str]:
    out = set()
    for c in ("_tracking_id", "_banner_tids"):
        v = row.get(c)
        if isinstance(v, str) and v:
            out |= set(v.split(";"))
    return out - {""}


def match(rec: dict, dash: pd.DataFrame, tol=pd.Timedelta(hours=1)) -> tuple[str, pd.DataFrame]:
    """Match one text incident against dashboard outages.

    1. exact tracking ID (outage ID or alias) -> "tracking_id";
    2. else time overlap (dashboard bounds: previous snapshot .. end, ±1 h), excluding outages whose
       tracking IDs conflict with the incident's, sharing a region when both have regions;
       "supported" if the outage's services/title share words with the incident title or a dashboard
       service is named in the incident text, else "time_only" (a candidate, not a confirmed match);
    3. else "none"."""
    rt = tids(rec)
    if rt:
        hit = dash[dash["_tids"].map(lambda x: bool(x & rt)).astype(bool)]
        if len(hit):
            return "tracking_id", hit
    if pd.isna(rec["start_time"]):
        return "none", dash.iloc[0:0]
    end = rec["end_time"] if pd.notna(rec["end_time"]) else rec["start_time"]
    c = dash[_overlap(dash["lo"], dash["end_time"], rec["start_time"], end, tol)]
    if rt:
        c = c[c["_tids"].map(lambda x: not x or bool(x & rt)).astype(bool)]
    if rec.get("regions"):
        reg = set(rec["regions"].split(";"))
        c = c[c["regions"].map(lambda s: bool(set(s.split(";")) & reg) if s else True).astype(bool)]
    if not len(c):
        return "none", c
    words = _words(rec["title"])
    text = (rec.get("title", "") + " " + ac.impact_summary(rec.get("description", ""))).lower()

    def supported(r):
        svcs = [x for x in r["service_name"].split(";") if x]
        return bool(words & (_words(r["title"]) | {w for x in svcs for w in _words(x)})) or any(x.lower() in text for x in svcs)

    sup = c[c.apply(supported, axis=1).astype(bool)]
    return ("supported", sup) if len(sup) else ("time_only", c)


def _prep(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["lo"] = pd.to_datetime(d["_prev_snapshot"], utc=True).fillna(d["start_time"])
    d["_tids"] = d.apply(tids, axis=1)
    return d


def compare(left: pd.DataFrame, d: pd.DataFrame) -> pd.DataFrame:
    d = _prep(d)
    rows = []
    for rec in left.to_dict("records"):
        how, m = match(rec, d)
        r = {"id": rec["incident_id"], "how": how, "n": len(m), "matched": ";".join(m["incident_id"])}
        if how in ("tracking_id", "supported") and pd.notna(rec["start_time"]):
            r["start_delay_h"] = (m["start_time"].min() - rec["start_time"]).total_seconds() / 3600
            if pd.notna(rec["end_time"]):
                r["end_delay_h"] = (m["end_time"].max() - rec["end_time"]).total_seconds() / 3600
        rows.append(r)
    return pd.DataFrame(rows)


def history_vs_dashboard(h: pd.DataFrame, d: pd.DataFrame, lo="2017-11-22", hi="2020-04-22") -> None:
    print(f"## history vs dashboard outages ({lo} - {hi})")
    lo, hi = pd.Timestamp(lo, tz="UTC"), pd.Timestamp(hi, tz="UTC")
    hh = h[(h["start_time"] >= lo) & (h["start_time"] < hi)]
    dd = d[(d["start_time"] >= lo) & (d["start_time"] < hi)]
    m = compare(hh, dd)
    print(f"- history incidents with a start time: {len(hh)}; match: {m['how'].value_counts().to_dict()}")
    ok = m[m["how"].isin(["tracking_id", "supported"])]
    if len(ok):
        print(f"- confirmed matches: dashboard first_seen - history start (h) 10/50/90%: "
              f"{ok['start_delay_h'].quantile([0.1, 0.5, 0.9]).round(2).to_dict()}; end delay: "
              f"{ok['end_delay_h'].dropna().quantile([0.1, 0.5, 0.9]).round(2).to_dict()}")
    conf = set(";".join(ok["matched"]).split(";")) - {""}
    cand = set(";".join(m.loc[m["how"] == "time_only", "matched"]).split(";")) - {""}
    print(f"- dashboard outages in the period: {len(dd)}; confirmed by a history incident: {len(conf)}; "
          f"only time-overlapping candidates: {len(cand - conf)}")


def pir_vs_dashboard(p: pd.DataFrame, d: pd.DataFrame) -> None:
    print("## PIR vs dashboard outages (all years)")
    m = compare(p, d).merge(p[["incident_id", "start_time"]], left_on="id", right_on="incident_id")
    m["year"] = m["start_time"].dt.year
    print(m.groupby(["year", "how"]).size().unstack(fill_value=0).to_string())


def known(h, p, d) -> None:
    if not KNOWN.exists():
        print("known_incidents.csv not found")
        return
    k = pd.read_csv(KNOWN)
    k = k[k["provider"] == "azure"]
    print("## known incidents")
    dp = _prep(d)
    for r in k.itertuples():
        s, e = pd.Timestamp(r.start_utc), pd.Timestamp(r.end_utc)
        tid = ""
        mt = re.search(r"\(([A-Z0-9_]{4}-[A-Z0-9_]{3})\)", r.name)
        if mt:
            tid = mt.group(1)
        line = [f"- {r.name} ({s:%Y-%m-%d %H:%M} - {e:%Y-%m-%d %H:%M})"]
        for name, df in (("history", h), ("pir", p)):
            hit = df[df["_tracking_id"] == tid] if tid else df.iloc[0:0]
            if not len(hit):
                hit = df[(df["start_time"] - s).abs() <= pd.Timedelta(hours=2)]
                if tid:
                    hit = hit[hit["_tracking_id"].isin(["", tid])]
            if len(hit):
                x = hit.iloc[0]
                line.append(f"{name}: {x['start_time']:%m-%d %H:%M}-{x['end_time']:%m-%d %H:%M} regions={x['regions'] or '-'} scope={x['scope']}"
                            if pd.notna(x["end_time"]) else f"{name}: start {x['start_time']:%m-%d %H:%M}, no end")
            else:
                line.append(f"{name}: -")
        rec = {"incident_id": r.name, "start_time": s, "end_time": e, "regions": r.regions if isinstance(r.regions, str) else "",
               "title": r.name, "description": r.quote, "_tracking_id": tid}
        how, m = match(rec, dp)
        if len(m):
            line.append(f"dashboard ({how}): {', '.join(m['incident_id'])}, first_seen {m['start_time'].min():%m-%d %H:%M}, "
                        f"end {m['end_time'].max():%m-%d %H:%M}, {len(set(';'.join(m['service_name']).split(';')))} services")
        else:
            line.append("dashboard: -")
        print("; ".join(line))


def coverage(h, p, d, c) -> None:
    print("## per-year counts (by start_time)")
    y = lambda df: df["start_time"].dt.year
    poll = d.assign(p=d["time_flags"].str.split(";").str[0]).groupby([y(d), "p"]).size().unstack(fill_value=0)
    t = pd.DataFrame({
        "history": h.groupby(y(h)).size(),
        "pir": p.groupby(y(p)).size(),
        "dashboard_cells": c.groupby(y(c)).size(),
        "dashboard_cell_services": c.groupby(y(c))["service_name"].nunique(),
        "dashboard_outages": d.groupby(y(d)).size(),
        **{f"outage_rule{k}": d[d["_rule"] == k].groupby(y(d)).size() for k in (1, 2, 3)},
    }).fillna(0).astype(int)
    print(t.join(poll).to_string())
    print("outage size (services):", d["_n_services"].describe().round(1).to_dict())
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
    c = load("azure_dashboard_cells")
    coverage(h, p, d, c)
    history_not_in_pir(h, p)
    history_vs_published(h)
    history_vs_dashboard(h, d)
    pir_vs_dashboard(p, d)
    known(h, p, d)


if __name__ == "__main__":
    main()
