"""GCP incidents from the snapshot status feed (json-feed.html, Nov 2017 - Apr 2025).

The feed is a rolling ~1-year window of incidents, so every distinct version is parsed
and observations are merged per incident:
- fields (title, times, updates, locations) come from the latest version holding it;
- first_seen / last_seen are the first / last snapshot holding it.

Keys: old-era records are keyed ``<service_key>/<number>`` (as in the old incident URL),
new-era records by ``id``. Records alive at the format switch (20 Apr 2021) are linked
1:1 by (begin, service_name) and keep their old-era key.
See output/gcp_status_feed.notes.md.
"""

import json
from collections import defaultdict
from difflib import SequenceMatcher
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from .. import config, inventory, schema
from . import gcp_common as gc
from . import gcp_events

SOURCE = "gcp_status_feed"
FILE = "json-feed.html"
PULL = "upto_may_2025/gcp_provider.parquet"
# An incident leaving the feed this long before it would age out of the ~1-year window
# is flagged removed_from_feed.
WINDOW_DAYS = 300
# Flag text_window_differs when the window stated in the text is further than this from begin/end.
TEXT_WINDOW_TOLERANCE = pd.Timedelta(minutes=30)
# Flag created_vs_first_update when 'created' and the first update time differ by more than this.
CLOCK_TOLERANCE = pd.Timedelta(hours=1)
# Feed `severity` -> schema severity. Checked: in all 980 new-format records `severity` and
# `status_impact` agree 1:1 (low=SERVICE_INFORMATION, medium=SERVICE_DISRUPTION,
# high=SERVICE_OUTAGE), and the dashboard legend defines these labels (see the notes).
SEVERITY = {"low": "informational", "medium": "degraded", "high": "outage"}
# possible_duplicate_of: same service_name, title similarity, start window, touching gap.
DUP_TITLE_SIMILARITY = 0.9
DUP_START_WINDOW = pd.Timedelta(hours=24)
DUP_TOUCH = pd.Timedelta(hours=1)
# Gaps between impact windows longer than this are flagged (disjoint_impact_windows).
EVENT_GAP = pd.Timedelta(hours=1)


def _scan(sha: str) -> list[tuple]:
    return scan_records(json.loads(inventory.read_doc("gcp", sha, FILE)))


def scan_records(recs: list[dict]) -> list[tuple]:
    """Pass 1: (key, era, begin_utc, service_name, public) per record of one version."""
    return [
        (gc.incident_key(r), "new" if r.get("id") else "old", gc.to_utc(r.get("begin")),
         (r.get("service_name") or "").strip(), r.get("public", True))
        for r in recs
    ]


def _extract(sha: str, keys: frozenset) -> dict:
    recs = json.loads(inventory.read_doc("gcp", sha, FILE))
    return {k: r for r in recs if (k := gc.incident_key(r)) in keys}


def link_eras(scans: list[list[tuple]], vers: pd.DataFrame) -> dict[str, str]:
    """Map new-era id -> old-era key for records present at the format switch.

    Uses the last old-format version and the first new-format version and matches on
    (begin, service_name); requires a 1:1 match.
    """
    eras = [{s[1] for s in sc} for sc in scans]
    olds = [i for i, e in enumerate(eras) if e == {"old"}]
    news = [i for i, e in enumerate(eras) if "new" in e]
    if not olds or not news:
        return {}
    last_old, first_new = max(olds), min(news)
    if first_new != last_old + 1:
        raise ValueError(
            f"format switch not clean: last old-format version #{last_old} (seen {vers.first_seen.iloc[last_old]}"
            f" - {vers.last_seen.iloc[last_old]}), first new-format version #{first_new} (seen "
            f"{vers.first_seen.iloc[first_new]} - {vers.last_seen.iloc[first_new]})")
    old = defaultdict(list)
    for key, _, begin, name, _ in scans[last_old]:
        old[(begin, name)].append(key)
    new = defaultdict(list)
    for key, _, begin, name, _ in scans[first_new]:
        new[(begin, name)].append(key)
    link = {}
    for k, ids in new.items():
        if k in old:
            if len(ids) != 1 or len(old[k]) != 1:
                raise ValueError(f"ambiguous era link {k}: old {old[k]} new {ids} between versions "
                                 f"#{last_old} (last seen {vers.last_seen.iloc[last_old]}) and #{first_new} "
                                 f"(first seen {vers.first_seen.iloc[first_new]})")
            link[ids[0]] = old[k][0]
    print(f"era link: {len(link)} of {len(scans[first_new])} first new-format records matched "
          f"({len(scans[last_old])} in last old-format version)")
    return link


