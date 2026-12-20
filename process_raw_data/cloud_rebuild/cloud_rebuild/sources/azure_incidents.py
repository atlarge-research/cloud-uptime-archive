"""azure_incidents: one Azure incident file from the three Azure sources (run after them).

1. Posts are the primary rows: azure_status_history + azure_pir_history, deduplicated by incident_id
   (the history row wins: it has first_seen/last_seen; both have identical times and regions).
2. Each dashboard outage is matched to posts: by tracking ID (incl. aliases) first; otherwise by time
   overlap (post window vs dashboard bounds, +-6 h) and compatible location (shared region when both
   name regions, else the same cloud: public / Gov / China / Germany), never with a post carrying a
   different tracking ID than the outage; a candidate must also share words with the outage (title /
   service names, region words excluded) or a named dashboard service, or share a region with a
   cell-based outage. Accepted with exactly one such candidate, or when one is better supported than
   all others (more shared words) (flag ``matched_by_time``). Several equally supported candidates,
   or only weak (time-and-location only) ones: no match, ``possible_match:<ids>`` on the outage.
3. Matched posts keep their own times and text. A post without regions takes the matched outages'
   regions (location_source dashboard_cell, ``regions_from_dashboard``); severity = highest of the
   matched outages (``severity_from_dashboard``); ``dashboard_outage:<id>`` for each matched outage.
4. Unmatched dashboard outages are rows of their own (source azure_dashboard, ``dashboard_only``).
5. azure_impacts: incidents with dashboard detail get the outages' (service, region) interval rows
   (evidence dashboard_cell, own times and poll precision; banner-only outages: evidence post); posts
   without dashboard detail get service x post regions (evidence post).
"""

from __future__ import annotations

import re
from collections import defaultdict

import pandas as pd

from .. import config, schema
from .azure_common import REGION_NAMES, impact_summary
from .azure_dashboard import cloud_of
from .azure_validate import _words

SOURCE = "azure_incidents"
TOL = pd.Timedelta(hours=6)
SEV_ORDER = {"": 0, "informational": 1, "degraded": 2, "outage": 3}

_GOV_RE = re.compile(r"\bAzure\s+Gov(?:ernment)?\b|\bUS\s*Gov\b|\bUSGov\b|\bDoD\b|\bGovernment\s+Cloud\b", re.I)
_CHINA_RE = re.compile(r"\bAzure\s+China\b|\bChina\b|\b21Vianet\b", re.I)


def _load(name: str) -> pd.DataFrame:
    df = pd.read_parquet(config.OUTPUT / f"{name}.parquet")
    x = config.WORK / f"{name}.extra.parquet"
    if x.exists():
        df = df.merge(pd.read_parquet(x), on="incident_id", how="left")
    return df


def post_clouds(row) -> set[str]:
    """Clouds a post is about: from its regions, else from its wording, else public."""
    if row["regions"]:
        return {cloud_of(c) for c in row["regions"].split(";")}
    text = f"{row['title']} {row['description'][:800]}"
    out = set()
    if _GOV_RE.search(text):
        out.add("gov")
    if _CHINA_RE.search(row["title"]) or re.search(r"\bAzure\s+China\b", text):
        out.add("china")
    return out or {"public"}


def dash_clouds(row) -> set[str]:
    if row["regions"]:
        return {cloud_of(c) for c in row["regions"].split(";")}
    raw = row["location_raw"] or ""
    out = {cloud_of(x.strip()) for x in raw.split(";") if x.strip()}
    return out or {"public"}


def _tids(v) -> set[str]:
    return set(x for x in (v or "").split(";") if x) if isinstance(v, str) else set()


