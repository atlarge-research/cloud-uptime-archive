"""azure_incidents: one Azure incident file from the three Azure sources (run after them).

1. Posts are the primary rows: azure_status_history + azure_pir_history, deduplicated by incident_id
   (the history row wins: it has first_seen/last_seen; both have identical times and regions).
2. Each dashboard outage is matched to posts in three steps:
   a. exact ID (``exact_id_matches``): a tracking ID of the outage (banner ID or alias) that is a
      post's own ID, or an ID the post itself declares for the same incident ("Tracking IDs YTGZ-1Z8
      (Azure Public), 7LHZ-1S0 (Azure Government) and YTHP-180 (Azure China)"). An unattributed outage
      whose candidate banners all carry IDs of one post also matches. An ID that points to two posts
      matches none (ambiguous).
   b. candidate evidence (``evidence``) for the rest: time overlap (post window vs dashboard bounds,
      +-6 h) with a compatible location (shared region when both name regions, else the same cloud),
      never across different tracking IDs. Disqualified when the banner states an onset after the
      post's impact ended (+1 h) or more than 24 h before it began (an onset after the banner was
      shown is ignored as a typo); when it states an onset more than 2 h from the post's start without
      strong title agreement (>= 2 shared distinctive title words, all of the post title's words, or a
      dashboard service named in the post title: RCAs often revise the onset); or when it names an
      underlying cause ("caused by an underlying Storage incident") the post does not mention, unless
      the onsets agree or the titles agree strongly (a downstream service name is not enough).
      Service names count only for the outage's primary services (named in its banner title, or its
      only service); other cells of a multi-service outage are usually downstream. Support: distinctive words (region words excluded) shared by the post
      title and the outage/banner titles, dashboard services named in the post title, >= 2 such words
      shared with the banner body, and a banner onset within 30 min of the post's start. A dashboard
      service named only in the post body counts a little but is never enough on its own.
   c. decision (``decide``): exactly one supported candidate, or one clearly better supported than the
      others -> match (``matched_by_time``); otherwise no match, ``possible_match:<ids>`` on the outage.
   A dashboard review banner (an RCA shown on the dashboard, see azure_dashboard) is matched to the post
   with the same stated impact window (``matched_by_review_window``) before the time candidates.
3. Matched posts keep their own times and text. A post without regions takes the matched cell
   outages' regions (location_source dashboard_cell, ``regions_from_dashboard``); severity = highest of
   the matched cell outages (``severity_from_dashboard``); ``dashboard_outage:<id>`` for every matched
   outage. A matched banner-only outage (no cells) or review banner is metadata only: its id is
   recorded (a review banner also sets has_review), nothing else.
4. Unmatched dashboard outages are rows of their own (source azure_dashboard, ``dashboard_only``).
5. azure_impacts: posts matched to cell outages get those outages' (service, region) interval rows
   (evidence dashboard_cell, own times and poll precision) plus one row per post region that no cell
   covers (service "", the post's times, evidence post); other posts get service x post regions
   (evidence post); dashboard-only rows get their outage's rows.
"""

from __future__ import annotations

import re
from collections import defaultdict

import pandas as pd

from .. import config, schema
from . import azure_common as ac
from .azure_dashboard import cloud_of

SOURCE = "azure_incidents"
TOL = pd.Timedelta(hours=6)
ONSET_CONFLICT = pd.Timedelta(hours=2)
ONSET_AGREES = pd.Timedelta(minutes=30)
SEV_ORDER = {"": 0, "informational": 1, "degraded": 2, "outage": 3}
AMBIGUOUS = "<ambiguous>"

_GOV_RE = re.compile(r"\bAzure\s+Gov(?:ernment)?\b|\bUS\s*Gov\b|\bUSGov\b|\bDoD\b|\bGovernment\s+Cloud\b|\bGovernment\b", re.I)
_CHINA_RE = re.compile(r"\bAzure\s+China\b|\bChina\b|\b21Vianet\b", re.I)
_PUBLIC_RE = re.compile(r"\bAzure\s+Public\b|\bPublic\b|\bCommercial\b|\bglobal(?:ly)?\b", re.I)
_TID = r"[A-Z0-9_]{3,4}-[A-Z0-9_]{3,4}"
_DECLARED_IDS_RE = re.compile(rf"Tracking\s+IDs?\s*:?\s*((?:{_TID}[^.;\n]{{0,40}}?)+)(?:[.;\n]|$)")
_CAUSE_RE = re.compile(
    r"\b(?:caused\s+by|due\s+to|result(?:ed|ing)?\s+(?:of|from)|related\s+to)\s+an?\s+(?:underlying\s+)?"
    r"(?P<a>[A-Za-z][A-Za-z ]{1,40}?)\s+(?:incident|issue|outage|event|problem)\b"
    r"|\bunderlying\s+(?P<b>[A-Za-z][A-Za-z ]{1,30}?)\s+(?:incident|issue|outage|event|problem)\b", re.I)