def load_pull_locations() -> dict[str, list[dict]]:
    """Location dicts per incident id from the GCP pull (rows with a real id)."""
    path = config.PULLS / PULL
    if not path.exists():
        print(f"pull not found: {path}")
        return {}
    p = pd.read_parquet(path)
    out: dict[str, list[dict]] = {}
    for r in p[p["id"].ne("dummy")].itertuples():
        locs = gc.feed_locations({
            "currently_affected_locations": r.currently_affected_locations,
            "previously_affected_locations": r.previously_affected_locations,
            "updates": list(r.updates) if r.updates is not None else [],
        })
        if locs:
            out.setdefault(r.id, []).extend(locs)
    return out


def build_row(key: str, rec: dict, obs: dict, pull_locs: dict, alias: str | None, last_snapshot) -> dict:
    flags = []
    start = gc.to_utc(rec.get("begin"))
    end = gc.to_utc(rec.get("end"))
    if pd.isna(start):
        flags.append("no_start")
    if pd.isna(end):
        flags.append("no_end")
    if pd.notna(start) and pd.notna(end) and end < start:
        flags.append("end_before_start")
        end = pd.NaT
    # Notifications: first = earliest of 'created' and the update times, last = latest update
    # time (created/modified when there are no updates), so last >= first. 'modified' is not used
    # when updates exist (it moves on later edits). Clock contradictions are flagged, not fixed.
    ups = gc.updates_of(rec)
    whens = [gc.to_utc(u.get("when") or u.get("created")) for u in ups]
    whens = [w for w in whens if pd.notna(w)]
    created = gc.to_utc(rec.get("created")) if rec.get("created") else pd.NaT
    if whens:
        first_n, last_n = min(whens + ([created] if pd.notna(created) else [])), max(whens)
    else:
        first_n, last_n = created, gc.to_utc(rec.get("modified"))
    if whens and pd.notna(created) and abs(created - min(whens)) > CLOCK_TOLERANCE:
        flags.append("created_vs_first_update")
    if pd.notna(first_n) and pd.notna(last_n) and last_n < first_n:
        flags.append("last_notification_before_first")
    first_notice = min([t for t in (first_n, obs["first_seen"]) if pd.notna(t)])
    if pd.notna(start) and start > first_notice:
        flags.append("start_after_first_notice")
    if not obs["public"]:
        flags.append("not_public")
    if obs["last_seen"] < last_snapshot and pd.notna(start) and (obs["last_seen"] - start).days < WINDOW_DAYS:
        flags.append("removed_from_feed")

    # Impact window stated in the text: kept for the notes only (not in the schema).
    tw = gc.text_window(rec)
    tw_diff = pd.NaT
    if tw and pd.notna(start):
        diffs = [abs(tw[0] - start)] + ([abs(tw[1] - end)] if pd.notna(end) else [])
        tw_diff = max(diffs)
        if tw_diff > TEXT_WINDOW_TOLERANCE:
            flags.append("text_window_differs")

    # Onset stated in the text ('beginning at <date> HH:MM <zone>'): diagnostic only.
    onset = gc.text_onset(rec)
    if onset and pd.notna(start):
        if onset[0] < start - TEXT_WINDOW_TOLERANCE:
            flags.append("text_onset_earlier")
        elif onset[0] > start + TEXT_WINDOW_TOLERANCE:
            flags.append("text_onset_later")

    title = gc.plain_text(rec.get("external_desc") or "")
    desc = gc.description(rec)

    # Locations: feed fields > pull (by id) > text. Global scope is decided separately: a
    # 'Global:' title tag or an explicit global statement makes scope global, regions kept.
    loc = None
    locs = gc.feed_locations(rec)
    if locs:
        loc = gc.classify_locations(locs) | {"location_source": "feed_field"}
    elif locs is None:
        pid = rec.get("id") or alias
        if pid and pull_locs.get(pid):
            loc = gc.classify_locations(pull_locs[pid]) | {"location_source": "feed_field"}
            flags.append("location_from_pull")
    if loc is None or (not loc["regions"] and loc["scope"] == "unspecified"):
        loc = gc.text_location(title, desc)
    glob = gc.global_assertion(title, desc)
    if glob and loc["scope"] != "global":
        loc = loc | {"scope": "global"}
        if loc["location_source"] == "none":
            loc["location_source"] = "text"
        flags.append(f"global_from_{glob}")
        if not loc["location_raw"]:
            loc["location_raw"] = "Global:" if glob == "title" else "globally (text)"

    # Post-incident review: an update with an 'Incident Report' / 'ISSUE SUMMARY' heading
    # (full), or only a 'Mini Incident Report' (flag mini_review).
    # If the report is posted on another incident ('For a full Incident Report, please refer to
    # <url>'), review_url is that incident's URL (flag review_elsewhere).
    review = gc.review_kind(rec)
    review_url = gc.status_url(rec.get("id") or key) if review else ""
    if not review and (rl := gc.review_link(rec)):
        review_url, review = rl
        flags.append("review_elsewhere")
    if review == "mini":
        flags.append("mini_review")

    # Several disjoint impact windows stated in the report (e.g. 'Impact Window #1/#2/#3').
    windows, _ = gc.text_windows(rec)
    if gc.largest_gap([(w[0], w[1]) for w in windows]) > EVENT_GAP:
        flags.append("disjoint_impact_windows")

    service_name = (rec.get("service_name") or "").strip()
    products = [p.get("title", "").strip() for p in rec.get("affected_products") or []]
    if service_name == "Multiple Products" and products:
        service_name = "; ".join(products)

    return {
        "provider": "gcp",
        "source": SOURCE,
        "incident_id": key,
        "service_id": rec.get("service_key") or (rec["affected_products"][0].get("id", "") if len(products) == 1 else ""),
        "service_name": service_name,
        "title": title,
        "description": desc,
        "has_review": bool(review),
        "review_url": review_url,
        "severity_raw": str(rec.get("severity") or ""),
        "severity": SEVERITY.get(str(rec.get("severity") or "").lower(), ""),
        "start_time": start,
        "end_time": end,
        "time_source": "feed",
        "time_flags": ";".join(flags),
        # feed begin/end are ISO timestamps to the second
        "start_precision_min": 1 if pd.notna(start) else pd.NA,
        "end_precision_min": 1 if pd.notna(end) else pd.NA,
        "first_notification": first_n,
        "last_notification": last_n,
        "first_seen": obs["first_seen"],
        "last_seen": obs["last_seen"],
        **loc,
        # dropped by schema.conform; used for the notes statistics
        "_text_start": tw[0] if tw else pd.NaT,
        "_text_end": tw[1] if tw else pd.NaT,
        "_text_form": tw[2] if tw else "",
        "_text_raw": tw[3] if tw else "",
        "_text_diff": tw_diff,
        "_merged_into": gc.merged_into(rec),
        "_onset": onset[0] if onset else pd.NaT,
        "_onset_raw": onset[1] if onset else "",
        "_links": gc.linked_incidents(rec),
        "_redirects": gc.redirect_links(rec),
        "_products": list(dict.fromkeys(p for p in products if p)) or ([service_name] if service_name else [""]),
    }


