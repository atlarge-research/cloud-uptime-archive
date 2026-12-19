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
3. Group per service: overlapping or adjacent intervals (any column, any level) form one incident;
   regions = all mapped columns, severity_raw = highest level, scope = multi_region if > 1 region.
   No cross-service grouping (see notes).

Times are bounds from polling: the true start lies between the previous snapshot and first_seen;
``time_flags`` carries poll_1h / poll_3h / poll_gt3h from the actual snapshot spacing around start and end.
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
FILE = "status-dashboard.html"
PARSER_VERSION = 3
CACHE = config.WORK / f"azure_dashboard_states_v{PARSER_VERSION}.parquet"

LEVELS = {"Information": 1, "Warning": 2, "Error": 3, "Critical": 3}
GAP = pd.Timedelta(hours=3.5)

_ACTIVE_RE = re.compile(rb'class="status-cell"[^>]*>\s*<span[^>]*data-label="?(?:Information|Warning|Error|Critical)')
_BANNER_RE = re.compile(rb'status-alert|class="row incidents ')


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
            service = _txt(tds[0])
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
        for k in list(open_):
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
        for k in cur:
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
    for iv in open_.values():
        iv["end"] = iv["last_seen"]
        iv["flags"].append("open_at_archive_end")
        out.append(iv)
    return out


def _poll_flag(hours: float) -> str:
    if hours <= 1.5:
        return "poll_1h"
    if hours <= 3.5:
        return "poll_3h"
    return "poll_gt3h"


def group_incidents(intervals: list[dict]) -> list[dict]:
    """Per service: overlapping/adjacent intervals -> one incident."""
    by_service = defaultdict(list)
    for iv in intervals:
        by_service[iv["key"][0]].append(iv)
    incs = []
    for service, ivs in by_service.items():
        ivs.sort(key=lambda x: (x["first_seen"], x["end"]))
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
    return incs


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def build_rows(incs: list[dict], banner_timeline: list[tuple[pd.Timestamp, list[dict]]],
               raw_headers: dict[str, set] | None = None) -> pd.DataFrame:
    btimes = [t for t, _ in banner_timeline]
    raw_headers = raw_headers or {}

    rows = []
    for inc in incs:
        keys = list(dict.fromkeys(iv["key"][1] for iv in inc["ivs"]))
        codes = [k for k in keys if k in ac.REGION_NAMES]
        # header text as shown (English display name where one was seen)
        cols = [ac.REGION_NAMES[k] if k in ac.REGION_NAMES and ac.REGION_NAMES[k] in raw_headers.get(k, {ac.REGION_NAMES[k]})
                else sorted(raw_headers.get(k, {k}))[0] for k in keys]
        levels = sorted({iv["key"][2] for iv in inc["ivs"]}, key=lambda x: LEVELS[x])
        top = max(levels, key=lambda x: LEVELS[x])
        flags = list(dict.fromkeys(f for iv in inc["ivs"] for f in iv["flags"]))
        first = min(inc["ivs"], key=lambda x: x["first_seen"])
        prev = first["prev_snapshot"]
        start_unc = (inc["first_seen"] - prev).total_seconds() / 3600 if prev is not None else None
        end_unc = (inc["end"] - inc["last_seen"]).total_seconds() / 3600 if "snapshot_gap" not in flags else None
        unc = [u for u in (start_unc, end_unc) if u is not None]
        if unc:
            flags.insert(0, _poll_flag(max(unc)))
        unmapped = [k for k in keys if k not in ac.REGION_NAMES]
        if unmapped and codes:
            flags.append("some_columns_not_regions")
        # banners shown while the incident was on the dashboard
        lo = bisect.bisect_left(btimes, inc["first_seen"])
        hi = bisect.bisect_right(btimes, inc["last_seen"])
        latest_banner: dict[tuple, dict] = {}
        for _, bl in banner_timeline[lo:hi]:
            for b in bl:
                latest_banner[(b["tracking_id"] or b["title"])] = b
        desc_parts = [f"Dashboard: {inc['service']}: {top} in {', '.join(cols)}"]
        for b in latest_banner.values():
            tid = f" (Tracking ID {b['tracking_id']})" if b["tracking_id"] else ""
            desc_parts.append(f"Banner [{b['level']}] {b['title']}{tid}: {b['text']}")
        rows.append({
            "provider": "azure",
            "source": SOURCE,
            "incident_id": f"azure-dashboard:{_slug(inc['service'])}:{inc['first_seen']:%Y%m%dT%H%M%S}",
            "service_id": _slug(inc["service"]),
            "service_name": inc["service"],
            "title": f"{inc['service']} - {top} - {', '.join(cols)}",
            "description": "\n".join(desc_parts),
            "severity_raw": top,
            "start_time": inc["first_seen"],
            "end_time": inc["end"],
            "time_source": "snapshot",
            "time_flags": ";".join(flags),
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
        })
    df = pd.DataFrame(rows)
    dup = df.groupby("incident_id").cumcount()
    df.loc[dup > 0, "incident_id"] = df.loc[dup > 0, "incident_id"] + "#" + (dup[dup > 0] + 1).astype(str)
    return df


def run() -> pd.DataFrame:
    v = inventory.versions("azure", FILE)
    parsed = parse_all(list(v["sha1"]))
    valid = parsed[parsed["n_tables"] > 0]
    print(f"{SOURCE}: {len(v)} versions, {len(parsed)} parsed, {len(parsed) - len(valid)} without status tables")
    # cells keyed by region code where the header is a region (stable across header spellings),
    # else by the cleaned header text (non-regional columns)
    raw_headers: dict[str, set] = defaultdict(set)

    def ckey(col):
        k = ac.region_code(col) or col
        raw_headers[k].add(col)
        return k

    states = {s: frozenset((sv, ckey(col), lv) for sv, col, lv in json.loads(c))
              for s, c in zip(valid["sha1"], valid["cells"])}
    banners = dict(zip(valid["sha1"], valid["banners"].map(json.loads)))
    m = pd.read_parquet(config.MANIFEST, columns=["provider", "file", "sha1", "snapshot_time"],
                        filters=[("provider", "=", "azure"), ("file", "=", FILE)]).sort_values("snapshot_time")
    snaps = list(zip(m["snapshot_time"], m["sha1"]))
    intervals = build_intervals(snaps, states)
    incs = group_incidents(intervals)
    btl = [(t, banners[s]) for t, s in snaps if s in banners and banners[s]]
    df = build_rows(incs, btl, raw_headers)
    extra = df[[c for c in df.columns if c.startswith("_")]]
    out = schema.conform(df).sort_values("start_time").reset_index(drop=True)
    extra = extra.loc[df.sort_values("start_time").index].reset_index(drop=True)
    problems = schema.validate(out)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    pd.concat([out[["incident_id"]], extra], axis=1).to_parquet(config.WORK / f"{SOURCE}.extra.parquet", index=False)
    # unmapped column headers (should only be non-regional columns)
    allcols = {c for st in states.values() for _, c, _ in st}
    print("columns without region code:", sorted(c for c in allcols if c not in ac.REGION_NAMES))
    print(f"{SOURCE}: {len(intervals)} intervals, {len(out)} incidents")
    print(out.groupby(out["start_time"].dt.year).size().to_string())
    print("severity:", out["severity_raw"].value_counts().to_dict())
    print("scope:", out["scope"].value_counts().to_dict())
    return out