def _load(name: str) -> pd.DataFrame:
    df = pd.read_parquet(config.OUTPUT / f"{name}.parquet")
    x = config.WORK / f"{name}.extra.parquet"
    if x.exists():
        df = df.merge(pd.read_parquet(x), on="incident_id", how="left")
    return df


def _ids(v) -> set[str]:
    return {x for x in v.split(";") if x} if isinstance(v, str) else set()


def post_clouds(row) -> set[str]:
    """Clouds a post is about: from its regions, else from its title/wording, else public. A post naming
    several clouds ("Azure Public / Government / China") is about all of them."""
    if row["regions"]:
        return {cloud_of(c) for c in row["regions"].split(";")}
    text = f"{row['title']} {row['description'][:800]}"
    out = set()
    if _GOV_RE.search(row["title"]) or re.search(r"\bAzure\s+Gov(?:ernment)?\b|\bUSGov\b|\bDoD\b", text):
        out.add("gov")
    if _CHINA_RE.search(row["title"]) or re.search(r"\bAzure\s+China\b", text):
        out.add("china")
    if not out or _PUBLIC_RE.search(row["title"]):
        out.add("public")
    return out


def dash_clouds(row) -> set[str]:
    if row["regions"]:
        return {cloud_of(c) for c in row["regions"].split(";")}
    out = {cloud_of(x.strip()) for x in (row["location_raw"] or "").split(";") if x.strip()}
    return out or {"public"}


def declared_ids(text: str) -> set[str]:
    """Tracking IDs a post declares for itself ("communications ... under Tracking IDs A (Azure Public),
    B (Azure Government) and C (Azure China)")."""
    out = set()
    for m in _DECLARED_IDS_RE.finditer(text or ""):
        out |= set(re.findall(_TID, m.group(1)))
    return out


# --- a. exact IDs -----------------------------------------------------------------------------

def id_index(posts: pd.DataFrame) -> dict[str, str]:
    """tracking ID -> post id; own IDs win over declared ones; an ID declared by two posts is ambiguous."""
    own = {t: pid for pid, t in zip(posts["incident_id"], posts["_tracking_id"]) if t}
    declared: dict[str, set] = defaultdict(set)
    for pid, text in zip(posts["incident_id"], posts["description"]):
        for t in declared_ids(text):
            declared[t].add(pid)
    idx = dict(own)
    for t, pids in declared.items():
        if t not in idx:
            idx[t] = next(iter(pids)) if len(pids) == 1 else AMBIGUOUS
    return idx


def exact_id_matches(posts: pd.DataFrame, dash: pd.DataFrame) -> tuple[dict[str, str], dict[str, list]]:
    """(outage id -> post id, outage id -> ambiguous post ids)."""
    idx = id_index(posts)
    matched, ambiguous = {}, {}
    for o in dash.to_dict("records"):
        own = _ids(o.get("_banner_tids"))
        cand = _ids(o.get("_cand_tids"))
        tids = own or cand
        if not tids:
            continue
        if not own and not all(t in idx for t in cand):
            continue  # candidate banners of an unattributed outage must all point to known posts
        hits = {idx[t] for t in tids if t in idx}
        if len(hits) == 1 and AMBIGUOUS not in hits:
            matched[o["incident_id"]] = next(iter(hits))
        elif hits:
            ambiguous[o["incident_id"]] = sorted(h for h in hits if h != AMBIGUOUS) or [AMBIGUOUS]
    return matched, ambiguous


# --- b. candidate evidence --------------------------------------------------------------------

def _banner_onset(o: dict):
    text = o.get("_banner_text") or ""
    if not text:
        return None
    it = ac.parse_impact_times(text[:600], o["start_time"].date())
    if it.start is None:
        return None
    onset = pd.Timestamp(it.start)
    # "Starting at 21:25 UTC" without a date: the most recent 21:25 before the banner was seen
    if "date_from_post" in it.flags and onset > o["first_seen"]:
        onset -= pd.Timedelta(days=1)
    if onset > o["last_seen"] + pd.Timedelta(hours=1):
        return None  # an onset after the banner was shown is a typo (e.g. "12:11" for 00:11 on 2021-12-16)
    return onset