def build(vers: pd.DataFrame, scans: list[list[tuple]], records: dict, link: dict, pull_locs: dict):
    """Merge per-version observations; ``records[key]`` is the record from its latest version.

    Returns (posts, relations): one row per post (pre-conform, with helper columns) and the
    structured relations between posts (see post_relations)."""
    obs: dict[str, dict] = {}
    for i, sc in enumerate(scans):
        v = vers.iloc[i]
        for key, _, _, _, public in sc:
            key = link.get(key, key)
            o = obs.setdefault(key, {"first_seen": v.first_seen, "last_seen": v.last_seen, "public": public})
            o["first_seen"] = min(o["first_seen"], v.first_seen)
            if v.last_seen >= o["last_seen"]:
                o["last_seen"] = v.last_seen
                o["public"] = public
    alias = {old: new for new, old in link.items()}
    last_snapshot = vers["last_seen"].max()
    rows = [build_row(k, records[k], obs[k], pull_locs, alias.get(k), last_snapshot) for k in obs]
    df = pd.DataFrame(rows)
    rel = post_relations(df, link)
    return apply_relation_flags(df, rel), rel


def latest_versions(vers: pd.DataFrame, scans, link) -> dict[int, set]:
    """Version index -> keys (as stored in that version) for which it is the latest version."""
    best: dict[str, tuple] = {}
    for i, sc in enumerate(scans):
        ls = vers.iloc[i].last_seen
        for key, *_ in sc:
            canon = link.get(key, key)
            if canon not in best or ls >= best[canon][0]:
                best[canon] = (ls, i, key)
    need: dict[int, set] = defaultdict(set)
    for canon, (_, i, key) in best.items():
        need[i].add(key)
    return need


