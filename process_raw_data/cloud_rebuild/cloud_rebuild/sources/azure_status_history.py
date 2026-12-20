"""azure_status_history: incidents posted on the Azure status history page (snapshot history.html).

The page lists recent posts (about the last 90 days on the old site, Nov 2017 - Apr 2020; post-incident
reviews on the new site, Jul 2024 - Apr 2025). A post is edited in place while the incident evolves
("Storage - West US 2 - Mitigated" -> "RCA - Storage - West US 2"), often with a new title, so versions
of a post are linked as follows, walking the valid snapshots in time order:

1. same tracking ID;
2. same post date and same normalised title (``azure_common.title_key``: RCA/PIR prefix and status
   suffix dropped), unless both carry different tracking IDs;
3. in-place edit: a post that disappeared since the previous valid snapshot and a post that appeared,
   on the same post date, are the same incident only with evidence beyond date/order: compatible
   impact windows (both parsed, overlapping within 2 h), or (no window on one side) shared title
   words / title regions or a similar body; a post whose date changed with the edit only with the same
   normalised title and overlapping windows. Never across different tracking IDs. A replacement
   without evidence is a new incident (a post that was removed and an unrelated one that was added);
4. otherwise a new incident.

Snapshots whose page has no history section (an error or the dashboard page served under
history.html) are unavailable observations: skipped, they neither end nor link posts.

Afterwards, incidents are merged (union over a group, checking the whole group) when their final
texts give the same start time and
- the second replaced the first within 2 days and they were never on the page together (ends may
  differ: the replacement often widens the window), or
- the same end time (or one end missing) and either the second appeared at most 30 days (same end) /
  2 days (one end missing) after the first disappeared, or they have the same normalised title (the
  same post published twice), or
- the same end time and near-verbatim impact paragraphs (similarity >= 0.85; the same RCA posted under
  two titles, e.g. "Metrics Missing - Germany" / "Virtual Machines - Metrics Unavailable", shown together),
and the merged group carries at most one tracking ID (and one end time, except via a quick re-post).

Pointer notices without an impact time ("Communications will be posted in a separate, updated
message") are merged into the post they point to (tracking ID named, else the only same-date post
sharing a title region/word) or flagged ``superseded_notice`` with scope unspecified.

Final title/text = the latest snapshot containing the incident; first_seen/last_seen = first/last
snapshot containing it. Start/end come from the impact section of the final text; if that cannot give
both bounds, a compatible earlier version of the same post that does supplies the missing bound
(flag ``end_from_earlier_version`` / ``times_from_earlier_version``).
"""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from .. import config, inventory, schema
from . import azure_common as ac

SOURCE = "azure_status_history"
FILE = "history.html"
VALID_MARK = b'id="history-results-container"'

_STOP = {"azure", "rca", "pir", "issue", "issues", "and", "the", "in", "of", "for", "with", "to", "a", "on",
         "mitigated", "investigating", "resolved", "multiple", "services", "service", "post", "incident",
         "review", "preliminary", "final", "us", "via", "using", "impacting", "impacted", "customers"}


def _tokens(title: str) -> set[str]:
    return {w for w in ac.title_key(title).split() if w not in _STOP and len(w) > 1}


def item_dict(it: ac.HistoryItem) -> dict:
    tf = ac.time_fields(it.text, it.post_date)
    return {
        "post_date": it.post_date,
        "title": it.title,
        "tid": it.tracking_id,
        "text": it.text,
        "layout": it.layout,
        "date_flags": list(it.date_flags),
        "key": (it.post_date, ac.title_key(it.title)),
        "start": tf["start_time"],
        "end": tf["end_time"],
    }


def parse_raw(raw: bytes) -> tuple[str, list[dict] | None]:
    """(status, items): invalid (no history section) | empty (section without posts) | parsed."""
    if VALID_MARK not in raw:
        return "invalid", None
    items = [item_dict(it) for it in ac.parse_history_html(raw)]
    return ("parsed" if items else "empty"), items


def _parse_version(sha: str) -> tuple[str, str, list[dict] | None]:
    """(sha, status, items): status absent | invalid | empty | parsed."""
    if not inventory.doc_path("azure", sha, FILE).exists():
        return sha, "absent", None
    return (sha, *parse_raw(inventory.read_doc("azure", sha, FILE)))


def parse_versions(shas: list[str]) -> tuple[dict[str, list[dict] | None], dict[str, str]]:
    with ProcessPoolExecutor(max_workers=config.WORKERS) as pool:
        res = list(pool.map(_parse_version, shas, chunksize=16))
    return {s: items for s, _, items in res}, {s: st for s, st, _ in res}


