"""GCP events: posts that GCP itself links into one event (used by the gcp_status_feed stage).

Input: the per-post table (pre-conform, with helper columns), its impacts and the structured
relations from gcp_status_feed.post_relations. Output: one row per event (incident schema) and
the impacts of all member posts (incident_id = event id, source_id = post id).

Posts are joined only on explicit evidence (``EVENT_EDGE_TYPES``):
- merged_into: GCP's merge template (highest priority: the target is the event);
- same_event_link: a same-event phrasing around a status-page link;
- possible_duplicate with identical start and end ('identical_window').
Title-only duplicates and mere mentions are not joined.
"""

from collections import defaultdict

import pandas as pd

from . import gcp_common as gc

# (type, detail) pairs that join posts, with their priority when choosing the primary post.
EVENT_EDGE_TYPES = {("merged_into", ""): 3, ("same_event_link", ""): 2, ("possible_duplicate", "identical_window"): 1}
SEV_ORDER = {"": 0, "informational": 1, "degraded": 2, "outage": 3}
# Gaps between member windows longer than this are flagged.
EVENT_GAP = pd.Timedelta(hours=1)
# Time flags that describe a post's start or end; an event takes them from the member that
# provides its start / end.
START_FLAGS = {"no_start", "text_onset_earlier", "text_onset_later", "start_after_first_notice"}
END_FLAGS = {"no_end", "end_before_start"}
# Flags that only make sense on the post they were set on (relations, review choice).
POST_ONLY_PREFIXES = ("merged_into:", "merged_from:", "linked_to:", "possible_duplicate_of:")
POST_ONLY_FLAGS = {"mini_review", "review_elsewhere", "merged_target_missing"}


def event_edges(rel: pd.DataFrame) -> pd.DataFrame:
    """Relations that join posts into one event, with their priority."""
    pr = [EVENT_EDGE_TYPES.get((t, d)) for t, d in zip(rel["type"], rel["detail"])]
    return rel.assign(priority=pr).dropna(subset=["priority"]).reset_index(drop=True)