_GENERIC_CAUSE = {"underlying", "cause", "root", "potential", "possible", "recent", "ongoing", "known",
                  "unknown", "single", "separate", "platform", "infrastructure", "backend", "configuration",
                  "change", "deployment", "dependency", "dependent", "upstream", "downstream", "internal"}


def _causes(o: dict) -> set[str]:
    out = set()
    for m in _CAUSE_RE.finditer(o.get("_banner_text") or ""):
        out |= ac.content_words(m.group("a") or m.group("b")) - _GENERIC_CAUSE
    return out


def evidence(post: dict, o: dict) -> tuple[float, str]:
    """(support score, disqualifier or "") of post vs dashboard outage."""
    onset = _banner_onset(o)
    start = post["start_time"]
    pend = post["end_time"] if pd.notna(post["end_time"]) else start
    if onset is not None and pd.notna(start) and (
            onset > pend + pd.Timedelta(hours=1) or onset < start - pd.Timedelta(hours=24)):
        return 0.0, "onset_outside_post_window"  # the banner's problem began after the post's ended
    banner = o.get("_banner_text") or ""
    btitle = banner.split("\n", 1)[0]
    # the outage's primary services: named in its (banner) title, or its only service; the other cells
    # of a multi-service outage are often downstream services and are no evidence on their own
    allsvcs = [x for x in (o["service_name"] or "").split(";") if x]
    svcs = [x for x in allsvcs if x.lower() in f"{o['title']} {btitle}".lower()] or (allsvcs if len(allsvcs) == 1 else [])
    pw = ac.content_words(post["title"])
    twords = ac.content_words(o["title"]) | ac.content_words(btitle)
    title_score = len(pw & twords)
    same_titles = title_score >= 2 or bool(pw and pw <= twords)  # strong title agreement
    svc_in_title = any(x.lower() in post["title"].lower() for x in svcs)
    onset_agrees = onset is not None and pd.notna(start) and abs(onset - start) <= ONSET_AGREES
    post_text = f"{post['title']} {ac.impact_summary(post['description'])}"
    causes = _causes(o)
    if causes and not causes & ac.content_words(post_text) and not (onset_agrees or same_titles):
        return 0.0, "cause_differs"  # e.g. "caused by an underlying Storage incident" for a VM post
    if onset is not None and pd.notna(start) and abs(onset - start) > ONSET_CONFLICT and not (same_titles or svc_in_title):
        return 0.0, "onset_differs"  # a different stated onset needs strong title agreement
    score = float(len(pw & (twords | {w for x in svcs for w in ac.content_words(x)})))
    score += 2 * sum(1 for x in svcs if x.lower() in post["title"].lower())
    body = pw & ac.content_words(banner)
    if len(body) >= 2:
        score += len(body)  # distinctive words of the post title in the banner body
    if onset_agrees:
        score += 2
    if score == 0 and any(x.lower() in post_text.lower() for x in allsvcs):
        score = 0.5  # a dashboard service named only in the post body: never enough on its own
    return score, ""


def time_candidates(posts: pd.DataFrame, o: dict) -> list[tuple[float, str, str]]:
    """[(score, post id, disqualifier)] for posts overlapping the outage in time and location."""
    lo = pd.to_datetime(o.get("_prev_snapshot"), utc=True)
    lo = o["start_time"] if pd.isna(lo) else lo
    c = posts[(posts["start_time"] <= o["end_time"] + TOL) & (lo - TOL <= posts["_end"])]
    if _ids(o.get("_banner_tids")):  # an outage with its own tracking ID never matches another post by time
        c = c[c["_tracking_id"] == ""]
    oregs = set(o["regions"].split(";")) if o["regions"] else set()
    oclouds = dash_clouds(o)
    out = []
    for post in c.to_dict("records"):
        regs = set(post["regions"].split(";")) if post["regions"] else set()
        if not ((regs & oregs) if (regs and oregs) else (post["_clouds"] & oclouds)):
            continue
        score, why = evidence(post, o)
        if not why and score < 1 and regs & oregs and o["_rule"] != 4:
            score = max(score, 1.0)  # a shared region with a cell-based outage
        out.append((score, post["incident_id"], why))
    return out