def _similar(a: str, b: str, n: int = 600) -> float:
    return difflib.SequenceMatcher(None, a[:n], b[:n], autojunk=False).ratio()


def continuity(a: dict, b: dict) -> bool:
    """Evidence that post b (new) is an edit of post a (vanished), beyond their date and order."""
    if a["tid"] and b["tid"] and a["tid"] != b["tid"]:
        return False
    if a["start"] is not None and b["start"] is not None:
        tol = pd.Timedelta(hours=2)
        a1 = a["end"] or a["start"]
        b1 = b["end"] or b["start"]
        return a["start"] - tol <= b1 and b["start"] - tol <= a1
    if _tokens(a["title"]) & _tokens(b["title"]):
        return True
    ra = {c for c, _ in ac.find_regions(a["title"])}
    if ra & {c for c, _ in ac.find_regions(b["title"])}:
        return True
    return _similar(ac.impact_summary(a["text"]), ac.impact_summary(b["text"])) >= 0.6


def link_versions(snapshots: list[tuple[pd.Timestamp, str]], parsed: dict[str, list[dict] | None]) -> list[dict]:
    """Walk (snapshot_time, sha1) in time order and return one record per incident:
    {first_seen, last_seen, item (latest), versions (distinct earlier items), tids, titles, n_snapshots}.
    Snapshots whose sha1 maps to None (absent / invalid page) are skipped."""
    incs: list[dict] = []
    by_tid: dict[str, int] = {}
    by_key: dict[tuple, int] = {}
    prev_sha = None
    prev: list[tuple[dict, int]] = []
    for t, sha in snapshots:
        items = parsed.get(sha)
        if items is None:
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
        # 3. in-place edit on the same post date, with evidence
        gone = defaultdict(list)
        for pit, k in prev:
            if k not in used and k not in gone[pit["post_date"]]:
                gone[pit["post_date"]].append(k)
        for i, it in enumerate(items):
            if assign[i] is not None or it["post_date"] is None:
                continue
            cands = [k for k in gone.get(it["post_date"], []) if k not in used and compatible(k, it)
                     and continuity(incs[k]["item"], it)]
            if not cands:
                # the post date changed with the edit: same normalised title and compatible windows
                cands = [k for d, ks in gone.items() for k in ks if k not in used and compatible(k, it)
                         and incs[k]["item"]["key"][1] == it["key"][1] and incs[k]["item"]["start"] is not None
                         and it["start"] is not None and continuity(incs[k]["item"], it)]
            if len(cands) == 1:
                assign[i] = cands[0]
                used.add(cands[0])
        # 4. new incidents
        for i, it in enumerate(items):
            if assign[i] is None:
                incs.append({"first_seen": t, "last_seen": t, "n_snapshots": 0, "tids": set(),
                             "titles": [], "item": None, "versions": []})
                assign[i] = len(incs) - 1
        cur = []
        for i, it in enumerate(items):
            k = assign[i]
            inc = incs[k]
            inc["last_seen"] = t
            inc["n_snapshots"] += 1
            if inc["item"] is not None and inc["item"]["text"] != it["text"]:
                inc["versions"].append(inc["item"])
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
COPY_SIMILARITY = 0.85