def build_from_docs(docs: list[tuple], pull_locs: dict | None = None, impacts: bool = False):
    """In-memory variant of run() for tests: docs = [(first_seen, last_seen, records), ...]."""
    docs = sorted(docs, key=lambda d: pd.Timestamp(d[0]))
    vers = pd.DataFrame({"first_seen": [pd.Timestamp(d[0]) for d in docs],
                         "last_seen": [pd.Timestamp(d[1]) for d in docs]})
    scans = [scan_records(d[2]) for d in docs]
    link = link_eras(scans, vers)
    records = {}
    for i, keys in latest_versions(vers, scans, link).items():
        for r in docs[i][2]:
            if (k := gc.incident_key(r)) in keys:
                records[link.get(k, k)] = r
    df, rel = build(vers, scans, records, link, pull_locs or {})
    inc = schema.conform(df).sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    if impacts == "events":
        ev, ev_imp = gcp_events.build_events(df, build_impacts(df), rel)
        return (schema.conform(ev).sort_values(["start_time", "incident_id"]).reset_index(drop=True),
                schema.conform(ev_imp, schema.IMPACT_COLUMNS))
    return (inc, build_impacts(df)) if impacts else inc


def build_impacts(df: pd.DataFrame) -> pd.DataFrame:
    """One row per incident x region (or one row with region '' when there is none).

    The feed lists products (`affected_products`) and locations separately and never says
    which product failed where, so products are not crossed with regions: `service` is the
    incident's products, sorted and ';'-joined (old format: the one service_name). evidence =
    feed_unpaired when the regions come from feed location fields (and for rows without a
    region), text when they come from the incident text. Times, precision and severity are
    the incident's.
    """
    rows = []
    for r, products in zip(df.drop(columns=["_products"]).itertuples(), df["_products"]):
        regions = [x for x in r.regions.split(";") if x] or [""]
        evidence = "text" if r.location_source == "text" and regions != [""] else "feed_unpaired"
        service = ";".join(sorted({p for p in products if p}))
        for reg in regions:
            rows.append({"provider": "gcp", "incident_id": r.incident_id, "source_id": r.incident_id,
                         "service": service, "region": reg,
                         "start_time": r.start_time, "end_time": r.end_time,
                         "start_precision_min": r.start_precision_min, "end_precision_min": r.end_precision_min,
                         "severity": r.severity, "severity_raw": r.severity_raw, "evidence": evidence})
    imp = schema.conform(pd.DataFrame(rows), schema.IMPACT_COLUMNS)
    return imp.drop_duplicates(["incident_id", "source_id", "service", "region", "start_time"]).reset_index(drop=True)


