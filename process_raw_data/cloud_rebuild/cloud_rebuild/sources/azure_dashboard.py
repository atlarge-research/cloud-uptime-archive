"""azure_dashboard: incidents reconstructed from the status icons of the Azure status dashboard
(snapshot status-dashboard.html, Nov 2017 - Apr 2025).

Each page is a grid per geography tab (``table.region-status-table``, one per ``data-zone-name``):
rows = services, columns = regions (header cells). Each cell is Good / Information / Warning /
Error / Critical / Not available / Blank. The "*Non-Regional" column is repeated in every geography
table; cells are keyed by (service, cleaned header text) so it is counted once. The
``current-impact`` table (2023+) repeats the impacted rows and is skipped.

Steps
1. Parse each distinct version once (lxml, process pool) into its set of non-Good cells
   (service, column, level) plus the banner messages on top of the page; cached under config.WORK.
   Versions without any status table (error pages) are treated as missing snapshots.
2. Walk all snapshots in time order (manifest) and build intervals per (service, column, level):
   start = first snapshot showing it, end = first later snapshot not showing it. If that next
   snapshot is more than GAP (3.5 h, above the regular 1 h / 3 h cadence) after the last snapshot
   showing it, end = last snapshot showing it + flag ``snapshot_gap``.
3. Group per service: overlapping or adjacent intervals (any column, any level) form one
   per-service incident; regions = all mapped columns, severity_raw = highest level, scope =
   multi_region if > 1 region. -> output/azure_dashboard_cells.parquet (source azure_dashboard_cells).
4. Group per-service incidents into outages via the banners on top of the page. Banner versions are
   linked into threads over every valid snapshot (also those without banners): same tracking ID; same
   normalised title within 6 h; or, for a banner that replaced one gone since the previous valid
   snapshot, shared content (same written impact start or similar text; never page order or poll
   timing). A tracking-ID change is accepted only with the same title or start and continuing cells
   (the old ID is kept as an alias). Banners that explicitly refer to the banner above ("Please review
   the message above which is also impacting resources in Azure China regions") join its group, and
   banners that state the same impact start ("Starting at 15:57 UTC on 13 Jun 2018"), shown together
   or within 6 h, are one group (never across different tracking IDs).
   Each per-service incident gets the banner group shown while it was on the dashboard: the only one;
   or the only one naming the service, else its region, else its cloud (China / Government columns);
   or, for one message posted twice, the one shown longest; otherwise none (ambiguous). Rules:
   (1) group with a tracking ID -> one outage; (2) group without one, overlapping/adjacent intervals
   -> one outage; (3) no banner assigned -> the per-service incident alone.
   -> output/azure_dashboard.parquet (one row per outage; services and regions joined, severity max,
   start min, end max; incident_id = latest tracking ID or first service + start).

Times are bounds from polling: the true start lies between the previous valid snapshot and first_seen,
the true end between last_seen and end_time. ``time_flags``: poll_<n>h (largest bound, hours),
start_poll_<n>h + end_censored when the end is not bounded, missed_poll when a bound exceeds the
regular cadence (1 h until Nov 2020, 3 h after), noncontiguous when the outage envelope has gaps
between its observed intervals, advisory for Information-only rows.
"""

from __future__ import annotations

import bisect
import json
import re
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import lxml.html
import pandas as pd

from .. import config, inventory, schema
from . import azure_common as ac

SOURCE = "azure_dashboard"
CELLS_SOURCE = "azure_dashboard_cells"
FILE = "status-dashboard.html"
PARSER_VERSION = 3
CACHE = config.WORK / f"azure_dashboard_states_v{PARSER_VERSION}.parquet"

LEVELS = {"Information": 1, "Warning": 2, "Error": 3, "Critical": 3}
GAP = pd.Timedelta(hours=3.5)

_ACTIVE_RE = re.compile(rb'class="status-cell"[^>]*>\s*<span[^>]*data-label="?(?:Information|Warning|Error|Critical)')
_BANNER_RE = re.compile(rb'status-alert|class="row incidents ')


_FOOTNOTE_RE = re.compile(r"[\s\u2020\u2021\u00a7*\u00b9\u00b2\u00b3]+$")


def clean_service(name: str) -> str:
    """Service name without trailing footnote marks ("Azure DevOps \u2020" = "Azure DevOps": the mark
    links to the status by geography, it is not a second service)."""
    return _FOOTNOTE_RE.sub("", name).strip()


def _txt(e) -> str:
    return re.sub(r"\s+", " ", e.text_content()).strip()