def merge_same_window(incs: list[dict]) -> list[dict]:
    """Merge incidents re-posted under a new title/date or copied verbatim (see module docstring)."""
    for inc in incs:
        it = inc["item"]
        inc["_tf"] = ac.time_fields(it["text"], it["post_date"])
        inc["_sum"] = ac.impact_summary(it["text"])
    order = sorted(range(len(incs)), key=lambda k: (incs[k]["first_seen"], incs[k]["item"]["title"]))
    parent = list(range(len(incs)))
    gtids = {k: set(incs[k]["tids"]) for k in range(len(incs))}
    gends = {k: {incs[k]["_tf"]["end_time"]} - {None} for k in range(len(incs))}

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
            together = B["first_seen"] <= A["last_seen"]
            quick = not together and B["first_seen"] <= A["last_seen"] + MERGE_GAP
            if ea is not None and eb is not None and ea != eb:
                # different ends: only a quick re-post (never shown together) with the same start, e.g.
                # "AAD login issues in Europe" (21:33-23:27) replaced by "Networking Infrastructure issue
                # impacting AAD Login and latency for MFA and VSTS" (21:33 - 01:06 next day)
                if not quick:
                    continue
                full, same_end = True, False
            else:
                full = ea is not None and eb is not None
                same_end = True
            same_title = A["item"]["key"][1] == B["item"]["key"][1]
            copy = full and same_end and _similar(A["_sum"], B["_sum"], 2000) >= COPY_SIMILARITY
            reposted = not together and (B["first_seen"] <= A["last_seen"] + (MERGE_GAP_FULL if full else MERGE_GAP))
            if not ((reposted and (same_end or quick)) or (same_title and same_end) or copy):
                continue
            ra, rb = find(a), find(b)
            if ra == rb:
                continue
            # group-level guards: at most one tracking ID; one end time unless joined by a quick re-post
            if len(gtids[ra] | gtids[rb]) > 1 or (not quick and len(gends[ra] | gends[rb]) > 1):
                continue
            parent[rb] = ra
            gtids[ra] |= gtids.pop(rb)
            gends[ra] |= gends.pop(rb)
    groups: dict[int, list[int]] = defaultdict(list)
    for k in order:
        groups[find(k)].append(k)
    out = []
    for members in groups.values():
        ms = [incs[k] for k in members]
        # the final version: last seen; on a tie the original (first seen earlier)
        last = max(ms, key=lambda x: (x["last_seen"], -x["first_seen"].value))
        titles = list(dict.fromkeys(t for m in ms for t in m["titles"]))
        out.append({
            "first_seen": min(m["first_seen"] for m in ms),
            "last_seen": last["last_seen"],
            "n_snapshots": sum(m["n_snapshots"] for m in ms),
            "tids": set().union(*(m["tids"] for m in ms)),
            "titles": titles,
            "item": last["item"],
            "versions": [v for m in ms for v in m["versions"]] + [m["item"] for m in ms if m is not last],
            "merged": len(ms),
            "copies": [m["item"]["title"] for m in ms if m is not last and m["item"]["title"] != last["item"]["title"]],
        })
    return out


def absorb_notices(incs: list[dict]) -> list[dict]:
    """Pointer / superseded notices (no impact time; "Communications will be posted in a separate,
    updated message", "further updates will be provided under tracking ID R6Y4-7WG", "This
    communication has now been closed"): merged into the post they point to when it is identifiable -
    the tracking ID they name, else the only other post of the same post date sharing a title region
    or title word; otherwise kept and flagged ``superseded_notice`` (scope unspecified)."""
    def notice(inc):
        it = inc["item"]
        return ac.is_pointer_notice(it["text"], ac.time_fields(it["text"], it["post_date"])["start_time"] is not None)

    keep, notices = [], []
    for inc in incs:
        (notices if notice(inc) else keep).append(inc)
    by_tid = {t: inc for inc in keep for t in inc["tids"]}
    for n in notices:
        it = n["item"]
        target = None
        m = ac.POINTER_TID_RE.search(it["text"])
        if m and m.group(1).upper() in by_tid:
            target = by_tid[m.group(1).upper()]
        else:
            regs = {c for c, _ in ac.find_regions(it["title"])}
            words = _tokens(it["title"])
            cands = [k for k in keep if k["item"]["post_date"] == it["post_date"] and
                     (regs & {c for c, _ in ac.find_regions(k["item"]["title"])} or words & _tokens(k["item"]["title"]))]
            if len(cands) == 1:
                target = cands[0]
        if target is None:
            n["superseded"] = True
            keep.append(n)
            continue
        target.setdefault("notices", []).append(f"{it['title']}: {it['text']}")
        target["first_seen"] = min(target["first_seen"], n["first_seen"])
        target["n_snapshots"] += n["n_snapshots"]
        target["titles"] = list(dict.fromkeys(target["titles"] + n["titles"]))
    return sorted(keep, key=lambda i: (i["first_seen"], i["item"]["title"]))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80]


def fill_from_earlier(tf: dict, versions: list[dict]) -> tuple[dict, list[str]]:
    """Missing start/end of the final text from the latest compatible earlier version with both."""
    if tf["start_time"] is not None and tf["end_time"] is not None:
        return tf, []
    for v in sorted(versions, key=lambda v: v.get("_order", 0), reverse=True):
        vt = ac.time_fields(v["text"], v["post_date"])
        if vt["start_time"] is None or vt["end_time"] is None:
            continue
        if tf["start_time"] is None:
            return {**tf, "start_time": vt["start_time"], "end_time": vt["end_time"], "time_source": "text"}, \
                ["times_from_earlier_version"]
        if abs(vt["start_time"] - tf["start_time"]) <= pd.Timedelta(hours=1) and vt["end_time"] > tf["start_time"]:
            return {**tf, "end_time": vt["end_time"]}, ["end_from_earlier_version"]
    return tf, []