RELATION_COLUMNS = ["source", "target", "type", "detail"]


def post_relations(df: pd.DataFrame, link: dict) -> pd.DataFrame:
    """Structured relations between posts (source -> target), one row per pair and type:

    - merged_into: GCP's template 'This incident is being merged with an existing/another
      incident ... <url>' (detail 'target_missing' if the target is not in the output).
    - same_event_link: the source names the target in a same-event phrasing
      (gc.redirect_links, e.g. 'linked to a single Google incident ... please visit <url>').
    - mention: any status-page link to another post of the output (gc.linked_incidents).
    - possible_duplicate: the later of two posts that share a product, have title similarity
      > DUP_TITLE_SIMILARITY, start within DUP_START_WINDOW and overlap or touch (gap <=
      DUP_TOUCH; a missing end counts as the start). detail = 'identical_window' when start and
      end are identical, else 'title_only'.
    Targets are mapped through the era link (old key <-> new id).
    """
    ids = set(df["incident_id"])
    rows = []
    for key, merged, reds, links in zip(df["incident_id"], df["_merged_into"], df["_redirects"], df["_links"]):
        if isinstance(merged, str):
            t = link.get(merged, merged)
            if t != key:
                rows.append((key, t, "merged_into", "" if t in ids else "target_missing"))
        for kind, targets in (("same_event_link", reds), ("mention", links)):
            for t in targets or []:
                t = link.get(t, t)
                if t in ids and t != key:
                    rows.append((key, t, kind, ""))
    d = df[df["start_time"].notna()].assign(
        tnorm=df["title"].str.lower().str.strip(),
        endx=pd.to_datetime(df["end_time"], utc=True).fillna(pd.to_datetime(df["start_time"], utc=True)),
        prods=df["service_name"].map(lambda n: frozenset(p.strip() for p in n.split(";") if p.strip())),
    ).sort_values(["start_time", "incident_id"])
    recs = list(d.itertuples())
    for a_i, a in enumerate(recs):
        for b in recs[a_i + 1:]:
            if b.start_time - a.start_time > DUP_START_WINDOW:
                break
            if not (a.prods & b.prods) or b.start_time - a.endx > DUP_TOUCH:
                continue
            if SequenceMatcher(None, a.tnorm, b.tnorm).ratio() > DUP_TITLE_SIMILARITY:
                same = a.start_time == b.start_time and (
                    a.end_time == b.end_time or (pd.isna(a.end_time) and pd.isna(b.end_time)))
                rows.append((b.incident_id, a.incident_id, "possible_duplicate",
                             "identical_window" if same else "title_only"))
    rel = pd.DataFrame(rows, columns=RELATION_COLUMNS).drop_duplicates().reset_index(drop=True)
    print("relations: " + str(rel.groupby(["type", "detail"]).size().to_dict()))
    return rel


def apply_relation_flags(df: pd.DataFrame, rel: pd.DataFrame) -> pd.DataFrame:
    """Human-facing flags derived from the relations (all posts are kept):
    merged_into:<t> / merged_from:<c> / merged_target_missing, linked_to:<t> (any mention),
    possible_duplicate_of:<t>."""
    extra = defaultdict(list)
    for r in rel.itertuples():
        if r.type == "merged_into":
            extra[r.source].append("merged_target_missing" if r.detail == "target_missing" else f"merged_into:{r.target}")
            if r.detail != "target_missing":
                extra[r.target].append(f"merged_from:{r.source}")
        elif r.type == "mention":
            extra[r.source].append(f"linked_to:{r.target}")
        elif r.type == "possible_duplicate":
            extra[r.source].append(f"possible_duplicate_of:{r.target}")
    df = df.copy()
    df["time_flags"] = [";".join(dict.fromkeys([f for f in fl.split(";") if f] + extra.get(k, [])))
                        for k, fl in zip(df["incident_id"], df["time_flags"])]
    return df