def _label(td) -> str:
    for sp in td.iter("span"):
        lab = sp.get("data-label")
        if lab and "status-icon" in (sp.get("class") or ""):
            return lab.strip()
    for sp in td.iter("span"):
        if "hide-text" in (sp.get("class") or ""):
            return _txt(sp)
    return ""


def _banners(root) -> list[dict]:
    out = []
    xp = ('//div[contains(concat(" ", normalize-space(@class), " "), " status-alert ") or '
          'contains(concat(" ", normalize-space(@class), " "), " incidents ")]')
    for div in root.xpath(xp):
        title_el = div.xpath('.//p[contains(@class, "incident-semibold")]') or div.xpath('.//p[contains(@class, "text-semibold")]')
        level = ""
        for sp in div.iter("span"):
            if sp.get("data-label"):
                level = sp.get("data-label").strip()
                break
        title = _txt(title_el[0]) if title_el else ""
        if level and title.startswith(level):
            title = title[len(level):].strip()
        meta = div.xpath('.//meta[@name="Tracking ID"]/@content')
        text = ac.html_to_text(div)
        if level and text.startswith(level):
            text = text[len(level):].strip()
        if title and text.startswith(title):
            text = text[len(title):].strip()
        out.append({"level": level, "title": title, "tracking_id": meta[0].strip() if meta else "", "text": text})
    # the same banner can be nested twice (wrapper + inner)
    seen, uniq = set(), []
    for b in out:
        k = (b["title"], b["tracking_id"])
        if k not in seen:
            seen.add(k)
            uniq.append(b)
    return uniq


def parse_dashboard(html: bytes) -> dict:
    """{'n_tables', 'n_cells', 'cells': [(service, column, level)], 'banners': [...]}"""
    n_cells = html.count(b'class="status-cell"')
    n_tables = html.count(b"region-status-table")
    res = {"n_tables": n_tables, "n_cells": n_cells, "cells": [], "banners": []}
    if not _ACTIVE_RE.search(html) and not _BANNER_RE.search(html):
        return res
    root = lxml.html.fromstring(html)
    cells = set()
    for t in root.xpath('//table[contains(@class, "region-status-table")]'):
        zone = t.get("data-zone-name") or ""
        if zone == "current-impact":
            continue
        head = t.xpath('.//tr[contains(@class, "status-table-head")]')
        if not head:
            continue
        cols = [ac.clean_header(_txt(th)) for th in head[0].xpath("./th")]
        for tr in t.xpath(".//tr"):
            cls = tr.get("class") or ""
            if "status-table-head" in cls or "status-category" in cls or "status-incident" in cls:
                continue
            tds = tr.xpath("./td")
            if len(tds) < 2:
                continue
            service = clean_service(_txt(tds[0]))
            for i, td in enumerate(tds[1:], 1):
                if "status-cell" not in (td.get("class") or ""):
                    continue
                lab = _label(td)
                if lab in LEVELS:
                    col = cols[i] if i < len(cols) else f"col{i}"
                    cells.add((service, col, lab))
    res["cells"] = sorted(cells)
    res["banners"] = _banners(root)
    return res


def _parse_version(sha: str) -> dict:
    if not inventory.doc_path("azure", sha, FILE).exists():
        return {"sha1": sha, "missing": True, "n_tables": 0, "n_cells": 0, "cells": "[]", "banners": "[]"}
    r = parse_dashboard(inventory.read_doc("azure", sha, FILE))
    return {"sha1": sha, "missing": False, "n_tables": r["n_tables"], "n_cells": r["n_cells"],
            "cells": json.dumps(r["cells"]), "banners": json.dumps(r["banners"])}


def parse_all(shas: list[str]) -> pd.DataFrame:
    cached = pd.read_parquet(CACHE) if CACHE.exists() else pd.DataFrame(columns=["sha1"])
    todo = sorted(set(shas) - set(cached["sha1"]))
    if todo:
        rows = []
        with ProcessPoolExecutor(max_workers=config.WORKERS) as pool:
            for i, r in enumerate(pool.map(_parse_version, todo, chunksize=8), 1):
                rows.append(r)
                if i % 2000 == 0:
                    print(f"{SOURCE}: parsed {i}/{len(todo)}", flush=True)
        cached = pd.concat([cached, pd.DataFrame(rows)], ignore_index=True)
        cached = cached[~cached["missing"].astype(bool)] if "missing" in cached else cached
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        cached.to_parquet(CACHE, index=False)
    return cached[cached["sha1"].isin(set(shas))]


# ---------------------------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------------------------

# Regular polling cadence: hourly until mid-Nov 2020, then every 3 h (3 snapshots within 2 min).
CADENCE_SWITCH = pd.Timestamp("2020-11-16 00:00", tz="UTC")


