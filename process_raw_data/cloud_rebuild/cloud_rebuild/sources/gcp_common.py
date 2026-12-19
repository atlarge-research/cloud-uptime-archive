"""Helpers for the Google Cloud status feed: keys, times, text and locations.

Feed eras (snapshot json-feed.html):
- old (Nov 2017 - 19 Apr 2021): ``number`` is a per-service counter (17018, 21005, ...),
  unique only together with ``service_key``; ``uri`` is ``/incident/<service_key>/<number>``.
- new (20 Apr 2021 - ): ``id`` is a 20-char opaque id, ``uri`` is ``incidents/<id>``,
  ``number`` is a large opaque integer string.
Both eras put one product per record (a multi-product outage is several records).
"""

import ast
import html
import re

import pandas as pd

# GCP region codes (cloud.google.com/about/locations, plus older/special regions seen in the feed).
GCP_REGIONS = frozenset(
    """
    africa-south1
    asia-east1 asia-east2 asia-northeast1 asia-northeast2 asia-northeast3 asia-south1 asia-south2
    asia-southeast1 asia-southeast2 australia-southeast1 australia-southeast2
    europe-central2 europe-north1 europe-north2 europe-southwest1 europe-west1 europe-west2
    europe-west3 europe-west4 europe-west6 europe-west8 europe-west9 europe-west10 europe-west12
    me-central1 me-central2 me-west1
    northamerica-northeast1 northamerica-northeast2 northamerica-south1
    southamerica-east1 southamerica-west1
    us-central1 us-central2 us-east1 us-east4 us-east5 us-east7 us-south1
    us-west1 us-west2 us-west3 us-west4 us-west8
    """.split()
)

# Region or zone token, e.g. us-central1, europe-west2-b. Only codes in GCP_REGIONS are kept.
REGION_RE = re.compile(
    r"(?<![\w-])((?:africa|asia|australia|europe|me|northamerica|southamerica|us)-"
    r"(?:central|east|north|northeast|northwest|south|southeast|southwest|west)\d{1,2})"
    r"(?:-([a-z]))?(?![\w-])"
)
GLOBAL_TITLE_RE = re.compile(r"^\s*global\s*:", re.I)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"[ \t\r\f\v]+")


def to_utc(value):
    """ISO timestamp with offset ('...Z' or '+00:00') -> UTC Timestamp; None/'' -> NaT."""
    if value is None or value == "":
        return pd.NaT
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:  # never observed in the feed; treat as error rather than guess
        raise ValueError(f"timestamp without offset: {value!r}")
    return ts.tz_convert("UTC")


def incident_key(rec: dict) -> str:
    """Era-specific key: new-era ``id``, else ``<service_key>/<number>`` from the old uri."""
    if rec.get("id"):
        return rec["id"]
    uri = rec.get("uri") or ""
    m = re.fullmatch(r"/?incidents?/([^/]+)/(\d+)", uri)
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    return f"{rec['service_key']}/{rec['number']}"


def plain_text(text: str) -> str:
    """Strip HTML tags/entities and trailing spaces; keep line breaks."""
    if not text:
        return ""
    t = html.unescape(TAG_RE.sub("", text)) if "<" in text or "&" in text else text
    lines = [WS_RE.sub(" ", ln).strip() for ln in t.replace("\r\n", "\n").split("\n")]
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def updates_of(rec: dict) -> list[dict]:
    ups = rec.get("updates") or []
    if not ups:
        mru = rec.get("most_recent_update") or rec.get("most-recent-update")
        ups = [mru] if mru else []
    return sorted(ups, key=lambda u: (str(to_utc(u.get("when") or u.get("created")))))


def description(rec: dict) -> str:
    """Updates oldest first, each prefixed with its UTC time."""
    parts = []
    for u in updates_of(rec):
        when = to_utc(u.get("when") or u.get("created"))
        stamp = when.strftime("%Y-%m-%d %H:%M UTC") if pd.notna(when) else "?"
        parts.append(f"[{stamp}] {plain_text(u.get('text', ''))}")
    return "\n\n".join(parts)


