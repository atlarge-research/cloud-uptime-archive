"""azure_status_history: incidents posted on the Azure status history page (snapshot history.html).

The page lists recent posts (about the last 90 days on the old site, Nov 2017 - Apr 2020; post-incident
reviews on the new site, Jul 2024 - Apr 2025). A post is edited in place while the incident evolves
("Storage - West US 2 - Mitigated" -> "RCA - Storage - West US 2"), often with a new title, so versions
of a post are linked as follows, walking the snapshots in time order:

1. same tracking ID;
2. same post date and same normalised title (``azure_common.title_key``: RCA/PIR prefix and status
   suffix dropped), unless both carry different tracking IDs;
3. succession: posts that disappeared from the page since the previous snapshot and posts that
   appeared, on the same post date and in equal number, are paired in page order (an in-place
   edit), unless both carry different tracking IDs;
4. otherwise a new incident.

Afterwards, two incidents are merged when their final texts give the same start time (and the same
end time, or one has none), the second appeared at most 30 days (same start and end) or 2 days
(one end missing) after the first disappeared, and
either they were never on the page at the same time (a post re-created with a new title or post
date) or they have the same normalised title (the same post published twice under two dates).

Final title/text = the latest snapshot containing the incident; first_seen/last_seen = first/last
snapshot containing it. Start/end come from the impact sentence of the final text.
"""

from __future__ import annotations

import re
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from .. import config, inventory, schema
from . import azure_common as ac

SOURCE = "azure_status_history"
FILE = "history.html"


def _parse_version(sha: str) -> tuple[str, list[dict]]:
    if not inventory.doc_path("azure", sha, FILE).exists():
        return sha, None
    items = ac.parse_history_html(inventory.read_doc("azure", sha, FILE))
    return sha, [
        {
            "post_date": it.post_date,
            "title": it.title,
            "tid": it.tracking_id,
            "text": it.text,
            "layout": it.layout,
            "key": (it.post_date, ac.title_key(it.title)),
        }
        for it in items
    ]


def parse_versions(shas: list[str]) -> dict[str, list[dict] | None]:
    with ProcessPoolExecutor(max_workers=config.WORKERS) as pool:
        return dict(pool.map(_parse_version, shas, chunksize=16))


def link_versions(snapshots: list[tuple[pd.Timestamp, str]], parsed: dict[str, list[dict] | None]) -> list[dict]:
    """Walk (snapshot_time, sha1) in time order and return one record per incident:
    {first_seen, last_seen, item (latest), tids, titles, n_snapshots}."""
    incs: list[dict] = []
    by_tid: dict[str, int] = {}
    by_key: dict[tuple, int] = {}
    prev_sha = None
    prev: list[tuple[dict, int]] = []
    for t, sha in snapshots:
        items = parsed.get(sha)
        if items is None:  # missing document: treat as a missing snapshot
            continue
        if sha == prev_sha:
            for _, k in prev:
                incs[k]["last_seen"] = t
                incs[k]["n_snapshots"] += 1
            continue
        assign: list[int | None] = [None] * len(items)
        used: set[int] = set()

        def compatible(k: int, it: dict) -> bool:
            return not (it["tid"] and incs[k]["tids"] and it["tid"] not in incs[k]["tids"])

        for i, it in enumerate(items):  # 1. tracking ID
            k = by_tid.get(it["tid"]) if it["tid"] else None
            if k is not None and k not in used:
                assign[i] = k
                used.add(k)
        for i, it in enumerate(items):  # 2. date + normalised title
            if assign[i] is None:
                k = by_key.get(it["key"])
                if k is not None and k not in used and compatible(k, it):
                    assign[i] = k
                    used.add(k)
        # 3. succession on the same post date
        gone = defaultdict(list)
        for pit, k in prev:
            if k not in used:
                gone[pit["post_date"]].append(k)
        new = defaultdict(list)
        for i, it in enumerate(items):
            if assign[i] is None:
                new[it["post_date"]].append(i)
        for d, idx in new.items():
            g = list(dict.fromkeys(gone.get(d, [])))
            if d is not None and len(g) == len(idx):
                for i, k in zip(idx, g):
                    if compatible(k, items[i]) and k not in used:
                        assign[i] = k
                        used.add(k)
        # 4. new incidents
        for i, it in enumerate(items):
            if assign[i] is None:
                incs.append({"first_seen": t, "last_seen": t, "n_snapshots": 0, "tids": set(),
                             "titles": [], "item": None})
                assign[i] = len(incs) - 1
        cur = []
        for i, it in enumerate(items):
            k = assign[i]
            inc = incs[k]
            inc["last_seen"] = t
            inc["n_snapshots"] += 1
            inc["item"] = it
            if it["tid"]:
                inc["tids"].add(it["tid"])
                by_tid[it["tid"]] = k
            if it["title"] not in inc["titles"]:
                inc["titles"].append(it["title"])
            by_key[it["key"]] = k
            cur.append((it, k))
        prev, prev_sha = cur, sha
    return incs


MERGE_GAP = pd.Timedelta(days=2)        # same start, one end missing
MERGE_GAP_FULL = pd.Timedelta(days=30)  # same start and same end (an RCA posted later as a new post)


