"""AWS Health Dashboard history (one-off pulls, May 2022 - May 2025).

Input: config.PULLS / "upto_may_2025/aws_new_data.zip", which holds
  <pull>_history_events.json   {service: [event, ...]}, about the 12 months before the pull
  <pull>_service_overview.json [{service, service_name, region_id, region_name, ...}]
Pulls: 2023may19, 2024april11, 2025may27 (history); 2023june14, 2024april11, 2024may27 (overview).

An event has date (UTC epoch of the first update), status, optional summary and arn,
event_log [{timestamp (UTC epoch), summary, status, message}] and optional
impacted_services {service: {service_name, current, max}}.

Rules (see output/aws_health_dashboard.notes.md):
- incident_id = service|date (same key as aws_status_feed). An event in several pulls is
  kept once, with the text of the latest pull.
- first/last_notification = first/last event_log timestamp (exact UTC).
- start/end from the message text (aws_common.times_from_updates); times without a zone
  are read in US Pacific time (zoneinfo America/Los_Angeles) and flagged zone_assumed.
- regions: region of the service id (or the overview's region_id), plus the regions of
  the impacted services. Services without a region: regions named in the text, else none.
"""

from __future__ import annotations

import json
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from .. import config, schema
from . import aws_common as ac

SOURCE = "aws_health_dashboard"
ZIP = "upto_may_2025/aws_new_data.zip"
PACIFIC = ZoneInfo("America/Los_Angeles")
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def pull_date(name: str) -> datetime:
    """'2024april11_history_events.json' -> 2024-04-11 (date of the pull)."""
    m = re.match(r"(\d{4})([a-z]+?)(\d{1,2})_", name)
    return datetime(int(m.group(1)), MONTHS[m.group(2)[:3]], int(m.group(3)), tzinfo=timezone.utc)


def read_pulls(folder: Path) -> tuple[list[tuple[datetime, dict]], dict]:
    """History pulls (oldest first) and the merged service overview (latest pull wins)."""
    files = sorted((p for p in folder.rglob("*.json") if ".ipynb_checkpoints" not in p.parts),
                   key=lambda p: pull_date(p.name))
    history, overview = [], {}
    for p in files:
        text = p.read_text(encoding="utf-8-sig")
        # 2023june14_service_overview.json has one stray character after the JSON array.
        data, end = json.JSONDecoder().raw_decode(text)
        if text[end:].strip():
            print(f"{SOURCE}: ignoring {len(text[end:].strip())} trailing chars in {p.name}")
        if p.name.endswith("_history_events.json"):
            history.append((pull_date(p.name), data))
        elif p.name.endswith("_service_overview.json"):
            for s in data:
                overview[s["service"]] = s
    return history, overview


def _pacific_offset(t: datetime) -> float:
    return t.astimezone(PACIFIC).utcoffset().total_seconds() / 3600


def _service_region(service: str, overview: dict) -> str:
    reg = ac.service_region(service)
    if not reg:
        reg = (overview.get(service) or {}).get("region_id") or ""
    return reg if reg in ac.REGIONS else ""


def build_event(service: str, ev: dict, overview: dict) -> dict:
    log = sorted(ev.get("event_log") or [], key=lambda u: int(u["timestamp"]))
    updates = []
    lines = []
    for u in log:
        t = datetime.fromtimestamp(int(u["timestamp"]), timezone.utc)
        text = ac.strip_html(str(u.get("message", "")))
        updates.append((t, _pacific_offset(t), text))
        lines.append(f"{t:%Y-%m-%d %H:%M} UTC {text}")
    first = updates[0][0] if updates else None
    last = updates[-1][0] if updates else None
    tt = ac.times_from_updates(updates)
    start, end, src, flags = ac.finish_times(tt, first, last)

    impacted = ev.get("impacted_services") or {}
    if impacted:
        lines.append("Impacted services: " + ", ".join(sorted(impacted)))
    text_all = "\n".join(lines)
    title = ev.get("summary") or (log[-1].get("summary") if log else "") or ""

    # Location
    primary = _service_region(service, overview)
    others = {r for s in impacted if (r := _service_region(s, overview))}
    ov = overview.get(service) or {}
    if primary:
        regs = sorted({primary} | others)
        loc = {"regions": ";".join(regs), "location_raw": ov.get("region_name") or primary,
               "location_source": "service_id", "scope": "multi_region" if len(regs) > 1 else "regional"}
    elif others:
        regs = sorted(others)
        loc = {"regions": ";".join(regs), "location_raw": ";".join(regs), "location_source": "feed_field",
               "scope": "multi_region" if len(regs) > 1 else "unspecified"}
    else:
        regs = ac.text_regions(text_all)
        scope = ac.text_scope(text_all)
        if regs:
            loc = {"regions": ";".join(regs), "location_raw": ";".join(r.upper() for r in regs),
                   "location_source": "text",
                   "scope": scope or ("multi_region" if len(regs) > 1 else "unspecified")}
        else:
            loc = {"regions": "", "location_raw": "", "location_source": "none", "scope": scope or "unspecified"}

    return {
        "provider": "aws", "source": SOURCE, "incident_id": f"{service}|{ev['date']}",
        "service_id": service, "service_name": ov.get("service_name", ""),
        "title": ac.strip_html(str(title)), "description": text_all, "severity_raw": str(ev.get("status", "")),
        "start_time": start, "end_time": end, "time_source": src, "time_flags": ";".join(dict.fromkeys(flags)),
        "first_notification": first, "last_notification": last,
        **loc,
    }


def build(history: list[tuple[datetime, dict]], overview: dict) -> pd.DataFrame:
    events: dict[str, dict] = {}
    pulls: dict[str, list[str]] = {}
    for when, data in history:  # oldest first: later pulls overwrite
        for service, evs in data.items():
            for ev in evs:
                row = build_event(service, ev, overview)
                events[row["incident_id"]] = row
                pulls.setdefault(row["incident_id"], []).append(f"{when:%Y-%m-%d}")
    df = pd.DataFrame(list(events.values()))
    df["pulls"] = df["incident_id"].map(lambda k: ";".join(pulls[k]))
    return df.sort_values(["start_time", "incident_id"]).reset_index(drop=True)


def summary(df: pd.DataFrame) -> None:
    year = df["start_time"].dt.year.astype("Int64")
    print(pd.crosstab(year, df["time_source"], margins=True).to_string())
    print("location_source:", df["location_source"].value_counts().to_dict())
    print("scope:", df["scope"].value_counts().to_dict())
    fl = df["time_flags"].str.split(";").explode()
    print("flags:", fl[fl != ""].value_counts().to_dict())


def run() -> pd.DataFrame:
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(config.PULLS / ZIP) as z:
            z.extractall(tmp)
        history, overview = read_pulls(Path(tmp))
    raw = build(history, overview)
    print(f"{SOURCE}: {len(history)} history pulls, {sum(len(v) for _, d in history for v in d.values())} "
          f"events, {len(raw)} distinct; in several pulls: {(raw['pulls'].str.count(';') > 0).sum()}")
    df = schema.conform(raw)
    problems = schema.validate(df)
    assert problems == [], problems
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    summary(df)
    return df