def cadence_hours(t: pd.Timestamp) -> float:
    return 1.0 if t < CADENCE_SWITCH else 3.0


def build_intervals(snaps: list[tuple[pd.Timestamp, str]], states: dict[str, frozenset]) -> list[dict]:
    """Intervals per (service, column, level) from time-ordered (snapshot_time, sha1).

    Snapshots whose sha1 is not in ``states`` (missing / error page) are skipped. Each interval:
    key, first_seen, last_seen, end, prev_snapshot (snapshot before first_seen), flags."""
    snaps = [(t, s) for t, s in snaps if s in states]
    open_: dict[tuple, dict] = {}
    out = []
    prev_t = None
    for t, sha in snaps:
        cur = states[sha]
        for k in sorted(open_):
            iv = open_[k]
            if k not in cur:
                if t - iv["last_seen"] > GAP:
                    iv["end"] = iv["last_seen"]
                    iv["flags"].append("snapshot_gap")
                else:
                    iv["end"] = t
                out.append(open_.pop(k))
            elif t - iv["last_seen"] > GAP:
                # still shown, but after a long gap: close and reopen (cannot tell what happened)
                iv["end"] = iv["last_seen"]
                iv["flags"].append("snapshot_gap")
                out.append(open_.pop(k))
        for k in sorted(cur):
            if k in open_:
                open_[k]["last_seen"] = t
            else:
                flags = []
                if prev_t is None:
                    flags.append("open_at_archive_start")
                elif t - prev_t > GAP:
                    flags.append("start_after_gap")
                open_[k] = {"key": k, "first_seen": t, "last_seen": t, "end": None, "prev_snapshot": prev_t,
                            "flags": flags}
        prev_t = t
    for k in sorted(open_):
        iv = open_[k]
        iv["end"] = iv["last_seen"]
        iv["flags"].append("open_at_archive_end")
        out.append(iv)
    return out


def _censored(flags) -> bool:
    return "snapshot_gap" in flags or "open_at_archive_end" in flags


def poll_flags(start: pd.Timestamp, start_bound: float | None, end: pd.Timestamp, end_bound: float | None,
               censored: bool) -> list[str]:
    """Polling precision from the actual spacing: the true start lies within ``start_bound`` hours
    before ``start``, the true end within ``end_bound`` hours before ``end``.
    poll_<n>h = the larger bound rounded to hours; start_poll_<n>h + end_censored when the end is not
    bounded (archive gap / end of archive); missed_poll when a bound exceeds the regular cadence
    (1 h until Nov 2020, 3 h after) by more than 30 min, i.e. polls are missing."""
    flags = []
    start_bound = None if start_bound is None or pd.isna(start_bound) else start_bound
    end_bound = None if end_bound is None or pd.isna(end_bound) else end_bound
    known = [b for b in (start_bound, None if censored else end_bound) if b is not None]
    if known:
        n = max(1, round(max(known)))
        flags.append(f"start_poll_{n}h" if censored else f"poll_{n}h")
    if censored:
        flags.append("end_censored")
    if (start_bound is not None and start_bound > cadence_hours(start) + 0.5) or \
            (not censored and end_bound is not None and end_bound > cadence_hours(end) + 0.5):
        flags.append("missed_poll")
    return flags


def group_incidents(intervals: list[dict]) -> list[dict]:
    """Per service: overlapping/adjacent intervals -> one incident."""
    by_service = defaultdict(list)
    for iv in intervals:
        by_service[iv["key"][0]].append(iv)
    incs = []
    for service in sorted(by_service):
        ivs = sorted(by_service[service], key=lambda x: (x["first_seen"], x["end"], x["key"]))
        cur = None
        for iv in ivs:
            if cur is not None and iv["first_seen"] <= cur["end"]:
                cur["ivs"].append(iv)
                cur["end"] = max(cur["end"], iv["end"])
                cur["last_seen"] = max(cur["last_seen"], iv["last_seen"])
            else:
                cur = {"service": service, "first_seen": iv["first_seen"], "last_seen": iv["last_seen"],
                       "end": iv["end"], "ivs": [iv]}
                incs.append(cur)
    incs.sort(key=lambda i: (i["first_seen"], i["service"]))
    return incs


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _level_key(x: str):
    return (LEVELS[x], x)