def merge_same_window(incs: list[dict]) -> list[dict]:
    """Merge incidents re-posted under a new title/date (see module docstring)."""
    for inc in incs:
        inc["_tf"] = ac.time_fields(inc["item"]["text"], inc["item"]["post_date"])
    order = sorted(range(len(incs)), key=lambda k: incs[k]["first_seen"])
    parent = list(range(len(incs)))

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for a_i, a in enumerate(order):
        A = incs[a]
        if A["_tf"]["start_time"] is None:
            continue
        for b in order[a_i + 1:]:
            B = incs[b]
            if B["first_seen"] > A["last_seen"] + MERGE_GAP_FULL:
                break  # (order is by first_seen, so no later B can qualify)
            if B["_tf"]["start_time"] != A["_tf"]["start_time"]:
                continue
            ea, eb = A["_tf"]["end_time"], B["_tf"]["end_time"]
            if ea is not None and eb is not None and ea != eb:
                continue
            full = ea is not None and eb is not None
            if not full and B["first_seen"] > A["last_seen"] + MERGE_GAP:
                continue
            same_title = A["item"]["key"][1] == B["item"]["key"][1]
            if B["first_seen"] <= A["last_seen"] and not same_title:  # on the page together: separate posts
                continue
            if A["tids"] and B["tids"] and not (A["tids"] & B["tids"]):
                continue
            parent[find(b)] = find(a)
    groups: dict[int, list[int]] = defaultdict(list)
    for k in order:
        groups[find(k)].append(k)
    out = []
    for members in groups.values():
        ms = [incs[k] for k in members]
        last = max(ms, key=lambda x: x["last_seen"])
        titles = list(dict.fromkeys(t for m in ms for t in m["titles"]))
        out.append({
            "first_seen": min(m["first_seen"] for m in ms),
            "last_seen": last["last_seen"],
            "n_snapshots": sum(m["n_snapshots"] for m in ms),
            "tids": set().union(*(m["tids"] for m in ms)),
            "titles": titles,
            "item": last["item"],
            "merged": len(ms),
        })
    return out


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80]


def build_rows(incs: list[dict], source: str = SOURCE) -> pd.DataFrame:
    rows = []
    for inc in incs:
        it = inc["item"]
        tid = it["tid"] or (sorted(inc["tids"])[-1] if inc["tids"] else "")
        if len(inc["tids"]) > 1:
            flags_extra = ["several_tracking_ids"]
        else:
            flags_extra = []
        if inc.get("merged", 1) > 1:
            flags_extra.append("merged_reposts")
        summary = ac.impact_summary(it["text"])
        tf = ac.time_fields(it["text"], it["post_date"])
        others = [t for t in reversed(inc["titles"]) if t != it["title"]]
        lf = ac.location_fields(it["title"], summary, others)
        flags = [f for f in tf["time_flags"].split(";") if f] + flags_extra
        base = tid or f"{it['post_date']}:{_slug(ac.title_key(it['title']))}"
        rows.append({
            "provider": "azure",
            "source": source,
            "incident_id": f"azure:{base}",
            "title": it["title"],
            "description": it["text"],
            "start_time": tf["start_time"],
            "end_time": tf["end_time"],
            "time_source": tf["time_source"],
            "time_flags": ";".join(dict.fromkeys(flags)),
            "first_seen": inc["first_seen"],
            "last_seen": inc["last_seen"],
            **lf,
            # helpers for checks (dropped by schema.conform)
            "_post_date": it["post_date"],
            "_tracking_id": tid,
            "_titles": " || ".join(inc["titles"]),
            "_n_snapshots": inc["n_snapshots"],
        })
    df = pd.DataFrame(rows)
    # make ids unique (same tracking id / title on one date twice)
    dup = df.groupby("incident_id").cumcount()
    df.loc[dup > 0, "incident_id"] = df.loc[dup > 0, "incident_id"] + "#" + (dup[dup > 0] + 1).astype(str)
    return df


def year_summary(df: pd.DataFrame) -> pd.Series:
    t = df["start_time"].fillna(df["first_seen"])
    return df.groupby(t.dt.year).size()


def run() -> pd.DataFrame:
    v = inventory.versions("azure", FILE)
    parsed = parse_versions(list(v["sha1"]))
    missing = sum(1 for x in parsed.values() if x is None)
    m = pd.read_parquet(config.MANIFEST, columns=["provider", "file", "sha1", "snapshot_time"],
                        filters=[("provider", "=", "azure"), ("file", "=", FILE)])
    m = m.sort_values("snapshot_time")
    incs = merge_same_window(link_versions(list(zip(m["snapshot_time"], m["sha1"])), parsed))
    df = build_rows(incs)
    extra = df[[c for c in df.columns if c.startswith("_")]]
    out = schema.conform(df)
    problems = schema.validate(out)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    # keep the helper columns for the notes / cross-source checks
    pd.concat([out[["incident_id"]], extra], axis=1).to_parquet(config.WORK / f"{SOURCE}.extra.parquet", index=False)
    print(f"{SOURCE}: {len(v)} versions ({missing} missing docs), {len(out)} incidents")
    print(year_summary(out).to_string())
    print("time_source:", out["time_source"].value_counts().to_dict())
    print("location_source:", out["location_source"].value_counts().to_dict())
    print("scope:", out["scope"].value_counts().to_dict())
    return out