# --- c. decision --------------------------------------------------------------------------------

def decide(cands: list[tuple[float, str, str]]) -> tuple[str | None, list[str]]:
    """(matched post id or None, possible post ids)."""
    ok = sorted(((s, pid) for s, pid, why in cands if not why and s >= 1), reverse=True)
    weak = sorted(pid for s, pid, why in cands if why or s < 1)
    if len(ok) == 1 or (len(ok) > 1 and ok[0][0] > ok[1][0]):
        return ok[0][1], []
    return None, sorted({pid for _, pid in ok} | set(weak))


def review_window_match(posts: pd.DataFrame, o: dict) -> str | None:
    """A dashboard review banner ("RCA - Azure Email Alerts") belongs to the post with the same stated
    impact window (start and end within 5 min)."""
    rs, re_ = o.get("_review_start"), o.get("_review_end")
    if rs is None or re_ is None or pd.isna(rs) or pd.isna(re_):
        return None
    tol = pd.Timedelta(minutes=5)
    c = posts[((posts["start_time"] - rs).abs() <= tol) & ((posts["end_time"] - re_).abs() <= tol)]
    return c["incident_id"].iloc[0] if len(c) == 1 else None


def metadata_only(o: dict) -> bool:
    """Matched outages that add no impact detail to a post: banner-only outages and review banners."""
    return o["_rule"] == 4 or bool(o.get("has_review"))


def match(posts: pd.DataFrame, dash: pd.DataFrame) -> tuple[dict, dict, dict]:
    """(post_id -> [(outage_id, how)], outage_id -> post_id, outage_id -> [possible post ids])."""
    p = posts[posts["start_time"].notna()].copy()
    p["_end"] = p["end_time"].fillna(p["start_time"])
    p["_clouds"] = [post_clouds(r) for r in p.to_dict("records")]
    exact, ambiguous = exact_id_matches(posts, dash)
    post_matches: dict[str, list] = defaultdict(list)
    out_match: dict[str, str] = {}
    possible: dict[str, list] = {k: v for k, v in ambiguous.items()}
    for o in dash.sort_values(["start_time", "incident_id"]).to_dict("records"):
        oid = o["incident_id"]
        if oid in exact:
            post_matches[exact[oid]].append((oid, "tracking_id"))
            out_match[oid] = exact[oid]
            continue
        if oid in ambiguous:
            continue
        rv = review_window_match(p, o)
        if rv:
            post_matches[rv].append((oid, "review_window"))
            out_match[oid] = rv
            continue
        pid, maybe = decide(time_candidates(p, o))
        if pid:
            post_matches[pid].append((oid, "time"))
            out_match[oid] = pid
        elif maybe:
            possible[oid] = maybe
    return post_matches, out_match, possible


def _add_flags(flags: str, new: list[str]) -> str:
    return ";".join(dict.fromkeys([f for f in flags.split(";") if f] + new))