def components(ids: list[str], edges: pd.DataFrame) -> list[list[str]]:
    """Connected posts (union-find over the event edges)."""
    parent = {i: i for i in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in zip(edges["source"], edges["target"]):
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    comps = defaultdict(list)
    for i in ids:
        comps[find(i)].append(i)
    return list(comps.values())


def select_primary(members: list[str], edges: pd.DataFrame, start: dict) -> str:
    """The post the others point to: most incoming edges of the highest priority first
    (a merge target beats a link target beats a duplicate); ties: earliest start, then id."""
    inc = edges[edges["target"].isin(members) & edges["source"].isin(members)]
    score = {m: tuple(int(((inc["target"] == m) & (inc["priority"] == p)).sum()) for p in (3, 2, 1)) for m in members}
    return min(members, key=lambda m: (tuple(-x for x in score[m]), start[m], m))


def select_review(g: pd.DataFrame, primary: str) -> tuple[bool, str, list[str]]:
    """(has_review, review_url, flags): a full report from any member (primary first), else a
    mini report (flag mini_review); review_on_member when it is not the primary's."""
    order = [primary] + [m for m in g.index if m != primary]
    cand = [(m, g.at[m, "review_url"], "mini_review" in g.at[m, "time_flags"].split(";"))
            for m in order if g.at[m, "has_review"]]
    if not cand:
        return False, "", []
    best = next((c for c in cand if not c[2]), cand[0])
    flags = (["mini_review"] if best[2] else []) + (["review_on_member"] if best[0] != primary else [])
    return True, best[1], flags


def aggregate_bounds(g: pd.DataFrame) -> tuple[dict, list[str]]:
    """Event times from the members that provide them, plus the matching time flags."""
    out, flags = {}, []
    starts = g["start_time"].dropna()
    s_member = starts.idxmin() if len(starts) else g.index[0]
    out["start_time"] = starts.min() if len(starts) else pd.NaT
    flags += [f for f in g.at[s_member, "time_flags"].split(";") if f in START_FLAGS]
    ends = g["end_time"].dropna()
    if len(ends):
        out["end_time"] = ends.max()
        flags += [f for f in g.at[ends.idxmax(), "time_flags"].split(";") if f in END_FLAGS]
        if len(ends) < len(g):
            flags.append("member_without_end")
    else:
        out["end_time"] = pd.NaT
        flags.append("no_end")
    for c, f in (("first_notification", "min"), ("first_seen", "min"), ("last_notification", "max"), ("last_seen", "max")):
        out[c] = getattr(g[c], f)()
    gap = gc.largest_gap(list(zip(g["start_time"], g["end_time"])))
    if gap > EVENT_GAP:
        flags += ["disjoint_impact_windows", f"event_gap_hours:{gap.total_seconds() / 3600:.0f}"]
    # precision: the coarsest member value; NA if any member's is unknown
    for c in ("start_precision_min", "end_precision_min"):
        vals = g[c].dropna()
        out[c] = vals.max() if len(vals) == len(g) and len(vals) else pd.NA
    if out["end_time"] is pd.NaT or pd.isna(out["end_time"]):
        out["end_precision_min"] = pd.NA
    return out, flags


def aggregate_location(g: pd.DataFrame, primary: str) -> dict:
    regions = sorted({x for r in g["regions"] for x in r.split(";") if x})
    if g.at[primary, "regions"] or not regions:
        source = g.at[primary, "location_source"]
    else:
        source = next(ls for ls, r in zip(g["location_source"], g["regions"]) if r)
    if (g["scope"] == "global").any():
        scope = "global"
    elif len(regions) > 1 or (g["scope"] == "multi_region").any():
        scope = "multi_region"
    elif len(regions) == 1:
        scope = "regional"
    else:
        scope = "unspecified"
    raw = " | ".join(x for x in dict.fromkeys(g["location_raw"]) if x)
    return {"regions": ";".join(regions), "location_source": source, "scope": scope, "location_raw": raw}


def aggregate_event(g: pd.DataFrame, primary: str) -> dict:
    """Event row: identity, title and text from the primary post; times, location, services,
    severity and review over all members."""
    p = g.loc[primary].to_dict()
    base_flags = [f for f in p["time_flags"].split(";")
                  if f and f not in START_FLAGS | END_FLAGS | POST_ONLY_FLAGS and not f.startswith(POST_ONLY_PREFIXES)]
    bounds, bound_flags = aggregate_bounds(g)
    p.update(bounds)
    if len(g) > 1:
        p.update(aggregate_location(g, primary))
        p["service_name"] = "; ".join(dict.fromkeys(x.strip() for n in g["service_name"] for x in n.split(";") if x.strip()))
        p["service_id"] = ";".join(dict.fromkeys(x for x in g["service_id"] if x))
        top = g["severity"].map(SEV_ORDER).idxmax()
        p["severity"], p["severity_raw"] = g.at[top, "severity"], g.at[top, "severity_raw"]
    has, url, review_flags = select_review(g, primary)
    p["has_review"], p["review_url"] = has, url
    p["time_flags"] = ";".join(dict.fromkeys(base_flags + bound_flags + review_flags + [f"posts:{len(g)}"]))
    return p


def build_events(posts: pd.DataFrame, imp: pd.DataFrame, rel: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    edges = event_edges(rel)
    by_id = posts.set_index("incident_id", drop=False)
    start = dict(zip(posts["incident_id"], posts["start_time"]))
    event_of, rows = {}, []
    for comp in components(list(posts["incident_id"]), edges):
        primary = select_primary(comp, edges, start)
        for m in comp:
            event_of[m] = primary
        rows.append(aggregate_event(by_id.loc[sorted(comp, key=lambda m: (str(start[m]), m))], primary))
    print("event edges: " + str(edges.groupby(["type", "detail"]).size().to_dict())
          + f"; posts {len(posts)} -> events {len(rows)}")
    ev = pd.DataFrame(rows)
    ev_imp = imp.copy()
    ev_imp["incident_id"] = ev_imp["source_id"].map(event_of)
    return ev, ev_imp
