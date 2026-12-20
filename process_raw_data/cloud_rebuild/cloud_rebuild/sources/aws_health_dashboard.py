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
  the impacted services, plus regions stated in impact sentences of the final message
  (aws_common.locate). Scope statements from the final message only.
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
    sprec, eprec = ac.precision(tt, src)
    rurl, rflags = ac.review_url(str(u.get("message", "")) for u in log)  # raw messages keep the href
    flags += rflags
    if ac.is_informational(str(ev.get("summary") or (log[-1].get("summary") if log else "") or ""), updates):
        flags.append("informational_post")

    impacted = ev.get("impacted_services") or {}
    if impacted:
        lines.append("Impacted services: " + ", ".join(sorted(impacted)))
    text_all = "\n".join(lines)
    title = ev.get("summary") or (log[-1].get("summary") if log else "") or ""

    # Location: posting key's region + impacted services' regions + regions stated in the final account.
    primary = _service_region(service, overview)
    others = {r for x in impacted if (r := _service_region(x, overview))}
    ov = overview.get(service) or {}
    final = ac.final_account(updates)
    loc = ac.locate(primary, others, final,
                    (ov.get("region_name") or primary) if primary else "",
                    earlier=[t for _, _, t in updates])

    return {
        "provider": "aws", "source": SOURCE, "incident_id": f"{service}|{ev['date']}",
        "service_id": service, "service_name": ov.get("service_name", ""),
        "title": ac.strip_html(str(title)), "description": text_all,
        "severity_raw": str(ev.get("status", "")), "severity": ac.severity(str(ev.get("status", ""))),
        "start_precision_min": sprec, "end_precision_min": eprec, "review_url": rurl, "has_review": bool(rurl),
        # impacted services with their own peak level ("max"), for the impacts table
        "_impacted": [(k, str((v or {}).get("max", ""))) for k, v in sorted(impacted.items())],
        "start_time": start, "end_time": end, "time_source": src, "time_flags": ";".join(dict.fromkeys(flags)),
        "first_notification": first, "last_notification": last,
        "follow_up": len(log) == 1 and bool(ac.INFO_RE.search(updates[0][2])) and "aws.amazon.com/message" in updates[0][2],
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
    n_follow = int(df["follow_up"].sum())
    if n_follow:  # pure pointers to a post-event summary are not incidents
        print(f"{SOURCE}: dropping {n_follow} follow-up posts: {list(df.loc[df['follow_up'], 'incident_id'])}")
    df = df[~df["follow_up"]].drop(columns="follow_up")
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
    imp = build_impacts(raw, df)
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    df.to_parquet(config.OUTPUT / f"{SOURCE}.parquet", index=False)
    imp.to_parquet(config.OUTPUT / f"{SOURCE}_impacts.parquet", index=False)
    summary(df)
    print(f"{SOURCE}: review_url per year {df[df.review_url != ''].start_time.dt.year.value_counts().sort_index().to_dict()}; "
          f"official PES check {ac.check_pes(df.review_url)}")
    print(f"{SOURCE}_impacts: {len(imp)} rows; evidence {imp['evidence'].value_counts().to_dict()}; "
          f"severity {df['severity'].value_counts().to_dict()}")
    return df


def build_impacts(raw: pd.DataFrame, df: pd.DataFrame) -> pd.DataFrame:
    """Posting service + regions from the text + every impacted service of the event (its region
    from the service key, its level from the event's impacted_services 'max')."""
    extra = dict(zip(raw["incident_id"], raw["_impacted"]))
    imp = schema.conform(ac.impacts(df, extra), schema.IMPACT_COLUMNS)
    problems = schema.validate_impacts(imp, df)
    assert problems == [], problems
    return imp