def build_rows(incs: list[dict], source: str = SOURCE) -> pd.DataFrame:
    rows = []
    for inc in incs:
        it = inc["item"]
        for i, v in enumerate(inc["versions"]):
            v["_order"] = i
        tid = it["tid"] or (sorted(inc["tids"])[-1] if inc["tids"] else "")
        flags_extra = ["several_tracking_ids"] if len(inc["tids"]) > 1 else []
        if inc.get("merged", 1) > 1:
            flags_extra.append("merged_reposts")
        summary = ac.impact_summary(it["text"])
        tf = ac.time_fields(it["text"], it["post_date"])
        tf, fill = fill_from_earlier(tf, inc["versions"])
        others = [t for t in reversed(inc["titles"]) if t != it["title"]]
        lf = ac.location_fields(it["title"], summary, others, it["text"], tf["start_time"] is not None)
        if inc.get("superseded"):
            lf["scope"] = "unspecified"
            flags_extra.append("superseded_notice")
        if inc.get("notices"):
            flags_extra.append("merged_notice")
        flags = ([f for f in tf["time_flags"].split(";") if f] + fill + lf.pop("location_flags")
                 + it.get("date_flags", []) + flags_extra)
        if tf["start_time"] is not None and tf["end_time"] is not None:
            flags = [f for f in flags if f not in ("no_end_in_text", "no_time_in_text")]
        desc = it["text"]
        if inc.get("copies"):
            desc += "\n\nAlso posted as: " + " | ".join(inc["copies"])
        for nt in inc.get("notices", []):
            desc += "\n\nSuperseded notice: " + nt
        base = tid or f"{it['post_date']}:{_slug(ac.title_key(it['title']))}"
        prec = ac.text_precision(tf["start_time"], tf["end_time"])
        has_review, review_url, rflags = ac.review_info(it["title"], it["text"], tid)
        flags += rflags
        rows.append({
            "provider": "azure",
            "source": source,
            "incident_id": f"azure:{base}",
            "title": it["title"],
            "description": desc,
            "has_review": has_review,
            "review_url": review_url,
            "severity": "",  # posts have no level; azure_incidents takes it from a matched dashboard outage
            "start_precision_min": prec[0],
            "end_precision_min": prec[1],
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
    df = df.sort_values(["first_seen", "incident_id"]).reset_index(drop=True)
    dup = df.groupby("incident_id").cumcount()
    df.loc[dup > 0, "incident_id"] = df.loc[dup > 0, "incident_id"] + "#" + (dup[dup > 0] + 1).astype(str)
    return df


def year_summary(df: pd.DataFrame) -> pd.Series:
    t = df["start_time"].fillna(df["first_seen"])
    return df.groupby(t.dt.year).size()


def run() -> pd.DataFrame:
    v = inventory.versions("azure", FILE)
    parsed, status = parse_versions(list(v["sha1"]))
    m = pd.read_parquet(config.MANIFEST, columns=["provider", "file", "sha1", "snapshot_time"],
                        filters=[("provider", "=", "azure"), ("file", "=", FILE)])
    m = m.sort_values(["snapshot_time", "sha1"])
    st = pd.Series(status)
    snap_st = m["sha1"].map(status)
    print(f"{SOURCE}: {len(v)} versions: " + ", ".join(f"{k} {int(n)}" for k, n in st.value_counts().items())
          + f"; snapshots: " + ", ".join(f"{k} {int(n)}" for k, n in snap_st.value_counts().items()))
    incs = absorb_notices(merge_same_window(link_versions(list(zip(m["snapshot_time"], m["sha1"])), parsed)))
    df = build_rows(incs)
    extra = df[[c for c in df.columns if c.startswith("_")]]
    out = schema.conform(df)
    problems = schema.validate(out)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    imp = schema.conform(ac.post_impacts(out), schema.IMPACT_COLUMNS)
    problems = schema.validate_impacts(imp, out)
    assert problems == [], problems
    imp.to_parquet(config.OUTPUT / f"{SOURCE}_impacts.parquet", index=False)
    pd.concat([out[["incident_id"]], extra], axis=1).to_parquet(config.WORK / f"{SOURCE}.extra.parquet", index=False)
    print(f"{SOURCE}: {len(out)} incidents")
    print(year_summary(out).to_string())
    print("time_source:", out["time_source"].value_counts().to_dict())
    print("location_source:", out["location_source"].value_counts().to_dict())
    print("scope:", out["scope"].value_counts().to_dict())
    return out