def _as_list(value) -> list:
    """Location lists come as lists (feed), numpy arrays or str(list) (pull)."""
    if value is None:
        return []
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return []
        value = ast.literal_eval(value)
    return [dict(x) for x in list(value)]


def feed_locations(rec: dict) -> list[dict] | None:
    """All location dicts in a record (currently/previously/update-level).

    Returns None when the record has no location fields at all (old era), [] when the
    fields exist but are empty.
    """
    found = None
    out: list[dict] = []
    for k in ("currently_affected_locations", "previously_affected_locations"):
        if k in rec and rec[k] is not None and not (isinstance(rec[k], str) and rec[k].strip() == ""):
            found = True
            out += _as_list(rec[k])
    for u in rec.get("updates") or []:
        if "affected_locations" in u and u["affected_locations"] is not None:
            found = True
            out += _as_list(u["affected_locations"])
    return out if found else None


def classify_locations(locs: list[dict]) -> dict:
    """Location dicts {'id','title'} -> regions / scope / location_raw.

    - id 'global'               -> scope global (not a region)
    - id a region code          -> region
    - id a zone (region-x)      -> its region
    - any other id ('us', 'europe', 'asia', ... titled 'Multi-region: ...') -> kept in regions
      as the GCP multi-region code, scope multi_region
    """
    regions: list[str] = []
    titles: list[str] = []
    is_global = is_multi = False
    for loc in locs:
        lid = (loc.get("id") or "").strip()
        title = (loc.get("title") or lid).strip()
        if title and title not in titles:
            titles.append(title)
        if not lid:
            continue
        if lid.lower() == "global":
            is_global = True
            continue
        m = REGION_RE.fullmatch(lid)
        code = m.group(1) if m else lid
        if not m:
            is_multi = True
        if code not in regions:
            regions.append(code)
    regions.sort()
    if is_global:
        scope = "global"
    elif is_multi or len(regions) > 1:
        scope = "multi_region"
    elif len(regions) == 1:
        scope = "regional"
    else:
        scope = "unspecified"
    return {"regions": ";".join(regions), "location_raw": "; ".join(titles), "scope": scope}


def text_regions(text: str) -> tuple[list[str], list[str]]:
    """Known GCP region codes mentioned in text (zones mapped to their region).

    Returns (sorted region codes, raw tokens in order of appearance)."""
    regions, raw = set(), []
    for m in REGION_RE.finditer(text or ""):
        if m.group(1) in GCP_REGIONS:
            regions.add(m.group(1))
            tok = m.group(0)
            if tok not in raw:
                raw.append(tok)
    return sorted(regions), raw


def text_location(title: str, desc: str) -> dict:
    """Rule 3: known GCP region codes named in the text.

    Regions named in the title are used if there are any, else regions named in the
    update texts. A title starting 'Global:' -> scope global (title regions only). Otherwise scope is
    regional (one region) or multi_region (several regions listed).
    """
    regions, raw = text_regions(title)
    if GLOBAL_TITLE_RE.match(title or ""):  # regions from the title only
        return {"regions": ";".join(regions), "location_raw": "; ".join(["Global:"] + raw),
                "scope": "global", "location_source": "text"}
    if not regions:
        regions, raw = text_regions(desc)
    if regions:
        return {"regions": ";".join(regions), "location_raw": "; ".join(raw),
                "scope": "regional" if len(regions) == 1 else "multi_region", "location_source": "text"}
    return {"regions": "", "location_raw": "", "scope": "unspecified", "location_source": "none"}


# --- Impact window stated in the text --------------------------------------------------
# Only two explicit forms are parsed, and only when a time zone is stated:
#   A  "Incident Start: 24 May 2022 18:04" + "Incident End: 25 May 2022 12:19", zone inline
#      or from the report header "(All Times US/Pacific)";
#   B  "On Tuesday, 17 July 2018, from 12:17 to 12:49 PDT" (also "between .. and ..").
# B is skipped when it continues with "and (again) from" (several windows) or when the end
# clock time is before the start clock time (window crosses midnight with only one date).

MONTHS = {m: i for i, ms in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
     ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
     ("oct", "october"), ("nov", "november"), ("dec", "december")], 1) for m in ms}
_DATE = (r"\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Z][a-z]+,?\s+\d{4}"
         r"|[A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}")