def match(posts: pd.DataFrame, dash: pd.DataFrame) -> tuple[dict, dict, dict]:
    """(post_id -> [(outage_id, how)], outage_id -> post_id, outage_id -> [possible post ids])."""
    by_tid = {t: pid for pid, t in zip(posts["incident_id"], posts["_tracking_id"]) if t}
    p = posts[posts["start_time"].notna()].copy()
    p["_end"] = p["end_time"].fillna(p["start_time"])
    p["_clouds"] = [post_clouds(r) for r in p.to_dict("records")]
    p["_regs"] = p["regions"].map(lambda s: set(s.split(";")) if s else set())
    post_matches: dict[str, list] = defaultdict(list)
    out_match: dict[str, str] = {}
    possible: dict[str, list] = {}
    for o in dash.sort_values(["start_time", "incident_id"]).to_dict("records"):
        otids = _tids(o.get("_banner_tids"))
        hit = sorted({by_tid[t] for t in otids if t in by_tid})
        if hit:
            for pid in hit:
                post_matches[pid].append((o["incident_id"], "tracking_id"))
            out_match[o["incident_id"]] = hit[0]
            continue
        lo = pd.to_datetime(o.get("_prev_snapshot"), utc=True)
        lo = o["start_time"] if pd.isna(lo) else lo
        c = p[(p["start_time"] <= o["end_time"] + TOL) & (lo - TOL <= p["_end"])]
        if otids:  # an outage with its own tracking ID never matches a post with another one
            c = c[c["_tracking_id"] == ""]
        oregs = set(o["regions"].split(";")) if o["regions"] else set()
        oclouds = dash_clouds(o)
        keep = [(bool(set(r) & oregs) if (r and oregs) else bool(set(cl) & oclouds))
                for r, cl in zip(c["_regs"], c["_clouds"])]
        c = c[pd.Series(keep, index=c.index, dtype=bool)]
        # a time overlap alone is weak: require shared words / a named dashboard service, or a shared
        # region with a cell-based outage
        score = [support_score(post, o) or (0.5 if (set(r) & oregs and o["_rule"] != 4) else 0)
                 for post, r in zip(c.to_dict("records"), c["_regs"])]
        weak = c[[x == 0 for x in score]]
        ranked = sorted(((sc, pid) for sc, pid in zip(score, c["incident_id"]) if sc > 0), reverse=True)
        if len(ranked) > 1 and ranked[0][0] > ranked[1][0]:
            c = c[c["incident_id"] == ranked[0][1]]  # one candidate clearly better supported
        else:
            c = c[c["incident_id"].isin([pid for _, pid in ranked])]
        if len(c) == 1:
            pid = c["incident_id"].iloc[0]
            post_matches[pid].append((o["incident_id"], "time"))
            out_match[o["incident_id"]] = pid
        elif len(c) > 1 or len(weak):
            possible[o["incident_id"]] = sorted(set(c["incident_id"]) | set(weak["incident_id"]))
    return post_matches, out_match, possible


_REGION_WORDS = {w for n in REGION_NAMES.values() for w in _words(n)} | {"us", "uk", "gov", "usgov", "dod"}


def support_score(post: dict, outage: dict) -> float:
    """Shared words (region words excluded) between the post title and the outage's title / service
    names, +2 if a dashboard service is named in the post's title or impact section; 0 = no support."""
    svcs = [x for x in (outage["service_name"] or "").split(";") if x]
    text = f"{post['title']} {impact_summary(post['description'])}".lower()
    words = _words(post["title"]) - _REGION_WORDS
    shared = words & ((_words(outage["title"]) | {w for x in svcs for w in _words(x)}) - _REGION_WORDS)
    return len(shared) + (2 if any(x.lower() in text for x in svcs) else 0)


def _add_flags(flags: str, new: list[str]) -> str:
    return ";".join(dict.fromkeys([f for f in flags.split(";") if f] + new))