def build(posts: pd.DataFrame, dash: pd.DataFrame, dash_imp: pd.DataFrame, post_imp: pd.DataFrame):
    post_matches, out_match, possible = match(posts, dash)
    dmap = {r["incident_id"]: r for r in dash.to_dict("records")}
    rows = []
    for r in posts.to_dict("records"):
        ms = post_matches.get(r["incident_id"], [])
        cell_outs = [dmap[oid] for oid, _ in ms if not metadata_only(dmap[oid])]
        for o in (dmap[oid] for oid, _ in ms):
            if o.get("has_review") and not r["has_review"]:
                r["has_review"] = True  # the review was shown on the dashboard
                r["review_url"] = r["review_url"] or o.get("review_url", "")
        if ms:
            flags = [f"dashboard_outage:{oid}" for oid, _ in ms]
            if any(how == "time" for _, how in ms):
                flags.append("matched_by_time")
            if any(how == "review_window" for _, how in ms):
                flags.append("matched_by_review_window")
            sev = max((o["severity"] for o in cell_outs), key=lambda x: SEV_ORDER[x], default="")
            if sev:
                r["severity"] = sev
                r["severity_raw"] = max((o["severity_raw"] for o in cell_outs if o["severity"] == sev), default="")
                flags.append("severity_from_dashboard")
            if not r["regions"]:
                regs = list(dict.fromkeys(c for o in cell_outs for c in o["regions"].split(";") if c))
                if regs:
                    r["regions"] = ";".join(regs)
                    r["location_raw"] = "; ".join(dict.fromkeys(o["location_raw"] for o in cell_outs if o["location_raw"]))
                    r["location_source"] = "dashboard_cell"
                    if r["scope"] == "unspecified":
                        r["scope"] = "multi_region" if len(regs) > 1 else "regional"
                    flags.append("regions_from_dashboard")
            r["time_flags"] = _add_flags(r["time_flags"], flags)
        r["_dash_cells"] = [o["incident_id"] for o in cell_outs]
        rows.append(r)
    for o in dash.to_dict("records"):
        oid = o["incident_id"]
        if oid in out_match:
            continue
        flags = ["dashboard_only"]
        if oid in possible:
            flags.append("possible_match:" + ",".join(possible[oid]))
        o["time_flags"] = _add_flags(o["time_flags"], flags)
        o["_dash_cells"] = [oid]
        rows.append(o)
    df = pd.DataFrame(rows)
    imp = impacts(df, dash_imp, post_imp)
    stats = {
        "posts": len(posts),
        "posts_with_dashboard": sum(1 for v in post_matches.values() if v),
        "posts_with_cells": int((df["source"] != "azure_dashboard").sum() - (df.loc[df["source"] != "azure_dashboard", "_dash_cells"].map(len) == 0).sum()),
        "by_tracking_id": sum(1 for v in post_matches.values() if any(h == "tracking_id" for _, h in v)),
        "by_time": sum(1 for v in post_matches.values() if v and all(h == "time" for _, h in v)),
        "outages_matched": len(out_match),
        "possible_match": len(possible),
    }
    return df, imp, stats


def impacts(df: pd.DataFrame, dash_imp: pd.DataFrame, post_imp: pd.DataFrame) -> pd.DataFrame:
    di = dash_imp.groupby("incident_id")
    pi = post_imp.groupby("incident_id")
    parts = []
    for r in df[["incident_id", "_dash_cells", "source"]].to_dict("records"):
        x = [di.get_group(oid) for oid in r["_dash_cells"] if oid in di.groups]
        if x:
            x = pd.concat(x, ignore_index=True)
            x["incident_id"] = r["incident_id"]
            parts.append(x)
            if r["source"] != "azure_dashboard" and r["incident_id"] in pi.groups:
                # post regions no cell covers: unpaired post evidence (service "")
                pr = pi.get_group(r["incident_id"])
                parts.append(pr[(pr["region"] != "") & ~pr["region"].isin(set(x["region"]))])
        elif r["incident_id"] in pi.groups:
            parts.append(pi.get_group(r["incident_id"]))
    imp = pd.concat(parts, ignore_index=True) if parts else dash_imp.iloc[0:0]
    # one row per (incident, service, region, start): several outages of one post may repeat a cell
    imp = imp.sort_values(["incident_id", "service", "region", "start_time", "end_time", "source_id"])
    return imp.drop_duplicates(["incident_id", "source_id", "service", "region", "start_time"], keep="last")


def run() -> pd.DataFrame:
    hist = _load("azure_status_history")
    pir = _load("azure_pir_history")
    posts = pd.concat([hist, pir], ignore_index=True).drop_duplicates("incident_id", keep="first")
    posts["_tracking_id"] = posts["_tracking_id"].fillna("")
    dash = _load("azure_dashboard")
    for c in ("_banner_tids", "_cand_tids", "_banner_text"):
        dash[c] = dash[c].fillna("")
    for c in ("_review_start", "_review_end"):
        dash[c] = pd.to_datetime(dash[c], utc=True)
    dash_imp = pd.read_parquet(config.OUTPUT / "azure_dashboard_impacts.parquet")
    post_imp = pd.concat([pd.read_parquet(config.OUTPUT / f"{n}_impacts.parquet")
                          for n in ("azure_status_history", "azure_pir_history")]).drop_duplicates(
        ["incident_id", "source_id", "service", "region", "start_time"])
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
    print(pd.DataFrame({"posts": out[out["source"] != "azure_dashboard"].groupby(y).size(),
                        "posts_with_dashboard": out[out["time_flags"].str.contains("dashboard_outage:")].groupby(y).size(),
                        "dashboard_only": out[out["time_flags"].str.contains("dashboard_only")].groupby(y).size(),
                        "possible_match": out[out["time_flags"].str.contains("possible_match:")].groupby(y).size()})
          .fillna(0).astype(int).to_string())
    print("severity:", out["severity"].value_counts().to_dict())
    return out