def build_rows(incs: list[dict], banner_timeline: list[tuple], raw_headers: dict[str, set] | None = None) -> pd.DataFrame:
    """Per-service rows. ``banner_timeline`` = [(snapshot_time, banners[, state]), ...]."""
    btimes = [b[0] for b in banner_timeline]
    raw_headers = raw_headers or {}

    rows = []
    for inc in incs:
        ivs = sorted(inc["ivs"], key=lambda x: (x["first_seen"], x["end"], x["key"]))
        keys = list(dict.fromkeys(iv["key"][1] for iv in ivs))
        codes = [k for k in keys if k in ac.REGION_NAMES]
        cols = [ac.REGION_NAMES[k] if k in ac.REGION_NAMES and ac.REGION_NAMES[k] in raw_headers.get(k, {ac.REGION_NAMES[k]})
                else sorted(raw_headers.get(k, {k}))[0] for k in keys]
        levels = sorted({iv["key"][2] for iv in ivs}, key=_level_key)
        top = levels[-1]
        other = list(dict.fromkeys(f for iv in ivs for f in iv["flags"]))
        prev = ivs[0]["prev_snapshot"]
        last_iv = max(ivs, key=lambda x: (x["end"], x["key"]))
        censored = _censored(last_iv["flags"])
        start_unc = (inc["first_seen"] - prev).total_seconds() / 3600 if prev is not None else None
        end_unc = None if censored else (inc["end"] - inc["last_seen"]).total_seconds() / 3600
        flags = poll_flags(inc["first_seen"], start_unc, inc["end"], end_unc, censored) + other
        if [k for k in keys if k not in ac.REGION_NAMES] and codes:
            flags.append("some_columns_not_regions")
        if top == "Information":
            flags.append("advisory")
        # banners shown while the incident was on the dashboard
        lo = bisect.bisect_left(btimes, inc["first_seen"])
        hi = bisect.bisect_right(btimes, inc["last_seen"])
        latest_banner: dict[tuple, dict] = {}
        for entry in banner_timeline[lo:hi]:
            for b in entry[1]:
                latest_banner[(b["tracking_id"] or b["title"])] = b
        desc_parts = [f"Dashboard: {inc['service']}: {top} in {', '.join(cols)}"]
        for b in latest_banner.values():
            tid = f" (Tracking ID {b['tracking_id']})" if b["tracking_id"] else ""
            desc_parts.append(f"Banner [{b['level']}] {b['title']}{tid}: {b['text']}")
        rows.append({
            "provider": "azure",
            "source": CELLS_SOURCE,
            "incident_id": f"azure-dashboard-cell:{_slug(inc['service'])}:{inc['first_seen']:%Y%m%dT%H%M%S}",
            "service_id": _slug(inc["service"]),
            "service_name": inc["service"],
            "title": f"{inc['service']} - {top} - {', '.join(cols)}",
            "description": "\n".join(desc_parts),
            "severity_raw": top,
            "start_time": inc["first_seen"],
            "end_time": inc["end"],
            "time_source": "snapshot",
            "time_flags": ";".join(dict.fromkeys(flags)),
            "first_seen": inc["first_seen"],
            "last_seen": inc["last_seen"],
            "regions": ";".join(codes),
            "location_raw": "; ".join(cols),
            "location_source": "dashboard_cell",
            "scope": "multi_region" if len(codes) > 1 else "regional" if len(codes) == 1 else "unspecified",
            "_levels": ";".join(levels),
            "_banner_tids": ";".join(sorted({b["tracking_id"] for b in latest_banner.values()} - {""})),
            "_banner_titles": " || ".join(b["title"] for b in latest_banner.values()),
            "_prev_snapshot": prev,
            "_start_unc": start_unc,
            "_end_unc": end_unc,
            "_censored": censored,
            "_codes": codes,
            "_cols": cols,
            "_cells": [(iv["key"][1], iv["first_seen"], iv["end"]) for iv in ivs],
        })
    df = pd.DataFrame(rows)
    if len(df):
        df = df.sort_values(["start_time", "incident_id"]).reset_index(drop=True)
        dup = df.groupby("incident_id").cumcount()
        df.loc[dup > 0, "incident_id"] = df.loc[dup > 0, "incident_id"] + "#" + (dup[dup > 0] + 1).astype(str)
    return df


# ---------------------------------------------------------------------------------------------
# Outages: per-service incidents grouped by the banner they belong to
# ---------------------------------------------------------------------------------------------

THREAD_GAP = pd.Timedelta(hours=6)
_XREF_RE = re.compile(
    r"\b(?:review|see|refer\s+to)\s+the\s+(?:message|communication|notification|update|post)\s+above\b"
    r"|\b(?:same|related)\s+(?:issue|incident|event)\s+as\s+(?:the\s+)?(?:one\s+)?above\b", re.I)
