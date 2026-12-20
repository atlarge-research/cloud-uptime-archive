"""AWS events: one row per real-world event (phase 3).

Input: output/aws_status_feed(.parquet, _impacts) and output/aws_health_dashboard(.parquet, _impacts).
Output: output/aws_events.parquet (incident schema, one row per event) and
output/aws_events_impacts.parquet (one row per original post x service x region; source_id = post id).

- Health Dashboard events are already one event with their impacted services: kept as they are
  (incident_id = the HD key). Feed posts with the same key as an HD event (the May 2022 -
  Apr 2023 overlap, 1:1) are replaced by the HD event.
- Old-feed posts are grouped into one event (union of pairs) when
  (a) they link the same post-event summary (review_url), or
  (b) they share a region -- or one of them is a service without a region -- AND their impact
      windows overlap AND their starts are at most START_WINDOW apart. A start that is a
      notification fallback (start_precision_min NA) is compared through the first
      notifications instead (both posts' first notifications at most START_WINDOW apart).
- Event row: incident_id aws-event:<earliest post id>; title/description from the primary
  post (the only member with the review link, else the member whose service the others name
  most, else the earliest); start = min, end = max, regions = union, severity = max,
  precision = max over members if the member giving start/end has a stated time, else NA;
  time_flags = flags of the members giving start and end + posts:<n> (+ grouped_by:<rules>).
"""

from __future__ import annotations

import re
from collections import defaultdict

import pandas as pd

from .. import config, schema
from . import aws_common as ac

SOURCE = "aws_events"
START_WINDOW = pd.Timedelta(minutes=30)
USE_NOTIFICATION = True  # also join posts whose first notifications are START_WINDOW apart
SEV_ORDER = {"": 0, "informational": 1, "degraded": 2, "outage": 3}
# Service keys that are ordinary words in the text and so cannot show a reference to that service.
GENERIC_KEYS = {"events", "config", "state", "batch", "connect", "transfer", "backup", "health", "support",
                "supportcenter", "management-console", "multipleservices", "internetconnectivity", "chime"}


# --------------------------------------------------------------------------- grouping


def _regions(r) -> set:
    return {x for x in r.regions.split(";") if x}


def _key_time(r):
    """Time used to compare starts: the stated start, or the first notification if the start is a fallback."""
    return r.start_time if pd.notna(r.start_precision_min) else r.first_notification


def pair_rule(a, b) -> str:
    """'' if the posts are not the same event, else the rule that joins them."""
    if a.review_url and a.review_url == b.review_url:
        return "review_url"
    ra, rb = _regions(a), _regions(b)
    if ra and rb and not (ra & rb):
        return ""
    if not (a.start_time <= b.end_time and b.start_time <= a.end_time):
        return ""
    stated = pd.notna(a.start_precision_min) and pd.notna(b.start_precision_min)
    close = stated and abs(a.start_time - b.start_time) <= START_WINDOW
    if not close and USE_NOTIFICATION:
        close = abs(a.first_notification - b.first_notification) <= START_WINDOW
    if not close:
        return ""
    return "same_region_time" if ra and rb else "global_service_time"


