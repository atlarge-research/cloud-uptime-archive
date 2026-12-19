"""AWS Service Health Dashboard JSON feed (snapshot file json-feed.html), Nov 2017 - Apr 2023.

Each document is {"archive": [...], "current": [...]}. Entries carry service, service_name,
summary, date (UTC epoch, ~ time of the first update), status and an HTML description
with one <div><span class="yellowfg">TIME ZONE</span>text</div> per update.

Rules (see output/aws_status_feed.notes.md):
- Every distinct document version is parsed once; identical entries are parsed once.
- An entry's update times are anchored on `date`: the first update is the occurrence of
  its clock time nearest to `date` (in the stated zone); each next update is on the same
  local day unless the clock goes backwards (then the next day) or a date is written.
- Entries of the same service with the same first-update time are one incident (AWS
  re-dated some entries, and current/archive copies can have different `date`s).
  Text, status and title come from the latest snapshot that contained the incident.
- start/end from the resolution text (aws_common.times_from_updates), otherwise the first /
  last update ("notification").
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
        out.append((t, off))
        prev = t
    return out, list(dict.fromkeys(flags))


def parse_entry(service: str, date: str, description: str) -> dict:
    date_utc = datetime.fromtimestamp(int(date), timezone.utc)
    pre, ups = split_updates(description)
    anchored, flags = anchor_updates(date_utc, [s for s, _ in ups])
    updates = [(a[0], a[1], text) for a, (_, text) in zip(anchored, ups) if a is not None]
    times = [u[0] for u in updates]
    first = min(times) if times else None
    last = max(times) if times else None
    lines = ([pre] if pre else []) + [f"{s} {t}".strip() for s, t in ups]
    if description.count("<h4") > 1:
        flags.append("several_posts_in_description")
    return {
        "first_update": first, "last_update": last, "n_updates": len(ups),
        "updates": updates, "plain": "\n".join(lines), "parse_flags": flags,
    }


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


def _location(service: str, service_name: str, text: str) -> dict:
    m = re.search(r"\(([^()]*)\)\s*$", service_name)
    raw = m.group(1) if m else ""
    reg = ac.service_region(service)
    if reg:
        return {"regions": reg, "location_raw": raw, "location_source": "service_id", "scope": "regional"}
    regs = ac.text_regions(text)
    scope = ac.text_scope(text)
    if regs:
        # Several regions listed -> multi_region. A single region named in the text of a
        # global service (e.g. "due to the ACM issue in US-EAST-1") does not say that the
        # impact was limited to it, so the scope stays as the text states it.
        if scope != "global" and len(regs) > 1:
            scope = "multi_region"
        return {"regions": ";".join(regs), "location_raw": ";".join(r.upper() for r in regs),
                "location_source": "text", "scope": scope or "unspecified"}
    return {"regions": "", "location_raw": raw, "location_source": "none", "scope": scope or "unspecified"}


MERGE_WINDOW = timedelta(minutes=30)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def group_entries(entries: pd.DataFrame, parsed: list[dict]) -> list[list[int]]:
    """Entries -> incidents. Two entries of the same service are one incident if they have
    (a) the same `date`, or (b) the same first-update time, or (c) first updates less than
    30 min apart with the same first-update text (AWS edited first-update stamps and
    sometimes posted an entry twice)."""
    parent = list(range(len(entries)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    by_key: dict[tuple, int] = {}
    for i, r in enumerate(entries.itertuples()):
        for key in (("d", r.service, r.date), ("f", r.service, parsed[i]["first_update"])):
            if key[2] is None:
                continue
            if key in by_key:
                union(i, by_key[key])
            else:
                by_key[key] = i
    by_service: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(entries["service"]):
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
    for i in range(len(entries)):
        groups[find(i)].append(i)
    return list(groups.values())


def build(entries: pd.DataFrame) -> pd.DataFrame:
    parsed = [parse_entry(r.service, r.date, r.description) for r in entries.itertuples()]
    entries = entries.reset_index(drop=True)
    entries["first_update"] = [p["first_update"] for p in parsed]

    groups = group_entries(entries, parsed)

    rows = []
    for idx in groups:
        service = entries.at[idx[0], "service"]
        g = entries.loc[idx]
        # Final version: the entry seen in the latest snapshot; ties -> more updates, later date.
        order = sorted(idx, key=lambda i: (entries.at[i, "last_seen"], parsed[i]["n_updates"],
                                           len(entries.at[i, "description"]), entries.at[i, "date"]))
        fin = order[-1]
        p, r = parsed[fin], entries.loc[fin]
        flags = list(p["parse_flags"])
        if max(parsed[i]["n_updates"] for i in idx) > p["n_updates"]:
            flags.append("final_version_has_fewer_updates")
        if g["date"].nunique() > 1:
            flags.append("merged_entries_with_different_date")
        tt = ac.times_from_updates(p["updates"])
        start, end, src, tflags = ac.finish_times(tt, p["first_update"], p["last_update"])
        text_all = p["plain"]
        rows.append({
            "provider": "aws", "source": SOURCE,
            "incident_id": f"{service}|{r.date}",
            "service_id": service, "service_name": r.service_name,
            "title": ac.strip_html(r.summary), "description": text_all, "severity_raw": r.status,
            "start_time": start, "end_time": end, "time_source": src,
            "time_flags": ";".join(dict.fromkeys(flags + tflags)),
            "first_notification": p["first_update"], "last_notification": p["last_update"],
            "first_seen": g["first_seen"].min(), "last_seen": g["last_seen"].max(),
            **_location(service, r.service_name, text_all),
        })
    df = pd.DataFrame(rows)
    # incident_id must be unique: two incidents with the same service and date get a suffix.
    dup = df.groupby("incident_id").cumcount()
    df.loc[dup > 0, "incident_id"] = df.loc[dup > 0, "incident_id"] + "#" + (dup[dup > 0] + 1).astype(str)
    return df.sort_values(["start_time", "incident_id"]).reset_index(drop=True)


def summary(df: pd.DataFrame) -> None:
    year = df["start_time"].dt.year.astype("Int64")
    print(pd.crosstab(year, df["time_source"], margins=True).to_string())
    print("location_source:", df["location_source"].value_counts().to_dict())
    print("scope:", df["scope"].value_counts().to_dict())
    fl = df["time_flags"].str.split(";").explode()
    print("flags:", fl[fl != ""].value_counts().to_dict())


def run() -> pd.DataFrame:
    df = schema.conform(build(load_entries()))
    problems = schema.validate(df)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    summary(df)
    return df