_CLOUDS = {
    "china": (re.compile(r"\bAzure\s+China\b|\bChina\b", re.I), lambda c: c.startswith("china")),
    "gov": (re.compile(r"\bAzure\s+Gov(?:ernment)?\b|\bUS\s*Gov\b|\bDoD\b", re.I), lambda c: c.startswith(("usgov", "usdod"))),
}


def _banner_key(b: dict) -> str:
    k = ac.title_key(b["title"])
    return k or re.sub(r"[^a-z0-9]+", " ", b["text"].lower()).strip()[:200]


_START_CACHE: dict = {}


def banner_start(b: dict, day) -> object:
    """Impact start written in a banner ("Starting at 12:46 UTC on 26 Apr 2018"), or None."""
    k = (b["text"][:600], day)
    if k not in _START_CACHE:
        _START_CACHE[k] = ac.parse_impact_times(b["text"][:600], day).start
    return _START_CACHE[k]


def _norm_text(b: dict) -> str:
    t = re.sub(r"This message was last updated.*", "", b["text"], flags=re.S)
    return re.sub(r"\s+", " ", t).strip().lower()[:600]


def replacement_evidence(old: dict, new: dict, day, cells_continue: bool) -> bool:
    """Is banner ``new`` (appeared now) a continuation of ``old`` (gone since the previous valid
    snapshot)? Needs shared content, never just position or timing: the same impact start written in
    both, or similar text. A change of tracking ID additionally needs the same title or start and
    cells that continue across the two snapshots."""
    s_old, s_new = banner_start(old, day), banner_start(new, day)
    same_start = s_old is not None and s_old == s_new
    a, b = _norm_text(old), _norm_text(new)
    similar = min(len(a), len(b)) >= 40 and ac_similar(a, b) >= 0.6
    if old["tracking_id"] and new["tracking_id"] and old["tracking_id"] != new["tracking_id"]:
        return cells_continue and (same_start or _banner_key(old) == _banner_key(new)) and (similar or same_start)
    return same_start or similar