def text_window_stats(df: pd.DataFrame) -> None:
    """Print how often the impact window stated in the text differs from the feed begin/end."""
    y = df["start_time"].dt.year
    has = df["_text_start"].notna()
    differs = df["time_flags"].str.contains("text_window_differs")
    t = pd.DataFrame({"rows": y.value_counts(), "text_window": has.groupby(y).sum(),
                      "differs_>30min": differs.groupby(y).sum()}).fillna(0).astype(int).sort_index()
    print("text window per year:\n" + t.to_string())
    print("text window form: " + str(df.loc[has, "_text_form"].value_counts().to_dict()))
    on = df["_onset"].notna()
    early = df["time_flags"].str.contains("text_onset_earlier")
    late = df["time_flags"].str.contains("text_onset_later")
    d = (df["start_time"] - df["_onset"])
    t2 = pd.DataFrame({"rows": y.value_counts(), "onset_stated": on.groupby(y).sum(),
                       "earlier_>30min": early.groupby(y).sum(), "earlier_>3h": (d > pd.Timedelta(hours=3)).groupby(y).sum(),
                       "earlier_>24h": (d > pd.Timedelta(hours=24)).groupby(y).sum(),
                       "later_>30min": late.groupby(y).sum()}).fillna(0).astype(int).sort_index()
    print("text onset per year:\n" + t2.to_string())
    print("onset - begin, rows with an onset: " + str((-d[on]).describe().to_dict()))
    for _, r in df[early].assign(_d=d).sort_values("_d", ascending=False).head(5).iterrows():
        print(f"  earlier: {r.incident_id} begin {r.start_time:%Y-%m-%d %H:%M} onset {r._onset:%Y-%m-%d %H:%M} | {r._onset_raw[:90]}")
    for _, r in df[late].assign(_d=d).sort_values("_d").head(8).iterrows():
        print(f"  later: {r.incident_id} begin {r.start_time:%Y-%m-%d %H:%M} onset {r._onset:%Y-%m-%d %H:%M} | {r._onset_raw[:90]}")
    top = df[differs].sort_values("_text_diff", ascending=False).head(10)
    print("largest text-window differences:")
    fmt = lambda t: "NaT" if pd.isna(t) else f"{t:%Y-%m-%d %H:%M}"
    for _, r in top.iterrows():
        print(f"  {r.incident_id} | feed {fmt(r.start_time)} - {fmt(r.end_time)} | "
              f"text {fmt(r._text_start)} - {fmt(r._text_end)} | diff {r._text_diff} | {r._text_raw[:110]}")


def summarize(df: pd.DataFrame) -> None:
    y = df["start_time"].dt.year
    print("rows per start year:\n" + y.value_counts().sort_index().to_string())
    print("location_source per year:\n" + pd.crosstab(y, df["location_source"]).to_string())
    print("scope per year:\n" + pd.crosstab(y, df["scope"]).to_string())
    flags = df["time_flags"].str.split(";").explode()
    print("flags:\n" + flags[flags != ""].value_counts().to_string())


def summarize_impacts(df: pd.DataFrame, imp: pd.DataFrame) -> None:
    y = df["start_time"].dt.year
    print("severity per year:\n" + pd.crosstab(y, df["severity"]).to_string())
    print("precision (start, end): " + str(df[["start_precision_min", "end_precision_min"]]
                                           .astype("object").fillna("NA").value_counts().to_dict()))
    iy = imp["start_time"].dt.year
    print(f"impact rows: {len(imp)} for {imp['incident_id'].nunique()} incidents")
    print("impact rows per year x evidence:\n" + pd.crosstab(iy, imp["evidence"]).to_string())
    per = imp.groupby("incident_id").size()
    print("rows per incident: " + str(per.describe().round(1).to_dict()))
    nprod = imp["service"].str.count(";") + 1
    print("rows without region: " + str((imp["region"] == "").sum()) + "; distinct service values: "
          + str(imp["service"].nunique()) + "; rows with several products: " + str((nprod > 1).sum())
          + "; distinct regions: " + str(imp["region"].nunique()))