def build(posts: pd.DataFrame, dash: pd.DataFrame, dash_imp: pd.DataFrame, post_imp: pd.DataFrame):
    post_matches, out_match, possible = match(posts, dash)
    dmap = {r["incident_id"]: r for r in dash.to_dict("records")}
    rows = []
    for r in posts.to_dict("records"):
        ms = post_matches.get(r["incident_id"], [])
        if ms:
            outs = [dmap[oid] for oid, _ in ms]
            flags = [f"dashboard_outage:{oid}" for oid, _ in ms]
            if any(how == "time" for _, how in ms):
                flags.append("matched_by_time")
            sev = max((o["severity"] for o in outs), key=lambda x: SEV_ORDER[x])
            if sev:
                r["severity"] = sev
                r["severity_raw"] = max((o["severity_raw"] for o in outs if o["severity"] == sev), default="")
                flags.append("severity_from_dashboard")
            if not r["regions"]:
                regs = list(dict.fromkeys(c for o in outs for c in o["regions"].split(";") if c))
                if regs:
                    r["regions"] = ";".join(regs)
                    r["location_raw"] = "; ".join(dict.fromkeys(o["location_raw"] for o in outs if o["location_raw"]))
                    r["location_source"] = "dashboard_cell"
                    if r["scope"] == "unspecified":
                        r["scope"] = "multi_region" if len(regs) > 1 else "regional"
                    flags.append("regions_from_dashboard")
            r["time_flags"] = _add_flags(r["time_flags"], flags)
        r["_dash"] = [oid for oid, _ in ms]
        rows.append(r)
    for o in dash.to_dict("records"):
        oid = o["incident_id"]
        if oid in out_match:
            continue
        flags = ["dashboard_only"]
        if oid in possible:
            flags.append("possible_match:" + ",".join(possible[oid]))
        o["time_flags"] = _add_flags(o["time_flags"], flags)
        o["_dash"] = [oid]
        rows.append(o)
    df = pd.DataFrame(rows)
    # impacts
    di = dash_imp.groupby("incident_id")
    parts = []
    for r in df[["incident_id", "_dash"]].to_dict("records"):
        if r["_dash"]:
            x = pd.concat([di.get_group(oid) for oid in r["_dash"] if oid in di.groups], ignore_index=True)
            x["incident_id"] = r["incident_id"]
            parts.append(x)
    imp = pd.concat(parts, ignore_index=True) if parts else dash_imp.iloc[0:0]
    no_dash = df.loc[df["_dash"].map(len) == 0, "incident_id"]
    imp = pd.concat([imp, post_imp[post_imp["incident_id"].isin(no_dash)]], ignore_index=True)
    # one row per (incident, service, region, start): several outages of one post may repeat a cell
    imp = imp.sort_values(["incident_id", "service", "region", "start_time", "end_time"])
    imp = imp.drop_duplicates(["incident_id", "service", "region", "start_time"], keep="last")
    stats = {
        "posts": len(posts),
        "posts_with_dashboard": sum(1 for v in post_matches.values() if v),
        "by_tracking_id": sum(1 for v in post_matches.values() if any(h == "tracking_id" for _, h in v)),
        "by_time": sum(1 for v in post_matches.values() if v and all(h == "time" for _, h in v)),
        "outages_matched": len(out_match),
        "possible_match": len(possible),
    }
    return df, imp, stats


def run() -> pd.DataFrame:
    hist = _load("azure_status_history")
    pir = _load("azure_pir_history")
    posts = pd.concat([hist, pir], ignore_index=True).drop_duplicates("incident_id", keep="first")
    posts["_tracking_id"] = posts["_tracking_id"].fillna("")
    dash = _load("azure_dashboard")
    dash_imp = pd.read_parquet(config.OUTPUT / "azure_dashboard_impacts.parquet")
    post_imp = pd.concat([pd.read_parquet(config.OUTPUT / f"{n}_impacts.parquet")
                          for n in ("azure_status_history", "azure_pir_history")]).drop_duplicates(
        ["incident_id", "service", "region", "start_time"])
    df, imp, stats = build(posts, dash, dash_imp, post_imp)
    out = schema.conform(df)
    problems = schema.validate(out)
    assert problems == [], problems
    imp = schema.conform(imp, schema.IMPACT_COLUMNS)
    problems = schema.validate_impacts(imp, out)
    assert problems == [], problems
    out.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    imp.to_parquet(config.OUTPUT / "azure_impacts.parquet", index=False)
    print(f"{SOURCE}: {len(out)} rows ({out['source'].value_counts().to_dict()}); azure_impacts: {len(imp)} rows "
          f"({imp['evidence'].value_counts().to_dict()})")
    print("matching:", stats)
    y = out["start_time"].fillna(out["first_seen"]).dt.year
    donly = out["time_flags"].str.contains("dashboard_only")
    print(pd.DataFrame({"posts": out[out["source"] != "azure_dashboard"].groupby(y).size(),
                        "posts_with_dashboard": out[out["time_flags"].str.contains("dashboard_outage:")].groupby(y).size(),
                        "dashboard_only": out[donly].groupby(y).size(),
                        "possible_match": out[out["time_flags"].str.contains("possible_match:")].groupby(y).size()})
          .fillna(0).astype(int).to_string())
    print("severity:", out["severity"].value_counts().to_dict())
    return out
