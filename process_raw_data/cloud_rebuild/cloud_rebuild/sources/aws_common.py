"""Shared helpers for the AWS sources: region table, time zones, and parsing of the
time expressions AWS writes in its status texts ("Between 1:40 PM and 2:09 PM PST").

All functions are deterministic. Anything that cannot be determined is reported
through flags instead of being guessed.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

# --------------------------------------------------------------------------- regions

# Canonical AWS region codes with the short names AWS used on its status pages
# (taken from the AWS Health Dashboard service overview, plus older names).
REGION_NAMES = {
    "us-east-1": "N. Virginia", "us-east-2": "Ohio", "us-west-1": "N. California", "us-west-2": "Oregon",
    "ca-central-1": "Canada-Central", "ca-west-1": "Calgary", "mx-central-1": "Mexico-Central",
    "sa-east-1": "Sao Paulo",
    "eu-west-1": "Ireland", "eu-west-2": "London", "eu-west-3": "Paris", "eu-central-1": "Frankfurt",
    "eu-central-2": "Zurich", "eu-north-1": "Stockholm", "eu-south-1": "Milan", "eu-south-2": "Spain",
    "il-central-1": "Tel Aviv", "me-south-1": "Bahrain", "me-central-1": "UAE", "af-south-1": "Cape Town",
    "ap-east-1": "Hong Kong", "ap-south-1": "Mumbai", "ap-south-2": "Hyderabad",
    "ap-northeast-1": "Tokyo", "ap-northeast-2": "Seoul", "ap-northeast-3": "Osaka",
    "ap-southeast-1": "Singapore", "ap-southeast-2": "Sydney", "ap-southeast-3": "Jakarta",
    "ap-southeast-4": "Melbourne", "ap-southeast-5": "Malaysia", "ap-southeast-7": "Thailand",
    "us-gov-west-1": "GovCloud (US-West)", "us-gov-east-1": "GovCloud (US-East)",
    "cn-north-1": "Beijing", "cn-northwest-1": "Ningxia",
}
REGIONS = set(REGION_NAMES)

# Service ids that carry an old region name instead of a code. "US Standard" was the
# original name of the S3 endpoint in us-east-1 (renamed in 2015).
SERVICE_REGION_ALIASES = {"s3-us-standard": "us-east-1"}

_REGION_CODE = r"(?:us|eu|ap|sa|ca|cn|me|af|il|mx)-(?:gov-)?[a-z]+-\d"
SERVICE_REGION_RE = re.compile(rf"-({_REGION_CODE})$")
TEXT_REGION_RE = re.compile(rf"(?<![\w-])({_REGION_CODE})(?![\w-])", re.I)


def service_region(service: str) -> str:
    """Region code at the end of a service id ('ec2-us-east-1' -> 'us-east-1'), or ''."""
    if service in SERVICE_REGION_ALIASES:
        return SERVICE_REGION_ALIASES[service]
    m = SERVICE_REGION_RE.search(service)
    return m.group(1) if m and m.group(1) in REGIONS else ""


def text_regions(text: str) -> list[str]:
    """Region codes written out in a text ('... in the US-EAST-1 Region'), sorted, unique."""
    text = re.sub(r"https?://\S+", " ", text)  # console URLs carry region codes
    return sorted({m.lower() for m in TEXT_REGION_RE.findall(text) if m.lower() in REGIONS})


# Explicit statements about the extent of an event (used only for services without a region).
GLOBAL_RE = re.compile(r"\b(?:all (?:AWS |commercial )?regions|globally|worldwide)\b", re.I)
MULTI_RE = re.compile(r"\b(?:multiple|several|many) (?:AWS )?regions\b", re.I)


def text_scope(text: str) -> str:
    if GLOBAL_RE.search(text):
        return "global"
    if MULTI_RE.search(text):
        return "multi_region"
    return ""


# --------------------------------------------------------------------------- text helpers


def strip_html(fragment: str) -> str:
    s = re.sub(r"<br\s*/?>", " ", fragment, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------- time zones

# Fixed meaning of every abbreviation we accept. Others (CST, IST, BST, ...) are ambiguous
# and only used when an explicit "(UTC+8)" style offset follows them.
ZONE_OFFSETS = {
    "PST": -8, "PDT": -7, "EST": -5, "EDT": -4, "UTC": 0, "GMT": 0,
    "CET": 1, "CEST": 2, "JST": 9, "KST": 9,
}

MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
         ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
         ("oct", "october"), ("nov", "november"), ("dec", "december")]
    )
    for m in names
}
_MON = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|" \
       r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)"
_ZONE = r"(?:\(?UTC\s?[+-]\s?\d{1,2}(?::?\d{2})?\)?|(?:[A-Z]{2,4}\s?)?\(UTC\s?[+-]\s?\d{1,2}(?::?\d{2})?\)|" \
        + "|".join(sorted(ZONE_OFFSETS, key=len, reverse=True)) + r")"


def _point(p: str) -> str:
    """Regex for one point in time: [Month D[, YYYY] [at]] H[:MM] [AM|PM] [ZONE] [[on] Month D | D Month [, YYYY]]."""
    return (
        rf"(?:(?P<{p}mon1>{_MON})\.?\s+(?P<{p}day1>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?:(?P<{p}year1>\d{{4}}),?\s+)?(?:at\s+)?)?"
        rf"(?P<{p}h>\d{{1,2}})(?:[:.](?P<{p}mi>\d{{2}}))?\s?(?P<{p}ap>[AaPp]\.?[Mm]\b\.?)?"
        rf"(?:\s?(?P<{p}zone>{_ZONE}))?"
        rf"(?:,?\s+(?:on\s+)?(?:(?P<{p}mon2>{_MON})\.?\s+(?P<{p}day2>\d{{1,2}})(?:st|nd|rd|th)?\b"
        rf"|(?P<{p}day3>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<{p}mon3>{_MON})\b)(?:,?\s+(?P<{p}year2>\d{{4}}))?)?"
    )


RANGE_RES = [
    re.compile(rf"\b[Bb]etween\s+{_point('a')}\s*,?\s+(?:and|to|until)\s+{_point('b')}"),
    re.compile(rf"\b[Ff]rom\s+{_point('a')}\s*,?\s+(?:to|until|through)\s+{_point('b')}"),
]
START_RE = re.compile(
    rf"\b(?:[Bb]eginning|[Ss]tarting|[Bb]egan|[Ss]tarted)\s+(?:(?:at|on|around|approximately|from)\s+)*{_point('a')}"
)
POINT_RE = re.compile(_point("a"))
END_RES = [
    re.compile(rf"\b(?:resolved|recovered|mitigated|restored|returned to normal(?: levels)?)\s+(?:at|by|as of)\s+{_point('a')}"),
    re.compile(rf"\b[Aa]s of\s+{_point('a')}[^.]*?\b(?:resolved|recovered|mitigated|restored|operating normally)\b"),
]


@dataclass
class Point:
    hour: int | None          # 0-23 if meridiem known (or 24h zone), else 1-12 raw
    minute: int
    meridiem: str | None      # 'AM' | 'PM' | None
    offset: float | None      # hours east of UTC, None if no zone written
    month: int | None = None
    day: int | None = None
    year: int | None = None
    flags: list = field(default_factory=list)

    @property
    def has_date(self) -> bool:
        return self.month is not None


def _zone_offset(z: str | None) -> float | None:
    if not z:
        return None
    m = re.search(r"UTC\s?([+-])\s?(\d{1,2})(?::?(\d{2}))?", z)
    if m:
        off = int(m.group(2)) + int(m.group(3) or 0) / 60
        return off if m.group(1) == "+" else -off
    return ZONE_OFFSETS.get(z.strip())


def point_from_match(m: re.Match, p: str) -> Point | None:
    g = lambda k: m.group(p + k)  # noqa: E731
    if g("mi") is None and g("ap") is None:
        return None  # a bare number is not a time
    h, mi = int(g("h")), int(g("mi") or 0)
    if h > 23 or mi > 59:
        return None
    ap = g("ap")
    mer = None
    if ap:
        if not 1 <= h <= 12:
            return None
        mer = "PM" if ap[0] in "Pp" else "AM"
        h = h % 12 + (12 if mer == "PM" else 0)
    elif h > 12 or h == 0:
        mer = "24h"
    mon = g("mon1") or g("mon2") or g("mon3")
    day = g("day1") or g("day2") or g("day3")
    year = g("year1") or g("year2")
    pt = Point(h, mi, mer, _zone_offset(g("zone")))
    if mon:
        pt.month, pt.day = MONTHS[mon.lower().rstrip(".")], int(day)
        pt.year = int(year) if year else None
    return pt


def _set_meridiem(pt: Point, mer: str) -> Point:
    h = pt.hour % 12 + (12 if mer == "PM" else 0)
    return Point(h, pt.minute, mer, pt.offset, pt.month, pt.day, pt.year, list(pt.flags))


def _local_dt(d: date, pt: Point, offset: float) -> datetime:
    """UTC datetime for wall-clock time pt on local date d at the given UTC offset."""
    local = datetime(d.year, d.month, d.day, pt.hour, pt.minute)
    return (local - timedelta(hours=offset)).replace(tzinfo=timezone.utc)


def _dated(pt: Point, ref: datetime, offset: float) -> datetime | None:
    """Resolve a point with an explicit month/day. Year: as written, else the one nearest to ref."""
    years = [pt.year] if pt.year else [ref.year - 1, ref.year, ref.year + 1]
    best = None
    for y in years:
        try:
            dt = _local_dt(date(y, pt.month, pt.day), pt, offset)
        except ValueError:
            continue
        if best is None or abs(dt - ref) < abs(best - ref):
            best = dt
    return best


def resolve_before(pt: Point, ref: datetime, offset: float, tolerance=timedelta(0)) -> datetime | None:
    """UTC time of pt: explicit date if written, else the latest occurrence at or before ref (+tolerance)."""
    if pt.has_date:
        return _dated(pt, ref, offset)
    local_ref = ref + timedelta(hours=offset)
    dt = _local_dt(local_ref.date(), pt, offset)
    if dt > ref + tolerance:
        dt -= timedelta(days=1)
    return dt


def resolve_nearest(pt: Point, ref: datetime, offset: float) -> datetime | None:
    """UTC time of pt: explicit date if written, else the occurrence nearest to ref (within 12 h)."""
    if pt.has_date:
        return _dated(pt, ref, offset)
    local_ref = ref + timedelta(hours=offset)
    cands = [_local_dt(local_ref.date() + timedelta(days=k), pt, offset) for k in (-1, 0, 1)]
    return min(cands, key=lambda c: abs(c - ref))


# --------------------------------------------------------------------------- start / end from text

# A text time this much later than the update that contains it is still taken as the same
# day (AWS update stamps and the times in the text are written by hand).
TEXT_TOLERANCE = timedelta(minutes=15)


@dataclass
class TextTimes:
    start: datetime | None = None
    end: datetime | None = None
    kind: str = ""                 # range | start_only | ''
    flags: list = field(default_factory=list)


def _range_in(text: str, ref: datetime, default_offset: float) -> TextTimes | None:
    """All 'Between A and B' phrases in one update. start = earliest A, end = latest B."""
    found = []
    flags = []
    matches = sorted((m for rx in RANGE_RES for m in rx.finditer(text)), key=lambda m: m.start())
    for m in matches:
        a, b = point_from_match(m, "a"), point_from_match(m, "b")
        if a is None or b is None:
            continue
        # Zone: each side's own, else the other side's, else the update's.
        off_b = b.offset if b.offset is not None else a.offset
        off_a = a.offset if a.offset is not None else off_b
        if off_b is None:
            off_a = off_b = default_offset
            flags.append("zone_assumed")
        # Meridiem: a missing one is taken from the other side; if that would put the
        # start after the end on the same day, the start is in the morning.
        if a.meridiem is None and b.meridiem in ("AM", "PM"):
            a = _set_meridiem(a, b.meridiem)
            if (a.hour, a.minute) > (b.hour, b.minute) and not (a.has_date or b.has_date):
                a = _set_meridiem(a, "AM")
            flags.append("meridiem_inferred")
        if b.meridiem is None and a.meridiem in ("AM", "PM"):
            b = _set_meridiem(b, a.meridiem)
            if (b.hour, b.minute) < (a.hour, a.minute) and a.meridiem == "AM":
                b = _set_meridiem(b, "PM")
            flags.append("meridiem_inferred")
        if a.meridiem is None or b.meridiem is None:
            flags.append("meridiem_unknown")
            continue
        if b.has_date:
            end = _dated(b, ref, off_b)
        elif a.has_date:
            # "Between August 13 8:33 PM and 2:24 AM PDT": end is the first occurrence after the start.
            start0 = _dated(a, ref, off_a)
            end = _local_dt((start0 + timedelta(hours=off_b)).date(), b, off_b)
            if end < start0:
                end += timedelta(days=1)
        else:
            end = resolve_before(b, ref, off_b, TEXT_TOLERANCE)
        start = _dated(a, end, off_a) if a.has_date else resolve_before(a, end, off_a)
        if start is None or end is None:
            continue
        found.append((start, end))
    if not found:
        return None
    if len(found) > 1:
        flags.append("multiple_ranges")
    return TextTimes(min(s for s, _ in found), max(e for _, e in found), "range", flags)


def _start_in(text: str, ref: datetime, default_offset: float) -> TextTimes | None:
    """'Beginning at A ...' phrases: start = earliest A; end = latest time written after it."""
    m = START_RE.search(text)
    if not m:
        return None
    a = point_from_match(m, "a")
    if a is None or a.meridiem is None:
        return None
    flags = []
    off = a.offset
    if off is None:
        off, flags = default_offset, ["zone_assumed"]
    start = resolve_before(a, ref, off, TEXT_TOLERANCE)
    end = None
    for m2 in POINT_RE.finditer(text, m.end()):
        b = point_from_match(m2, "a")
        if b is None or b.meridiem not in ("AM", "PM"):
            continue
        off_b = b.offset if b.offset is not None else off
        t = resolve_before(b, ref, off_b, TEXT_TOLERANCE)
        if t is not None and t >= start and (end is None or t > end):
            end = t
    return TextTimes(start, end, "start_only", flags)


def _end_in(text: str, ref: datetime, default_offset: float) -> TextTimes | None:
    """'The issue was resolved at B' / 'As of B, ... recovered': end = latest such B."""
    end, flags = None, []
    for rx in END_RES:
        for m in rx.finditer(text):
            b = point_from_match(m, "a")
            if b is None or b.meridiem not in ("AM", "PM"):
                continue
            off = b.offset
            if off is None:
                off = default_offset
                flags.append("zone_assumed")
            t = resolve_before(b, ref, off, TEXT_TOLERANCE)
            if end is None or t > end:
                end = t
    return TextTimes(None, end, "end_only", flags) if end else None


def times_from_updates(updates: list[tuple[datetime, float, str]]) -> TextTimes:
    """Start/end from the latest update that states them.

    updates: (update time UTC, UTC offset of the update's zone, plain text), oldest first.
    The latest update with a 'Between ...' / 'From ... to ...' range wins; else the latest
    with a 'Beginning at ...' phrase; else the latest with 'resolved at ...' (end only).
    """
    for t, off, text in reversed(updates):
        r = _range_in(text, t, off)
        if r:
            return r
    for t, off, text in reversed(updates):
        r = _start_in(text, t, off)
        if r:
            return r
    for t, off, text in reversed(updates):
        r = _end_in(text, t, off)
        if r:
            return r
    return TextTimes()


def finish_times(tt: TextTimes, first_note, last_note) -> tuple:
    """Combine text times with notification times. Returns (start, end, time_source, flags)."""
    flags = list(dict.fromkeys(tt.flags))
    start, end = tt.start, tt.end
    if start is not None and end is not None and end < start:
        flags.append("text_end_before_start")
        start = end = None
    if start is None and end is None:
        src = "notification"
        start, end = first_note, last_note
        if tt.kind == "":
            flags.append("no_time_in_text")
    elif start is None:
        src = "notification+text"
        start = first_note
        flags.append("start_from_first_notification")
        if start is not None and end < start:
            start = end = None
            src = "notification"
            start, end = first_note, last_note
            flags.append("text_end_before_first_notification")
    elif end is None:
        src = "text+notification"
        end = last_note
        flags.append("end_from_last_notification")
        if end is not None and start is not None and end < start:
            end = None
            flags.append("end_unknown")
    else:
        src = "text"
        if tt.kind == "start_only":
            flags.append("end_is_latest_time_in_text")
    if start is not None and last_note is not None and start > last_note:
        flags.append("start_after_last_notification")
    if end is not None and last_note is not None and end > last_note + TEXT_TOLERANCE:
        flags.append("end_after_last_notification")
    if start is not None and end is not None and end - start > timedelta(days=7):
        flags.append("duration_gt_7d")
    return start, end, src, flags