def summarize_events(df: pd.DataFrame, ev: pd.DataFrame) -> None:
    y, ey = df["start_time"].dt.year, ev["start_time"].dt.year
    rv = ev["has_review"].astype(bool)
    t = pd.DataFrame({"posts": y.value_counts(), "events": ey.value_counts(),
                      "multi_post_events": (ev["time_flags"].str.extract(r"posts:(\d+)")[0].astype(int) > 1).groupby(ey).sum(),
                      "posts_with_review": df["has_review"].astype(bool).groupby(y).sum(),
                      "events_with_review": rv.groupby(ey).sum(),
                      "events_mini_only": (rv & ev["time_flags"].str.contains("mini_review")).groupby(ey).sum()}
                     ).fillna(0).astype(int).sort_index()
    print("posts -> events per year:\n" + t.to_string())
    n = ev["time_flags"].str.extract(r"posts:(\d+)")[0].astype(int)
    print("posts per event: " + str(n.value_counts().sort_index().to_dict()))
    for r in ev[n > 1].assign(n=n[n > 1]).sort_values("n", ascending=False).head(12).itertuples():
        print(f"  {r.incident_id} posts={r.n} {r.start_time:%Y-%m-%d %H:%M} {r.title[:70]}")
    fl = ev["time_flags"].str.split(";").explode()
    print("event flags: " + str(fl[fl.str.match(r"^(member_without_end|disjoint_impact_windows|no_end|"
                                                r"review_on_member|mini_review)$")].value_counts().to_dict()))
    gaps = ev["time_flags"].str.extract(r"event_gap_hours:(\d+)")[0].dropna().astype(int)
    print("event_gap_hours: " + str(gaps.describe().to_dict()))


def run() -> pd.DataFrame:
    vers = inventory.versions("gcp", FILE)
    with ProcessPoolExecutor(max_workers=config.WORKERS) as pool:
        scans = list(pool.map(_scan, vers["sha1"], chunksize=8))
        print(f"pass 1: {len(scans)} versions scanned", flush=True)
        link = link_eras(scans, vers)
        need = latest_versions(vers, scans, link)
        futs = [pool.submit(_extract, vers.sha1[i], frozenset(keys)) for i, keys in sorted(need.items())]
        records = {}
        for f in futs:
            for key, rec in f.result().items():
                records[link.get(key, key)] = rec
    print(f"pass 2: {len(records)} incidents from {len(need)} versions", flush=True)
    df, rel = build(vers, scans, records, link, load_pull_locations())
    text_window_stats(df)
    imp = build_impacts(df)
    pre = df
    df = schema.conform(df).sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    problems = schema.validate(df)
    assert problems == [], problems
    imp = imp.sort_values(["start_time", "incident_id", "service", "region"]).reset_index(drop=True)
    problems = schema.validate_impacts(imp, df)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    imp.to_parquet(config.OUTPUT / f"{SOURCE}_impacts.parquet", index=False)
    summarize(df)
    summarize_impacts(df, imp)
    ev, ev_imp = gcp_events.build_events(pre, imp, rel)
    ev = schema.conform(ev).sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    assert (p := schema.validate(ev)) == [], p
    ev_imp = schema.conform(ev_imp, schema.IMPACT_COLUMNS).sort_values(
        ["start_time", "incident_id", "source_id", "region"]).reset_index(drop=True)
    assert (p := schema.validate_impacts(ev_imp, ev)) == [], p
    ev.to_parquet(config.OUTPUT / "gcp_events.parquet", index=False)
    ev_imp.to_parquet(config.OUTPUT / "gcp_events_impacts.parquet", index=False)
    summarize_events(df, ev)
    return df