_ZONE = r"US/\s?Pacific(?:\s+Time)?|Pacific\s+Time|PDT|PST|PT|UTC|GMT"
_WEEKDAY = r"(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,?\s+)?"
_A_RE = {k: re.compile(rf"Incident {k}:\**\s*(?P<date>{_DATE}),?\s*(?:at\s+)?(?P<t>\d{{1,2}}:\d{{2}})"
                       rf"(?:\s*(?P<z>{_ZONE})(?![A-Za-z]))?") for k in ("Start", "End")}
_A_HEADER = re.compile(r"\(All times (?:in )?(?P<z>[^)]*)\)", re.I)
_B_RE = re.compile(rf"\bOn\s+{_WEEKDAY}(?P<date>{_DATE}),?\s+(?:from|between)\s+(?P<t1>\d{{1,2}}:\d{{2}})"
                   rf"\s*(?:to|and|until|-)\s*(?P<t2>\d{{1,2}}:\d{{2}})\s*(?P<z>{_ZONE})(?![A-Za-z])", re.I)
_B_MORE = re.compile(r"\s*(?:time)?\s*,?\s*and\s+(?:again\s+)?from\b", re.I)


def _zone(z: str | None):
    """Zone text -> tzinfo. US/Pacific & Pacific Time use the DST-aware zone; abbreviations are fixed."""
    from datetime import timedelta, timezone
    from zoneinfo import ZoneInfo
    if not z:
        return None
    z = re.sub(r"\s+", " ", z).strip().upper()
    if z == "PDT":
        return timezone(timedelta(hours=-7))
    if z == "PST":
        return timezone(timedelta(hours=-8))
    if z in ("UTC", "GMT"):
        return timezone.utc
    if z in ("PT",) or "PACIFIC" in z:
        return ZoneInfo("America/Los_Angeles")
    return None


def _date(s: str):
    s = s.replace(",", " ")
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s.strip())
    if m:
        return int(m[1]), int(m[2]), int(m[3])
    parts = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s).split()
    if len(parts) != 3:
        return None
    if parts[0].isdigit():
        d, mon, y = parts
    else:
        mon, d, y = parts
    mo = MONTHS.get(mon.lower())
    return (int(y), mo, int(d)) if mo and d.isdigit() and y.isdigit() else None


def _ts(date: str, hhmm: str, tz):
    ymd = _date(date)
    if ymd is None or tz is None:
        return pd.NaT
    h, mi = map(int, hhmm.split(":"))
    try:
        return pd.Timestamp(year=ymd[0], month=ymd[1], day=ymd[2], hour=h, minute=mi, tz=tz).tz_convert("UTC")
    except ValueError:
        return pd.NaT


def window_in_text(text: str):
    """(start_utc, end_utc, form, raw) for an explicit impact window in one update text, else None."""
    a_s, a_e = _A_RE["Start"].search(text or ""), _A_RE["End"].search(text or "")
    if a_s and a_e:
        header = _A_HEADER.search(text)
        hz = header and _zone(re.sub(r"(?i)\s*(daylight|standard)?\s*time$", "", header["z"]))
        s = _ts(a_s["date"], a_s["t"], _zone(a_s["z"]) or hz)
        e = _ts(a_e["date"], a_e["t"], _zone(a_e["z"]) or hz)
        if pd.notna(s) and pd.notna(e) and e >= s:
            return s, e, "incident_start_end", f"{a_s.group(0)} | {a_e.group(0)}"
    for m in _B_RE.finditer(text or ""):
        if _B_MORE.match(text, m.end()):
            continue
        tz = _zone(m["z"])
        if tuple(map(int, m["t2"].split(":"))) < tuple(map(int, m["t1"].split(":"))):
            continue
        s, e = _ts(m["date"], m["t1"], tz), _ts(m["date"], m["t2"], tz)
        if pd.notna(s) and pd.notna(e):
            return s, e, "on_date_from_to", m.group(0)
    return None


def text_window(rec: dict):
    """Impact window from the newest update that states one (incident reports are usually last)."""
    for u in reversed(updates_of(rec)):
        w = window_in_text(plain_text(u.get("text", "")))
        if w:
            return w
    return None