def ac_similar(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def banner_threads(timeline: list[tuple]):
    """Link banner versions across the valid snapshots into threads (one thread = one banner message
    as it is updated). ``timeline`` = [(t, banners, cell_state), ...] for every valid snapshot,
    including those without banners. A banner continues a thread if it has the same tracking ID; else
    the same normalised title (title_key) seen within THREAD_GAP; else, if a thread vanished since the
    previous valid snapshot, with replacement evidence (``replacement_evidence``). A tracking-ID change
    keeps the old ID as an alias. Banners that explicitly refer to another ("Please review the message
    above which is also impacting resources in Azure China regions") are joined to the banner above.
    Returns (threads, per_snapshot, find) with per_snapshot[i] = [(thread, banner), ...] and find(k)
    the root thread of k's group."""
    threads: list[dict] = []
    parent: list[int] = []
    by_tid: dict[str, int] = {}
    by_key: dict[str, int] = {}
    per = []
    prev_ids: list[int] = []
    prev_state = frozenset()
    prev_t = None
    by_start: dict = {}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for entry in timeline:
        t, bl = entry[0], entry[1]
        state = entry[2] if len(entry) > 2 else frozenset()
        assign: list[int | None] = [None] * len(bl)
        used: set[int] = set()

        def ok(k, b):
            th = threads[k]
            return not (b["tracking_id"] and th["tid"] and th["tid"] != b["tracking_id"])

        for i, b in enumerate(bl):
            k = by_tid.get(b["tracking_id"]) if b["tracking_id"] else None
            if k is not None and k not in used:
                assign[i] = k
                used.add(k)
        for i, b in enumerate(bl):
            if assign[i] is None:
                k = by_key.get(_banner_key(b))
                if k is not None and k not in used and t - threads[k]["last_seen"] <= THREAD_GAP and ok(k, b):
                    assign[i] = k
                    used.add(k)
        gone = [k for k in prev_ids if k not in used] if prev_t is not None and t - prev_t <= THREAD_GAP else []
        cells_continue = bool(prev_state & state)
        for i, b in enumerate(bl):
            if assign[i] is not None:
                continue
            cands = [k for k in gone if k not in used
                     and replacement_evidence(threads[k]["banner"], b, t.date(), cells_continue)]
            if len(cands) == 1:
                k = cands[0]
                th = threads[k]
                if b["tracking_id"] and th["tid"] and th["tid"] != b["tracking_id"]:
                    th["aliases"].append(th["tid"])
                    th["tid"] = ""  # replaced below
                assign[i] = k
                used.add(k)
        here = []
        for i, b in enumerate(bl):
            k = assign[i]
            if k is None:
                threads.append({"tid": "", "aliases": [], "first_seen": t, "last_seen": t})
                parent.append(len(threads) - 1)
                k = len(threads) - 1
                assign[i] = k
            th = threads[k]
            th["last_seen"] = t
            th["banner"] = b
            if b["tracking_id"]:
                th["tid"] = b["tracking_id"]
                by_tid[b["tracking_id"]] = k
            by_key[_banner_key(b)] = k
            here.append((k, b))
        for i, b in enumerate(bl):  # explicit cross-references to the banner above
            if _XREF_RE.search(b["text"]):
                above = [j for j in range(i) if not _XREF_RE.search(bl[j]["text"])]
                if above:
                    union(assign[i], assign[above[-1]])
        # banners that state the same impact start ("Starting at 15:57 UTC on 13 Jun 2018"), shown
        # together or within THREAD_GAP of each other, describe the same event
        for i, b in enumerate(bl):
            st = banner_start(b, t.date())
            if st is None:
                continue
            k0 = by_start.get(st)
            if k0 is not None and k0 != assign[i] and t - threads[k0]["last_seen"] <= THREAD_GAP \
                    and not (threads[k0]["tid"] and threads[assign[i]]["tid"] and threads[k0]["tid"] != threads[assign[i]]["tid"]):
                union(assign[i], k0)
            by_start[st] = assign[i]
        per.append(here)
        prev_ids = list(dict.fromkeys(assign))
        prev_state = state
        prev_t = t
    return threads, per, find


def assign_banner(row: dict, btimes: list, per: list, gid=lambda k: k) -> tuple[object, str, dict | None]:
    """Banner group of one per-service incident.

    Candidates = banner groups shown while the incident was on the dashboard. One -> it. Several -> the
    only one whose text names the service, else the only one naming one of the incident's regions,
    else the only one naming the incident's cloud (Azure China / Government columns); if several
    name it with the same normalised title (one message posted twice), the one shown in more
    snapshots; otherwise none (ambiguous). ``gid`` maps a thread to its group."""
    lo = bisect.bisect_left(btimes, row["first_seen"])
    hi = bisect.bisect_right(btimes, row["last_seen"])
    latest: dict[object, dict] = {}
    root_seen: set = set()
    shown: dict[object, int] = defaultdict(int)
    for here in per[lo:hi]:
        for g in dict.fromkeys(gid(k) for k, _ in here):
            shown[g] += 1
        for k, b in here:
            g = gid(k)
            # the group's own (root) banner wins over banners joined to it (cross-references)
            if k == g or g not in root_seen:
                latest[g] = b
                if k == g:
                    root_seen.add(g)
    if not latest:
        return None, "no_banner", None
    if len(latest) == 1:
        k, b = next(iter(latest.items()))
        return k, "single_banner", b
    svc = row["service_name"].lower()
    codes = set(row["_codes"])

    def mentions(b):
        text = f"{b['title']} {b['text']}"
        clouds = [name for name, (rx, is_code) in _CLOUDS.items() if codes and all(is_code(c) for c in codes)
                  and rx.search(text)]
        return (svc in text.lower(), bool(codes & {c for c, _ in ac.find_regions(text)}), bool(clouds))

    m = {k: mentions(b) for k, b in sorted(latest.items(), key=lambda kv: str(kv[0]))}
    for idx, how in ((0, "banner_names_service"), (1, "banner_names_region"), (2, "banner_names_cloud")):
        hit = [k for k, v in m.items() if v[idx]]
        if len(hit) == 1:
            return hit[0], how, latest[hit[0]]
        if len(hit) > 1:
            if len({_banner_key(latest[k]) for k in hit}) == 1:
                best = sorted(hit, key=lambda k: (-shown[k], str(k)))
                if shown[best[0]] > shown[best[1]]:
                    return best[0], "banner_shown_longest", latest[best[0]]
            break
    return None, "banner_ambiguous", None


def group_outages(cells: pd.DataFrame, banner_timeline: list[tuple]) -> pd.DataFrame:
    """One row per outage from the per-service rows (see module docstring for the rules)."""
    btimes = [b[0] for b in banner_timeline]
    threads, per, find = banner_threads(banner_timeline)
    group_tids: dict[int, list[str]] = defaultdict(list)
    for k, th in enumerate(threads):
        for x in th["aliases"] + ([th["tid"]] if th["tid"] else []):
            if x not in group_tids[find(k)]:
                group_tids[find(k)].append(x)
    group_last: dict[int, pd.Timestamp] = {}
    canonical: dict[int, str] = {}
    for k, th in enumerate(threads):
        r = find(k)
        if th["tid"] and (r not in group_last or th["last_seen"] > group_last[r]):
            group_last[r], canonical[r] = th["last_seen"], th["tid"]

    recs = cells.to_dict("records")
    for r in recs:
        k, how, b = assign_banner(r, btimes, per, find)
        r["_thread"], r["_assign"], r["_banner"] = k, how, b
    groups: list[list[dict]] = []
    by_group: dict[int, list[dict]] = defaultdict(list)
    for r in recs:
        if r["_thread"] is None:
            r["_rule"] = 3
            groups.append([r])
        else:
            by_group[r["_thread"]].append(r)
    for g in sorted(by_group):
        rs = sorted(by_group[g], key=lambda r: (r["start_time"], r["service_name"]))
        if g in canonical:  # rule 1: one tracking ID (with aliases)
            for r in rs:
                r["_rule"] = 1
            groups.append(rs)
            continue
        cur, end = None, None
        for r in rs:  # rule 2: same banner group, overlapping/adjacent intervals
            r["_rule"] = 2
            if cur is not None and r["start_time"] <= end:
                cur.append(r)
                end = max(end, r["end_time"])
            else:
                cur, end = [r], r["end_time"]
                groups.append(cur)
    rows = []
    for g in groups:
        g.sort(key=lambda r: (r["start_time"], r["service_name"]))
        rule = g[0]["_rule"]
        first = g[0]
        last = max(g, key=lambda r: (r["end_time"], r["service_name"]))
        services = list(dict.fromkeys(r["service_name"] for r in g))
        codes = list(dict.fromkeys(c for r in g for c in r["_codes"]))
        cols = list(dict.fromkeys(c for r in g for c in r["_cols"]))
        top = max((r["severity_raw"] for r in g), key=_level_key)
        censored = bool(last["_censored"])
        flags = poll_flags(first["start_time"], first["_start_unc"], last["end_time"], last["_end_unc"], censored)
        flags += [f for f in dict.fromkeys(f for r in g for f in r["time_flags"].split(";"))
                  if f and not f.startswith(("poll_", "start_poll_")) and f not in ("end_censored", "missed_poll", "advisory")]
        if any("missed_poll" in r["time_flags"] for r in g):
            flags.append("missed_poll")
        # observed intervals vs outage envelope
        spans = sorted((r["start_time"], r["end_time"]) for r in g)
        reach = spans[0][1]
        for s0, e0 in spans[1:]:
            if s0 > reach:
                flags.append("noncontiguous")
                break
            reach = max(reach, e0)
        root = g[0]["_thread"] if rule in (1, 2) else None
        tid = canonical.get(root, "") if rule == 1 else ""
        aliases = [x for x in group_tids.get(root, []) if x != tid] if rule == 1 else []
        if rule == 1:
            flags.append("grouped_by_tracking_id")
            if aliases:
                flags.append("tracking_id_aliases")
        elif rule == 2:
            flags.append("grouped_by_banner")
        else:
            flags.append(first["_assign"])  # no_banner | banner_ambiguous
        if top == "Information":
            flags.append("advisory")
        banner = max(g, key=lambda r: (r["last_seen"], r["service_name"]))["_banner"] if rule in (1, 2) else None
        if banner:
            title = banner["title"] or f"{services[0]} - {top}"
            ids = ", ".join([tid] + aliases) if tid else ""
            desc = [f"Banner [{banner['level']}] {banner['title']}" + (f" (Tracking ID {ids})" if ids else "")
                    + f": {banner['text']}"]
        else:
            title = first["title"] if len(g) == 1 else f"{', '.join(services)} - {top}"
            desc = []
        desc.append("Dashboard cells:")
        desc += [f"- {r['service_name']}: {r['severity_raw']} in {', '.join(r['_cols'])} "
                 f"({r['start_time']:%Y-%m-%d %H:%M} - {r['end_time']:%Y-%m-%d %H:%M})" for r in g]
        oid = f"azure-dashboard:{tid}" if tid else f"azure-dashboard:{_slug(first['service_name'])}:{first['start_time']:%Y%m%dT%H%M%S}"
        rows.append({
            "provider": "azure",
            "source": SOURCE,
            "incident_id": oid,
            "service_id": ";".join(_slug(x) for x in services),
            "service_name": ";".join(services),
            "title": title,
            "description": "\n".join(desc),
            "severity_raw": top,
            "start_time": first["start_time"],
            "end_time": last["end_time"],
            "time_source": "snapshot",
            "time_flags": ";".join(dict.fromkeys(flags)),
            "first_seen": first["first_seen"],
            "last_seen": max(r["last_seen"] for r in g),
            "regions": ";".join(codes),
            "location_raw": "; ".join(cols),
            "location_source": "dashboard_cell",
            "scope": "multi_region" if len(codes) > 1 else "regional" if len(codes) == 1 else "unspecified",
            "_rule": rule,
            "_n_services": len(services),
            "_banner_tids": ";".join([tid] + aliases) if tid else "",
            "_prev_snapshot": first["_prev_snapshot"],
            "_cells": ";".join(r["incident_id"] for r in g),
        })
    df = pd.DataFrame(rows)
    df = df.sort_values(["start_time", "incident_id"]).reset_index(drop=True)
    dup = df.groupby("incident_id").cumcount()
    df.loc[dup > 0, "incident_id"] = df.loc[dup > 0, "incident_id"] + "#" + (dup[dup > 0] + 1).astype(str)
    return df


def _write(df: pd.DataFrame, name: str) -> pd.DataFrame:
    drop = {"_codes", "_cols", "_banner"} | ({"_cells"} if name == CELLS_SOURCE else set())
    extra = df[[c for c in df.columns if c.startswith("_") and c not in drop]]
    out = schema.conform(df)
    problems = schema.validate(out)
    assert problems == [], (name, problems)
    out.to_parquet(config.OUTPUT / f"{name}.parquet", index=False)
    pd.concat([out[["incident_id"]], extra], axis=1).to_parquet(config.WORK / f"{name}.extra.parquet", index=False)
    return out


def load_timeline():
    """(snaps, states, banners, raw_headers, n_versions, n_invalid) from the cache and manifest."""
    v = inventory.versions("azure", FILE)
    parsed = parse_all(list(v["sha1"]))
    valid = parsed[parsed["n_tables"] > 0]
    raw_headers: dict[str, set] = defaultdict(set)

    def ckey(col):
        k = ac.region_code(col) or col
        raw_headers[k].add(col)
        return k

    # cells keyed by region code where the header is a region (stable across header spellings), else
    # by the cleaned header text; service names without footnote marks
    states = {s: frozenset((clean_service(sv), ckey(col), lv) for sv, col, lv in json.loads(c))
              for s, c in zip(valid["sha1"], valid["cells"])}
    banners = dict(zip(valid["sha1"], valid["banners"].map(json.loads)))
    m = pd.read_parquet(config.MANIFEST, columns=["provider", "file", "sha1", "snapshot_time"],
                        filters=[("provider", "=", "azure"), ("file", "=", FILE)]).sort_values(["snapshot_time", "sha1"])
    snaps = list(zip(m["snapshot_time"], m["sha1"]))
    return snaps, states, banners, raw_headers, len(v), len(parsed) - len(valid)


def run() -> pd.DataFrame:
    snaps, states, banners, raw_headers, n_versions, n_invalid = load_timeline()
    print(f"{SOURCE}: {n_versions} versions, {n_invalid} without status tables (treated as missing polls)")
    intervals = build_intervals(snaps, states)
    incs = group_incidents(intervals)
    # every valid snapshot, also those without banners (a banner that vanished is seen as gone)
    btl = [(t, banners[s], states[s]) for t, s in snaps if s in states]
    cells = build_rows(incs, btl, raw_headers)
    outages = group_outages(cells, btl)
    oid = {c: o for o, cs in zip(outages["incident_id"], outages["_cells"]) for c in cs.split(";")}
    cells["description"] = [f"Outage: {oid[i]}\n{d}" for i, d in zip(cells["incident_id"], cells["description"])]
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    cells_out = _write(cells, CELLS_SOURCE)
    out = _write(outages, SOURCE)
    allcols = {c for st in states.values() for _, c, _ in st}
    print("columns without region code:", sorted(c for c in allcols if c not in ac.REGION_NAMES))
    print(f"{SOURCE}: {len(intervals)} intervals, {len(cells_out)} per-service incidents, {len(out)} outages")
    y = out["start_time"].dt.year
    print(pd.DataFrame({"cells": cells_out.groupby(cells_out["start_time"].dt.year).size(),
                        "outages": out.groupby(y).size(),
                        **{f"rule{k}": outages[outages["_rule"] == k].groupby(y).size() for k in (1, 2, 3)}})
          .fillna(0).astype(int).to_string())
    print("rule 3 reasons:", out.loc[outages["_rule"] == 3, "time_flags"].str.extract(r"(no_banner|banner_ambiguous)")[0].value_counts().to_dict())
    print("severity:", out["severity_raw"].value_counts().to_dict())
    print("scope:", out["scope"].value_counts().to_dict())
    return out
