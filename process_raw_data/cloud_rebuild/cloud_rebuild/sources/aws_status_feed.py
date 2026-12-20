"""AWS Service Health Dashboard JSON feed (snapshot file json-feed.html), Nov 2017 - Apr 2023.

Each document is {"archive": [...], "current": [...]}. Entries carry service, service_name,
summary, date (UTC epoch, ~ time of the first update), status and an HTML description
with one <div><span class="yellowfg">TIME ZONE</span>text</div> per update.

Rules (see output/aws_status_feed.notes.md):
- Every distinct document version is parsed once; identical entries are parsed once.
- An entry with several <h4> posts is split into one post per heading (incident_id ...#p<k>).
- A post's update times are anchored on `date`: the first update is the occurrence of its
  clock time nearest to `date` (in the stated zone); each next update is on the same local
  day unless the clock goes backwards (then the next day) or a date is written.
- Posts of the same service with the same date, the same first-update time, or the same
  first-update text <= 30 min apart are one incident. Text, status and title come from the
  latest snapshot that contained the incident.
- Pure follow-up posts (only a pointer to a post-event summary) are attached to their incident.
- start/end from the clause roles in the text (aws_common.times_from_updates), otherwise the
  first / last update ("notification"). Location from the posting region plus the final account.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone

import pandas as pd

from .. import config, inventory, schema
from . import aws_common as ac

SOURCE = "aws_status_feed"
FILE = "json-feed.html"

SPAN_RE = re.compile(r'<span class="yellowfg">\s*(.*?)\s*</span>', re.S)
STAMP_RE = re.compile(
    r"^(?:(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2}),\s*)?(?P<h>\d{1,2}):(?P<mi>\d{2})\s*(?P<ap>AM|PM)\s+(?P<zone>[A-Z]{3,4})$"
)


# --------------------------------------------------------------------------- one entry


def split_updates(description: str) -> tuple[str, list[tuple[str, str]]]:
    """Description HTML -> (text before the first update, [(stamp, plain text), ...])."""
    parts = SPAN_RE.split(description)
    pre = ac.strip_html(parts[0])
    ups = [(ac.strip_html(parts[i]), ac.strip_html(parts[i + 1])) for i in range(1, len(parts) - 1, 2)]
    return pre, ups


def anchor_updates(date_utc: datetime, stamps: list[str]) -> tuple[list[tuple[datetime, float] | None], list[str]]:
    """Absolute UTC time (and zone offset) of each update stamp; None where unparseable."""
    out, flags = [], []
    prev = None
    for s in stamps:
        m = STAMP_RE.match(s)
        off = ac.ZONE_OFFSETS.get(m.group("zone")) if m else None
        if m is None or off is None:
            out.append(None)
            flags.append("update_stamp_unparsed")
            continue
        pt = ac.Point(int(m["h"]) % 12 + (12 if m["ap"] == "PM" else 0), int(m["mi"]), m["ap"], off)
        if m["mon"]:
            pt.month, pt.day = ac.MONTHS[m["mon"].lower()], int(m["day"])
        if prev is None:
            t = ac.resolve_nearest(pt, date_utc, off)
        elif pt.has_date:
            t = ac.resolve_nearest(pt, prev, off)
        else:
            local_prev = prev + timedelta(hours=off)
            t = ac._local_dt(local_prev.date(), pt, off)
            if t < prev:
                t += timedelta(days=1)
                if t - prev > timedelta(hours=21):
                    # clock went back by less than 3 h: more likely out of order than a new day
                    flags.append("update_clock_small_backstep")
        if prev is not None and t < prev:
            flags.append("updates_out_of_order")
        if off in (-8, -7) and not ac.pacific_valid(off, t):
            flags.append("stamp_zone_mismatch")  # e.g. "PST" on a summer date; kept as written
        out.append((t, off))
        prev = t
    return out, list(dict.fromkeys(flags))


H4_RE = re.compile(r"<h4[^>]*>(.*?)</h4>", re.S | re.I)
PIR_LINK_RE = re.compile(r"aws\.amazon\.com/message/", re.I)
INFO_RE = ac.INFO_RE


def _post(date_utc: datetime, pre: str, ups: list[tuple[str, str]], raw: str, title: str) -> dict:
    anchored, flags = anchor_updates(date_utc, [st for st, _ in ups])
    updates = [(a[0], a[1], text) for a, (_, text) in zip(anchored, ups) if a is not None]
    times = [u[0] for u in updates]
    lines = ([pre] if pre else []) + [f"{st} {t}".strip() for st, t in ups]
    return {
        "first_update": min(times) if times else None, "last_update": max(times) if times else None,
        "n_updates": len(ups), "updates": updates, "plain": "\n".join(lines), "parse_flags": flags,
        "raw": raw, "post_title": title,
    }


def parse_posts(date: str, description: str) -> list[dict]:
    """Description HTML -> one dict per post. A description normally holds one post; some
    hold several, each under its own <h4> heading with its own updates (WorkDocs 2017-08)."""
    date_utc = datetime.fromtimestamp(int(date), timezone.utc)
    parts = H4_RE.split(description)
    # parts = [before, h4_1, body_1, h4_2, body_2, ...]
    bodies = [(ac.strip_html(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
    bodies = [(t, b) for t, b in bodies if SPAN_RE.search(b)]
    if len(bodies) < 2:
        pre, ups = split_updates(description)
        return [_post(date_utc, pre, ups, description, "")]
    posts = []
    for title, body in bodies:
        pre, ups = split_updates(body)
        posts.append(_post(date_utc, "\n".join(x for x in (title, pre) if x), ups, body, title))
    return posts


def is_follow_up(post: dict) -> bool:
    """A post that only points to a post-event summary ('We'd like to share more information
    about the Kinesis event on Wednesday November 25th. Additional details are available here')."""
    return (post["n_updates"] == 1 and bool(post["updates"]) and bool(INFO_RE.search(post["updates"][0][2]))
            and bool(PIR_LINK_RE.search(post["raw"])))


# --------------------------------------------------------------------------- versions


def _load(sha: str) -> list[dict]:
    d = json.loads(inventory.read_doc("aws", sha, FILE))
    rows = []
    for part in ("archive", "current"):
        for e in d.get(part) or []:
            rows.append({
                "sha1": sha, "part": part,
                "service": str(e.get("service", "")), "service_name": str(e.get("service_name", "")).strip(),
                "summary": str(e.get("summary", "")), "date": str(e.get("date", "")),
                "status": str(e.get("status", "")), "description": str(e.get("description", "")),
            })
    return rows


def load_entries() -> pd.DataFrame:
    """One row per distinct entry content, with the first/last snapshot that showed it."""
    v = inventory.versions("aws", FILE)
    rows = []
    with ProcessPoolExecutor(max_workers=config.WORKERS) as pool:
        for r in pool.map(_load, v["sha1"], chunksize=8):
            rows.extend(r)
    e = pd.DataFrame(rows).merge(v[["sha1", "first_seen", "last_seen"]], on="sha1")
    content = ["service", "service_name", "summary", "date", "status", "description"]
    e = e.groupby(content, sort=False).agg(
        first_seen=("first_seen", "min"), last_seen=("last_seen", "max"),
        part=("part", lambda s: ",".join(sorted(set(s)))),
    ).reset_index()
    print(f"{SOURCE}: {len(v)} versions, {len(e)} distinct entries", flush=True)
    return e


# --------------------------------------------------------------------------- incidents


MERGE_WINDOW = timedelta(minutes=30)
FOLLOW_UP_WINDOW = timedelta(days=14)
# Posts stay in the feed's archive for 370-400 days after their first update (all 316
# incidents that left before the cuts below). On 2022-04-26 the archive was cut (381
# incidents left in the same snapshot) and the feed ends on 2023-04-26.
RETENTION = timedelta(days=365)
ARCHIVE_CUT = pd.Timestamp("2022-04-26", tz="UTC")
REMOVAL_MARGIN = timedelta(days=7)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def expand_posts(entries: pd.DataFrame) -> pd.DataFrame:
    """One row per post: entries with several <h4> posts become several rows (post_no 1, 2, ...;
    post_no 0 = the entry holds a single post)."""
    rows = []
    for r in entries.itertuples(index=False):
        posts = parse_posts(r.date, r.description)
        for k, p in enumerate(posts, 1):
            rows.append({**r._asdict(), "post_no": k if len(posts) > 1 else 0, "parsed": p})
    return pd.DataFrame(rows)


def group_posts(posts: pd.DataFrame) -> list[list[int]]:
    """Posts -> incidents. Two posts of the same service are one incident if they have
    (a) the same `date` and post number, or (b) the same first-update time, or (c) first
    updates at most 30 min apart with the same first-update text (AWS edited first-update
    stamps and sometimes posted an entry twice)."""
    parent = list(range(len(posts)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    parsed = list(posts["parsed"])
    by_key: dict[tuple, int] = {}
    for i, r in enumerate(posts.itertuples()):
        first = parsed[i]["first_update"]
        for key in (("d", r.service, r.date, r.post_no), ("f", r.service, first)):
            if key[-1] is None:
                continue
            if key in by_key:
                union(i, by_key[key])
            else:
                by_key[key] = i
    by_service: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(posts["service"]):
        if parsed[i]["first_update"] is not None:
            by_service[s].append(i)
    for idx in by_service.values():
        idx.sort(key=lambda i: parsed[i]["first_update"])
        for a, b in zip(idx, idx[1:]):
            pa, pb = parsed[a], parsed[b]
            if (pb["first_update"] - pa["first_update"] <= MERGE_WINDOW and pa["updates"] and pb["updates"]
                    and _norm(pa["updates"][0][2]) == _norm(pb["updates"][0][2])):
                union(a, b)
    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(posts)):
        groups[find(i)].append(i)
    return list(groups.values())


def build(entries: pd.DataFrame, stats: dict | None = None) -> pd.DataFrame:
    posts = expand_posts(entries.reset_index(drop=True))
    parsed = list(posts["parsed"])
    rows, follow_ups = [], []
    for idx in group_posts(posts):
        # Final version: the post seen in the latest snapshot; ties -> more updates, longer text, later date.
        fin = max(idx, key=lambda i: (posts.at[i, "last_seen"], parsed[i]["n_updates"],
                                      len(parsed[i]["raw"]), posts.at[i, "date"]))
        p, r = parsed[fin], posts.loc[fin]
        g = posts.loc[idx]
        service = r.service
        flags = list(p["parse_flags"])
        if max(parsed[i]["n_updates"] for i in idx) > p["n_updates"]:
            flags.append("final_version_has_fewer_updates")
        if g["date"].nunique() > 1:
            flags.append("merged_entries_with_different_date")
        if r.post_no:
            flags.append("split_from_multi_post_entry")
        if ac.is_informational(p["post_title"] or ac.strip_html(r.summary), p["updates"]):
            flags.append("informational_post")
        rurl, rflags = ac.review_url(parsed[i]["raw"] for i in idx)
        flags += rflags
        tt = ac.times_from_updates(p["updates"])
        start, end, src, tflags = ac.finish_times(tt, p["first_update"], p["last_update"])
        sprec, eprec = ac.precision(tt, src)
        # Peak level over all versions: `current` entries drop to "0" when resolved, archived
        # entries keep the level of the post.
        levels = [int(x) for x in g["status"] if str(x).isdigit()]
        peak = str(max(levels)) if levels else str(r.status)
        m = re.search(r"\(([^()]*)\)\s*$", r.service_name)
        loc = ac.locate(ac.service_region(service), set(), ac.final_account(p["updates"]),
                        m.group(1) if m else "", earlier=[u[2] for u in p["updates"]])
        row = {
            "provider": "aws", "source": SOURCE,
            "incident_id": f"{service}|{r.date}" + (f"#p{r.post_no}" if r.post_no else ""),
            "service_id": service, "service_name": r.service_name,
            "title": p["post_title"] or ac.strip_html(r.summary), "description": p["plain"],
            "severity_raw": peak, "severity": ac.severity(peak),
            "start_precision_min": sprec, "end_precision_min": eprec,
            "start_time": start, "end_time": end, "time_source": src,
            "time_flags": ";".join(dict.fromkeys(flags + tflags)),
            "first_notification": p["first_update"], "last_notification": p["last_update"],
            "first_seen": g["first_seen"].min(), "last_seen": g["last_seen"].max(),
            "review_url": rurl, "has_review": bool(rurl),
            **loc,
        }
        (follow_ups if is_follow_up(p) else rows).append(row)
    df = pd.DataFrame(rows)
    flag_removed(df, posts["last_seen"].max())
    attached, dropped = attach_follow_ups(df, follow_ups)
    if stats is not None:
        stats.update(follow_ups_attached=attached, follow_ups_dropped=dropped)
    assert df["incident_id"].is_unique
    return df.sort_values(["start_time", "incident_id"]).reset_index(drop=True)


def flag_removed(df: pd.DataFrame, feed_end: pd.Timestamp) -> None:
    """removed_from_feed: the incident left the feed more than 7 days before it would normally
    (first update + 365 days, the 2022-04-26 archive cut, or the end of the snapshots)."""
    expected = (pd.to_datetime(df["first_notification"], utc=True) + RETENTION).clip(upper=feed_end)
    before_cut = pd.to_datetime(df["first_notification"], utc=True) < ARCHIVE_CUT
    expected = expected.where(~before_cut, expected.clip(upper=ARCHIVE_CUT))
    removed = pd.to_datetime(df["last_seen"], utc=True) < expected - REMOVAL_MARGIN
    df.loc[removed, "time_flags"] = [";".join(x for x in (f, "removed_from_feed") if x)
                                     for f in df.loc[removed, "time_flags"]]


def attach_follow_ups(df: pd.DataFrame, follow_ups: list[dict]) -> tuple[list[str], list[str]]:
    """Pure follow-up posts are not incidents. Each is appended to the description of the
    latest incident of the same service that started at most 14 days before it (its times,
    title and status are left alone); follow-ups without such an incident are dropped."""
    attached, dropped = [], []
    for f in follow_ups:
        cand = df[(df["service_id"] == f["service_id"]) & (df["first_notification"] <= f["first_notification"])
                  & (df["first_notification"] >= f["first_notification"] - FOLLOW_UP_WINDOW)]
        if cand.empty:
            dropped.append(f["incident_id"])
            continue
        i = cand["first_notification"].idxmax()
        df.at[i, "description"] = df.at[i, "description"] + f"\n[follow-up post {f['incident_id']}] " + f["description"]
        df.at[i, "time_flags"] = ";".join(x for x in (df.at[i, "time_flags"], "has_follow_up_post") if x)
        if f["review_url"] and not df.at[i, "review_url"]:
            df.at[i, "review_url"] = f["review_url"]  # the follow-up links the post-event summary
            df.at[i, "has_review"] = True
        attached.append(f"{f['incident_id']} -> {df.at[i, 'incident_id']}")
    return attached, dropped


def summary(df: pd.DataFrame) -> None:
    year = df["start_time"].dt.year.astype("Int64")
    print(pd.crosstab(year, df["time_source"], margins=True).to_string())
    print("location_source:", df["location_source"].value_counts().to_dict())
    print("scope:", df["scope"].value_counts().to_dict())
    fl = df["time_flags"].str.split(";").explode()
    print("flags:", fl[fl != ""].value_counts().to_dict())


def build_impacts(df: pd.DataFrame) -> pd.DataFrame:
    imp = schema.conform(ac.impacts(df), schema.IMPACT_COLUMNS)
    problems = schema.validate_impacts(imp, df)
    assert problems == [], problems
    return imp


def run() -> pd.DataFrame:
    stats: dict = {}
    df = schema.conform(build(load_entries(), stats))
    print(f"{SOURCE}: follow-up posts attached: {stats['follow_ups_attached']}; dropped: {stats['follow_ups_dropped']}")
    problems = schema.validate(df)
    assert problems == [], problems
    imp = build_impacts(df)
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    imp.to_parquet(config.OUTPUT / f"{SOURCE}_impacts.parquet", index=False)
    summary(df)
    print(f"{SOURCE}: review_url per year {df[df.review_url != ''].start_time.dt.year.value_counts().sort_index().to_dict()}; "
          f"official PES check {ac.check_pes(df.review_url)}")
    print(f"{SOURCE}_impacts: {len(imp)} rows; evidence {imp['evidence'].value_counts().to_dict()}; "
          f"severity {df['severity'].value_counts().to_dict()}")
    return df