def group_feed(df: pd.DataFrame) -> tuple[list[list[int]], dict]:
    """Union-find over posts; returns groups (lists of positional indices) and the rules used per root."""
    parent = list(range(len(df)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    rules: dict[tuple, str] = {}
    rows = list(df.itertuples(index=False))
    order = sorted(range(len(rows)), key=lambda i: rows[i].start_time)
    for n, i in enumerate(order):
        a = rows[i]
        for j in order[n + 1:]:
            b = rows[j]
            if b.start_time > a.end_time and not a.review_url:
                break  # sorted by start: no later post can overlap a
            rule = pair_rule(a, b)
            if rule:
                rules[(i, j)] = rule
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(rows)):
        groups[find(i)].append(i)
    used: dict[int, set] = defaultdict(set)
    for (i, _), rule in rules.items():
        used[find(i)].add(rule)
    return list(groups.values()), used


# --------------------------------------------------------------------------- event rows


def _mentions(member, others) -> int:
    base = ac.service_base(member.service_id)
    if base in GENERIC_KEYS or len(base) < 2:
        return 0
    rx = re.compile(rf"\b{re.escape(base)}\b", re.I)
    return sum(bool(rx.search(o.description)) for o in others)


def primary_of(members: list) -> object:
    linked = [m for m in members if m.review_url]
    if len({m.review_url for m in linked}) == 1 and len(linked) == 1:
        return linked[0]
    if len(members) > 2:
        counts = [(_mentions(m, [o for o in members if o is not m]), m) for m in members]
        best = max(c for c, _ in counts)
        top = [m for c, m in counts if c == best]
        if best >= (len(members) - 1) / 2 and len(top) == 1:
            return top[0]
    return min(members, key=lambda m: (m.start_time, m.first_notification, m.incident_id))


def event_row(members: list, rules: set) -> dict:
    prim = primary_of(members)
    first = min(members, key=lambda m: (m.start_time, m.first_notification, m.incident_id))
    n = len(members)
    if n == 1:
        row = prim._asdict()
        row["incident_id"] = f"aws-event:{prim.incident_id}" if prim.source == "aws_status_feed" else prim.incident_id
        row["time_flags"] = ";".join(x for x in (prim.time_flags, "posts:1") if x)
        return row
    starter = min(members, key=lambda m: (m.start_time, pd.isna(m.start_precision_min)))
    ender = max(members, key=lambda m: (m.end_time, not pd.isna(m.end_precision_min)))
    precs = [m.start_precision_min for m in members if pd.notna(m.start_precision_min)]
    eprecs = [m.end_precision_min for m in members if pd.notna(m.end_precision_min)]
    regions = sorted(set().union(*(_regions(m) for m in members)))
    scopes = {m.scope for m in members}
    if "global" in scopes:
        scope = "global"
    elif len(regions) > 1 or "multi_region" in scopes:
        scope = "multi_region"
    elif regions:
        scope = "regional"
    else:
        scope = "unspecified"
    locs = [m.location_source for m in members]
    loc = next((x for x in ("service_id", "text", "feed_field") if x in locs), "none")
    sev = max(members, key=lambda m: (SEV_ORDER.get(m.severity, 0), str(m.severity_raw)))
    srcs = {m.time_source for m in members}
    urls = [m.review_url for m in members if m.review_url]
    return {
        **prim._asdict(),
        "incident_id": f"aws-event:{first.incident_id}",
        "service_id": ";".join(dict.fromkeys(m.service_id for m in members)),
        "service_name": ";".join(dict.fromkeys(m.service_name for m in members)),
        "severity": sev.severity, "severity_raw": sev.severity_raw,
        "start_time": starter.start_time, "end_time": ender.end_time,
        "start_precision_min": pd.NA if pd.isna(starter.start_precision_min) else max(precs),
        "end_precision_min": pd.NA if pd.isna(ender.end_precision_min) else max(eprecs),
        "time_source": srcs.pop() if len(srcs) == 1 else "mixed",
        # flags of the members that give the event's start and end (the primary's own time flags
        # would describe a start/end the event does not use)
        "time_flags": ";".join(dict.fromkeys(x for x in ";".join((starter.time_flags, ender.time_flags)).split(";")
                                             + [f"posts:{n}", "grouped_by:" + "+".join(sorted(rules))] if x)),
        "first_notification": min(m.first_notification for m in members),
        "last_notification": max(m.last_notification for m in members),
        "first_seen": min((m.first_seen for m in members if pd.notna(m.first_seen)), default=pd.NaT),
        "last_seen": max((m.last_seen for m in members if pd.notna(m.last_seen)), default=pd.NaT),
        "regions": ";".join(regions), "scope": scope, "location_source": loc,
        "location_raw": ";".join(dict.fromkeys(m.location_raw for m in members if m.location_raw)),
        "review_url": prim.review_url or (urls[0] if urls else ""),
    }


def build(feed: pd.DataFrame, hd: pd.DataFrame, feed_imp: pd.DataFrame, hd_imp: pd.DataFrame):
    feed = feed[~feed["incident_id"].str.replace(r"#p\d+$", "", regex=True).isin(set(hd["incident_id"]))]
    feed = feed.sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    groups, used = group_feed(feed)
    rows, members_of = [], {}
    recs = list(feed.itertuples(index=False))
    for g in groups:
        mem = [recs[i] for i in g]
        row = event_row(mem, used.get(g[0], set()) | set().union(*(used.get(i, set()) for i in g)))
        rows.append(row)
        for m in mem:
            members_of[m.incident_id] = row["incident_id"]
    for m in hd.itertuples(index=False):
        row = event_row([m], set())
        rows.append(row)
        members_of[m.incident_id] = row["incident_id"]
    events = pd.DataFrame(rows).sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    imp_all = pd.concat([feed_imp, hd_imp], ignore_index=True)
    imp_all["event"] = imp_all["incident_id"].map(members_of)
    fill_from_pes_list(events, imp_all.dropna(subset=["event"]))
    imp = pd.concat([feed_imp[feed_imp["incident_id"].isin(feed["incident_id"])], hd_imp], ignore_index=True)
    imp["source_id"] = imp["incident_id"]
    imp["incident_id"] = imp["incident_id"].map(members_of)
    return events, imp


def fill_from_pes_list(events: pd.DataFrame, imp: pd.DataFrame) -> list[str]:
    """Official PES that no event links: give its URL to the one event that matches the list entry
    (start within 1 day of the PES date, the PES region among the event's regions, the PES service
    among the event's services incl. impacted services). Flag review_url_from_pes_list. Returns the
    PES ids filled; ids with 0 or several candidates are left out."""
    linked = ac.check_pes(events["review_url"])["missing"]
    services = imp.groupby("event")["service"].agg(set)
    filled = []
    for pid in linked:
        day = pd.Timestamp(ac.OFFICIAL_PES[pid], tz="UTC")
        region, service = ac.PES_META[pid]
        ok = [(day - pd.Timedelta("1D") <= t < day + pd.Timedelta("2D")) and region in str(r).split(";")
              and (not service or service in services.get(i, set()))
              for i, t, r in zip(events["incident_id"], events["start_time"], events["regions"])]
        cand = events[pd.Series(ok, index=events.index, dtype=bool)]
        print(f"{SOURCE}: PES {pid} not linked; candidates {list(cand['incident_id'])}")
        if len(cand) == 1:
            i = cand.index[0]
            events.at[i, "review_url"] = f"https://aws.amazon.com/message/{pid}/"
            events.at[i, "time_flags"] = ";".join(x for x in (events.at[i, "time_flags"], "review_url_from_pes_list") if x)
            filled.append(pid)
    return filled


# --------------------------------------------------------------------------- evaluation


def pair_scores(groups_pred: dict, groups_true: dict) -> dict:
    """Pairwise precision/recall of predicted grouping (post -> event) against a reference."""
    posts = sorted(set(groups_pred) & set(groups_true))
    tp = fp = fn = 0
    for i, a in enumerate(posts):
        for b in posts[i + 1:]:
            p, t = groups_pred[a] == groups_pred[b], groups_true[a] == groups_true[b]
            tp += p and t
            fp += p and not t
            fn += t and not p
    return {"posts": len(posts), "true_pairs": tp + fn, "predicted_pairs": tp + fp,
            "precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None}


def evaluate(feed: pd.DataFrame, hd: pd.DataFrame, hd_imp: pd.DataFrame) -> dict:
    """Overlap check: feed posts that are HD events (same key) or impacted services of an HD event
    (same service key within the event's window) -> reference event = the HD event."""
    lo, hi = hd["first_notification"].min(), feed["last_seen"].max()
    ov = feed[(feed["first_notification"] >= lo - pd.Timedelta("1D")) & (feed["first_notification"] <= hi)]
    ov = ov.sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    groups, _ = group_feed(ov)
    pred = {ov.at[i, "incident_id"]: k for k, g in enumerate(groups) for i in g}
    true = {}
    hd_keys = set(hd["incident_id"])
    imp_by_event = hd_imp.groupby("incident_id")
    for r in ov.itertuples(index=False):
        key = re.sub(r"#p\d+$", "", r.incident_id)
        if key in hd_keys:
            true[r.incident_id] = key
            continue
        for ev in hd.itertuples(index=False):
            if ev.start_time <= r.end_time and r.start_time <= ev.end_time and ev.incident_id in imp_by_event.groups:
                svc = imp_by_event.get_group(ev.incident_id)
                if ((svc["service"] == ac.service_base(r.service_id)) &
                        (svc["region"] == ac.service_region(r.service_id))).any():
                    true[r.incident_id] = ev.incident_id
                    break
    return pair_scores(pred, true)


def run() -> pd.DataFrame:
    out = config.OUTPUT
    feed = pd.read_parquet(out / "aws_status_feed.parquet")
    hd = pd.read_parquet(out / "aws_health_dashboard.parquet")
    feed_imp = pd.read_parquet(out / "aws_status_feed_impacts.parquet")
    hd_imp = pd.read_parquet(out / "aws_health_dashboard_impacts.parquet")
    events, imp = build(feed, hd, feed_imp, hd_imp)
    events = schema.conform(events)
    assert schema.validate(events) == [], schema.validate(events)
    imp = schema.conform(imp, schema.IMPACT_COLUMNS)
    problems = schema.validate_impacts(imp, events)
    assert problems == [], problems
    events.to_parquet(out / f"{SOURCE}.parquet", index=False)
    imp.to_parquet(out / f"{SOURCE}_impacts.parquet", index=False)
    posts = events["time_flags"].str.extract(r"posts:(\d+)")[0].astype(int)
    year = events["start_time"].dt.year
    print(pd.DataFrame({"events": year.value_counts(), "posts": posts.groupby(year).sum(),
                        "multi_post_events": (posts > 1).groupby(year).sum(),
                        "with_review_url": (events["review_url"] != "").groupby(year).sum()}).sort_index().to_string())
    print(f"{SOURCE}: {len(events)} events from {posts.sum()} posts; impacts {len(imp)} rows")
    print(f"{SOURCE}: overlap evaluation vs Health Dashboard: {evaluate(feed, hd, hd_imp)}")
    print(f"{SOURCE}: official PES check {ac.check_pes(events['review_url'])}")
    return events
