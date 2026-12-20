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
from zoneinfo import ZoneInfo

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


# Text around a region code that does not state impact there.
_URL_RE = re.compile(r"https?://\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|cn|aws)\b\S*", re.I)
_CAUSE_RE = re.compile(r"\b(?:due to|caused by|because of|triggered by|related to|affected by)\b", re.I)
_WORKAROUND_RE = re.compile(
    r"\b(?:workaround|alternate|alternative|instead|try|such as|redirect\w*|other (?:AWS )?regions)\b", re.I)
_TENTATIVE_RE = re.compile(
    r"\b(?:[Pp]otential\w*|[Pp]ossibl\w*|might|could|may (?:be|experience|see|impact|affect|continue|observe)|[Ee]xpect\w*)\b")


def impact_sentences(text: str) -> list[str]:
    """Sentences that can state where the impact was: URLs/hostnames removed, causal clauses
    cut ('... due to the ACM issue in US-EAST-1'), workaround and tentative sentences dropped."""
    out = []
    for s in sentences(_URL_RE.sub(" ", text)):
        s = _CAUSE_RE.split(s)[0]
        if _WORKAROUND_RE.search(s) or _TENTATIVE_RE.search(s):
            continue
        out.append(s)
    return out


def text_regions(text: str) -> list[str]:
    """Region codes named in impact sentences ('... in the US-EAST-1 Region'), sorted, unique."""
    found = set()
    for s in impact_sentences(text):
        found |= {m.lower() for m in TEXT_REGION_RE.findall(s) if m.lower() in REGIONS}
    return sorted(found)


# Explicit statements about the extent of the impact. "all affected regions" is not global.
GLOBAL_RE = re.compile(r"\b(?:all (?:AWS |commercial )?regions|globally|worldwide)\b", re.I)
MULTI_RE = re.compile(r"\b(?:multiple|several|many) (?:AWS )?regions\b", re.I)
_RECOVERY_RE = re.compile(r"\b(?:recover\w*|restored|resolved)\b", re.I)


def text_scope(text: str) -> str:
    """'global' / 'multi_region' when an impact sentence says so, else ''.
    Sentences about recovery ('we observed recovery in all regions') are not scope evidence."""
    scope = ""
    for s in impact_sentences(text):
        if _RECOVERY_RE.search(s):
            continue
        if GLOBAL_RE.search(s):
            return "global"
        if MULTI_RE.search(s):
            scope = "multi_region"
    return scope


INFO_RE = re.compile(r"\b(?:share|sharing|provide|providing)\s+(?:more|additional|further)\s+(?:information|details)\b", re.I)


def final_account(updates: list) -> str:
    """Text of the last update (time, offset, text) that is not only a pointer to more information."""
    for _, _, text in reversed(updates):
        if text and not (INFO_RE.search(text) and len(sentences(text)) <= 3):
            return text
    return updates[-1][2] if updates else ""


INFO_TITLE_RE = re.compile(r"\b(?:further|additional|more) information\b|\bupdate (?:on|regarding)\b|"
                           r"\bpost-event summary\b", re.I)


def is_informational(title: str, updates: list) -> bool:
    """A single-update post without its own impact window that describes an event of an
    earlier day or only points to more information ("Further information regarding DNS resolution": "On October 22, 2019, we
    detected and then mitigated a DDoS ...", posted Oct 24)."""
    if len(updates) != 1:
        return False
    t, off, text = updates[0]
    if any(rx.search(text) for rx in RANGE_RES):
        return False  # states its own impact window: a (retroactive) incident report
    if INFO_RE.search(text) or INFO_TITLE_RE.search(title or ""):
        return True
    m = PAST_EVENT_RE.match(text)
    if m:
        local = (t + timedelta(hours=off)).date()
        year = int(m.group("y")) if m.group("y") else local.year
        try:
            d = date(year, MONTHS[m.group("mon").lower().rstrip(".")], int(m.group("d")))
        except ValueError:
            return False
        if d > local and not m.group("y"):
            d = date(year - 1, d.month, d.day)
        return d < local
    return False


def locate(primary: str, extra: set, final_text: str, raw: str, earlier: list[str] = ()) -> dict:
    """Location fields from the posting key's region (primary), regions from other structured
    fields (extra, e.g. impacted services) and region codes / scope statements in the final
    account of the incident. If the final account names no region, the latest earlier update
    (earlier = texts, oldest first) that names regions in an impact sentence is used for the
    region codes; scope statements are taken from the final account only."""
    txt = set(text_regions(final_text))
    for t in reversed(list(earlier)):
        if txt:
            break
        txt = set(text_regions(t))
    scope = text_scope(final_text)
    regs = sorted({primary} - {""} | extra | txt)
    if primary and set(regs) == {primary}:
        src = "service_id"
    elif primary or extra:
        src = "text" if txt - {primary} - extra else ("feed_field" if extra - {primary} else "service_id")
    else:
        src = "text" if regs else "none"
    if not scope:
        if len(regs) > 1:
            scope = "multi_region"
        elif primary:
            scope = "regional"
        else:
            scope = "unspecified"
    names = [raw] if raw else []
    names += [r.upper() for r in sorted(txt - {primary} - extra)]
    if extra - {primary} and not raw:
        names += sorted(extra - {primary})
    return {"regions": ";".join(regs), "location_raw": ";".join(names), "location_source": src, "scope": scope}


# --------------------------------------------------------------------------- severity / impacts

# AWS status levels. Legend of the old Service Health Dashboard (snapshot
# 20190112T030001/global-status.html, status0..3.gif): 0 "Service is operating normally",
# 1 "Informational message", 2 "Service degradation", 3 "Service disruption". The Health
# Dashboard history uses the same 0-3 codes (and the same values for the 63 events also in
# the old feed). 0 is not an impact level -> "".
SEVERITY = {"1": "informational", "2": "degraded", "3": "outage"}


def severity(level: str) -> str:
    return SEVERITY.get(str(level).strip(), "")


def service_base(service: str) -> str:
    """Service key without its region suffix ('ec2-us-east-1' -> 'ec2', 's3-us-standard' -> 's3')."""
    if service in SERVICE_REGION_ALIASES:
        return service.split("-")[0]
    m = SERVICE_REGION_RE.search(service)
    return service[:m.start()] if m and m.group(1) in REGIONS else service


def impacts(incidents, extra: dict | None = None):
    """Impact rows (incident x service x region) for AWS incidents.

    The posting service key gives (service, region of the key) with evidence service_id
    (region "" for keys without a region); regions added from the text are rows of the
    same service with evidence text. extra[incident_id] = [(service key, severity_raw)]
    adds structured rows (Health Dashboard impacted services, evidence service_id).
    Times, precision and severity are the incident's (AWS gives no per-service times).
    """
    import pandas as pd

    rows = []
    for r in incidents.itertuples(index=False):
        base = dict(provider="aws", incident_id=r.incident_id, source_id=r.incident_id,
                    start_time=r.start_time, end_time=r.end_time,
                    start_precision_min=r.start_precision_min, end_precision_min=r.end_precision_min)
        seen = set()

        def add(service, region, sev_raw, evidence):
            key = (service, region)
            if key in seen:
                return
            seen.add(key)
            rows.append({**base, "service": service, "region": region, "severity_raw": sev_raw,
                         "severity": severity(sev_raw), "evidence": evidence})

        svc, primary = service_base(r.service_id), service_region(r.service_id)
        add(svc, primary, r.severity_raw, "service_id")
        for reg in [x for x in r.regions.split(";") if x and x != primary]:
            add(svc, reg, r.severity_raw, "text")
        for key, sev_raw in (extra or {}).get(r.incident_id, []):
            add(service_base(key), service_region(key), sev_raw or r.severity_raw, "service_id")
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- post-event summaries

PES_LINK_RE = re.compile(r"aws\.amazon\.com/message/([0-9A-Za-z-]+)")
# Official list (https://aws.amazon.com/premiumsupport/technology/pes/, read 2025-12): the PES
# whose event falls in the archive period (2016-11 .. 2025-05), id -> event date.
OFFICIAL_PES = {
    "41926": "2017-02-28", "74876-2": "2018-11-22", "56489": "2019-08-23", "11201": "2020-11-25",
    "17908": "2021-09-02", "12721": "2021-12-07", "061323": "2023-06-13", "073024": "2024-07-30",
}


# Region and service named in each official PES title (service "" = "AWS Service Event").
PES_META = {
    "41926": ("us-east-1", "s3"), "74876-2": ("ap-northeast-2", "ec2"), "56489": ("ap-northeast-1", "ec2"),
    "11201": ("us-east-1", "kinesis"), "17908": ("ap-northeast-1", "directconnect"), "12721": ("us-east-1", ""),
    "061323": ("us-east-1", "lambda"), "073024": ("us-east-1", "kinesis"),
}


# Legacy PES ids posted in the dashboard text whose URL no longer resolves (redirects to the AWS
# homepage) -> the canonical id of the same summary on the official list.
PES_ALIASES = {"74876": "74876-2"}


def review_url(texts) -> tuple[str, list[str]]:
    """review_url from aws.amazon.com/message/<id>/ links in raw texts (HTML or plain).
    Returns (url or "", flags). Several distinct links -> the first, flag several_review_links."""
    ids = list(dict.fromkeys(i for t in texts for i in PES_LINK_RE.findall(t or "")))
    if not ids:
        return "", []
    flags = ["several_review_links"] if len(ids) > 1 else []
    pid = ids[0]
    if pid in PES_ALIASES:
        pid = PES_ALIASES[pid]
        flags.append("review_url_alias_normalised")
    return f"https://aws.amazon.com/message/{pid}/", flags


def pes_id(url: str) -> str:
    m = PES_LINK_RE.search(url or "")
    return m.group(1) if m else ""


def check_pes(urls) -> dict:
    """Which official PES of the archive period are linked by at least one incident (exact ids)."""
    linked = {pes_id(u) for u in urls if u}
    return {"found": sorted(k for k in OFFICIAL_PES if k in linked),
            "missing": [k for k in OFFICIAL_PES if k not in linked],
            "not_official": sorted(x for x in linked if x not in OFFICIAL_PES)}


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


PAST_EVENT_RE = re.compile(
    rf"\s*On\s+(?:[A-Z][a-z]+day,?\s+)?(?P<mon>{_MON})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y>\d{{4}}))?,?\s")
RANGE_RES = [
    re.compile(rf"\b[Bb]etween\s+{_point('a')}\s*,?\s+(?:and|to|until)\s+{_point('b')}"),
    re.compile(rf"\b[Ff]rom\s+{_point('a')}\s*,?\s+(?:to|until|through)\s+{_point('b')}"),
]
POINT_RE = re.compile(_point("a"))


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
    minute_given: bool = True  # False for "9 AM" (precision one hour)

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
    pt.minute_given = g("mi") is not None
    if mon:
        pt.month, pt.day = MONTHS[mon.lower().rstrip(".")], int(day)
        pt.year = int(year) if year else None
    return pt


def _set_meridiem(pt: Point, mer: str) -> Point:
    h = pt.hour % 12 + (12 if mer == "PM" else 0)
    return Point(h, pt.minute, mer, pt.offset, pt.month, pt.day, pt.year, list(pt.flags), pt.minute_given)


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

PACIFIC = ZoneInfo("America/Los_Angeles")


def pacific_valid(offset: float, t: datetime) -> bool:
    """True if the US Pacific offset (-8 PST / -7 PDT) is the one in force at UTC time t."""
    return t.astimezone(PACIFIC).utcoffset() == timedelta(hours=offset)


# A text time this much later than the update that contains it is still taken as the same
# day (AWS update stamps and the times in the text are written by hand).
TEXT_TOLERANCE = timedelta(minutes=15)

SENTENCE_SPLIT = re.compile(r"(?<=[.!?。])\s+|\s+\|\s+|\s+--\s+|\n")

# Clause roles. A range in a sentence that calls it unrelated/separate is not this incident.
UNRELATED_RE = re.compile(r"\b(?:unrelated|separate (?:issue|event|problem))\b", re.I)
RECUR_RE = re.compile(r"\b(?:once again|again|recurr\w*|re-?occurr?\w*)\b", re.I)
# Onset: "Beginning at A", "Starting A", "began at A", "logs from A are not being delivered".
ONSET_PRE_RE = re.compile(
    r"\b(?:beginning|starting|began|begun|started|start)\s+(?:(?:at|on|around|approximately|from|in)\s+)*$", re.I)
# "At 4:33 AM PDT one of 10 datacenters ... saw a failure of utility power": the stated onset of the cause.
CAUSE_ONSET_RE = re.compile(r"\b(?:saw|experienced|suffered|had|lost)\s+(?:a\s+)?(?:failure|loss|outage)\s+of\b", re.I)
FROM_PRE_RE = re.compile(r"\bfrom\s+$", re.I)
FROM_POST_RE = re.compile(r"^\s*,?\s*(?:are|is|were|was|have|has|had)\b", re.I)
NOT_ONSET_RE = re.compile(r"\b(?:recover\w*|improv\w*|mitigat\w*|notif\w*|engaged|communicat\w*|identif\w*|"
                          r"deploy\w*|investigat\w*|rollback|roll\w* back)\b", re.I)
# Cessation: "resolved at B", "ending impact at B", "At B, error rates had returned to normal".
CESS_PRE_RE = re.compile(
    r"\b(?:resolved|mitigated|restored|recovered|ended|ending impact|impact ended|returned to normal(?: levels)?|"
    r"full recovery|fully recovered|completed)\s+(?:(?:at|by|as of|around|approximately|on)\s+)+$"
    r"|\brecovery\b[^,;]*\boccurred\s+at\s+$", re.I)
AT_PRE_RE = re.compile(r"\b(?:by|as of|at)\s+(?:approximately\s+)?$", re.I)
FULL_RE = re.compile(
    r"\b(?:fully recovered|full recovery|fully resolved|fully mitigated|fully restored|returned to normal|"
    r"back to normal|normal levels|operating normally|progressing normally|(?:was|were|been|have|has|had) resolved|"
    r"(?:was|were|been|have|has|had) (?:fully )?mitigated|recovered fully|ended)\b", re.I)
PARTIAL_RE = re.compile(
    r"\b(?:majority|most|some|many|partial\w*|still|remaining|continu\w*|begin\w*|began|started|starting|"
    r"signs? of|improv\w*|initial\w*|subset|small number|percent)\b|%", re.I)
CLAUSE_BREAK = re.compile(r";|,\s+(?:but|and|while)\b|\s+(?:but|and)\s+(?=(?:by|at|as of)\b)", re.I)
FUTURE_RE = re.compile(r"\b(?:expect\w*|ETA|will|estimat\w*|anticipat\w*|should|next update)\b", re.I)


@dataclass
class TextTimes:
    start: datetime | None = None
    end: datetime | None = None
    kind: str = ""                 # range | onset | end_only | ''
    flags: list = field(default_factory=list)
    start_prec: int | None = None  # minutes (1 or 60)
    end_prec: int | None = None


@dataclass
class Evidence:
    ranges: list = field(default_factory=list)     # (start, end, start_prec, end_prec) of this incident's ranges
    onsets: list = field(default_factory=list)
    cessations: list = field(default_factory=list)
    flags: list = field(default_factory=list)


def sentences(text: str) -> list[str]:
    return [s for s in SENTENCE_SPLIT.split(text) if s.strip()]


def _range(m: re.Match, ref: datetime, default_offset: float, flags: list) -> tuple | None:
    a, b = point_from_match(m, "a"), point_from_match(m, "b")
    if a is None or b is None:
        return None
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
        return None
    prec = (_precision(a), _precision(b))
    r = _resolve_range(a, b, ref, off_a, off_b)
    if r is None:
        return None
    # A Pacific abbreviation that is wrong for the date ("PDT" in February) while the
    # update's own zone is right: use the update's zone.
    if (a.offset is not None or b.offset is not None) and off_b in (-8, -7) and not pacific_valid(off_b, r[1]):
        if default_offset != off_b and pacific_valid(default_offset, r[1]):
            r2 = _resolve_range(a, b, ref, default_offset if off_a == off_b else off_a, default_offset)
            if r2 is not None:
                flags.append("zone_corrected")
                return r2 + prec
        flags.append("zone_mismatch")
    return r + prec


def _precision(pt: Point) -> int:
    """Resolution of a written time in minutes: 1 for "9:37 AM", 60 for "9 AM"."""
    return 1 if pt.minute_given else 60


def _resolve_range(a: Point, b: Point, ref: datetime, off_a: float, off_b: float) -> tuple | None:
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
    if end is None:
        return None
    start = _dated(a, end, off_a) if a.has_date else resolve_before(a, end, off_a)
    if start is None:
        return None
    return start, end


def evidence(text: str, ref: datetime, default_offset: float) -> Evidence:
    """Classify the time expressions of one update.

    ranges: 'Between A and B' / 'From A to B', except in sentences calling them unrelated or
    a separate issue (dropped, flag unrelated_range_ignored); 'once again' ranges are kept
    (flag recurrence_envelope). onsets: 'Beginning/Starting/began at A', 'from A are/were ...'.
    cessations: 'resolved/mitigated/restored/ended/ending impact at B' or 'By/At/As of B, ...
    fully recovered / returned to normal / resolved', never in clauses about partial recovery
    (majority, some, still, remaining, began, ...) or expectations (expect, ETA, will, ...).
    """
    ev = Evidence()
    for sent in sentences(text):
        spans = []
        for rx in RANGE_RES:
            for m in rx.finditer(sent):
                spans.append((m.start(), m.end()))
                r = _range(m, ref, default_offset, ev.flags)
                if r is None:
                    continue
                if UNRELATED_RE.search(sent):
                    ev.flags.append("unrelated_range_ignored")
                    continue
                if RECUR_RE.search(sent):
                    ev.flags.append("recurrence_envelope")
                ev.ranges.append(r)
        points = [(m, pt) for m in POINT_RE.finditer(sent)
                  if not any(s <= m.start() < e for s, e in spans) and (pt := point_from_match(m, "a"))]
        for i, (m, pt) in enumerate(points):
            if pt.meridiem not in ("AM", "PM"):
                continue
            # The clause around the time: from the previous clause break (or time) to the next.
            pre = CLAUSE_BREAK.split(sent[(points[i - 1][0].end() if i else 0):m.start()])[-1]
            post = CLAUSE_BREAK.split(sent[m.end():(points[i + 1][0].start() if i + 1 < len(points) else len(sent))],
                                      maxsplit=1)[0]
            off = pt.offset if pt.offset is not None else default_offset
            t = resolve_before(pt, ref, off, TEXT_TOLERANCE)
            if t is not None and pt.offset in (-8, -7) and not pacific_valid(off, t):
                if default_offset != off and pacific_valid(default_offset, t):
                    t = resolve_before(pt, ref, default_offset, TEXT_TOLERANCE)
                    ev.flags.append("zone_corrected")
                else:
                    ev.flags.append("zone_mismatch")
            if t is None:
                continue
            onset = (ONSET_PRE_RE.search(pre) or (FROM_PRE_RE.search(pre) and FROM_POST_RE.search(post))
                     or (AT_PRE_RE.search(pre) and CAUSE_ONSET_RE.search(post))) \
                and not NOT_ONSET_RE.search(pre[-40:])
            ctx = pre + post
            # partial-recovery words anywhere later in the sentence ("..., but some workflows
            # continued to see delays") also disqualify the time as an end of impact
            rest = pre + sent[m.end():]
            cess = (CESS_PRE_RE.search(pre) or (AT_PRE_RE.search(pre) and FULL_RE.search(ctx))) \
                and not PARTIAL_RE.search(rest) and not FUTURE_RE.search(ctx)
            if onset:
                ev.onsets.append((t, _precision(pt)))
            elif cess:
                ev.cessations.append((t, _precision(pt)))
            else:
                continue
            if pt.offset is None:
                ev.flags.append("zone_assumed")
    if len(ev.ranges) > 1:
        ev.flags.append("multiple_ranges")
    return ev


def times_from_updates(updates: list[tuple[datetime, float, str]]) -> TextTimes:
    """Start/end of the incident from its updates (time UTC, zone offset, plain text), oldest first.

    The latest update with a range or an onset gives the start (earliest of its ranges and
    onsets: a labelled main onset is not overridden by a later 'also'/'once again' range)
    and the end (latest of its ranges and stated cessations, and of cessations in later
    updates). Without range/onset, the latest stated cessation gives the end only.
    Partial-recovery milestones never give an end.
    """
    evs = [evidence(text, t, off) for t, off, text in updates]
    flags = [f for ev in evs for f in ev.flags]
    main = next((i for i in range(len(evs) - 1, -1, -1) if evs[i].ranges or evs[i].onsets), None)
    if main is not None:
        ev = evs[main]
        starts = [(s_, ps) for s_, _, ps, _ in ev.ranges] + ev.onsets
        ends = [(e, pe) for _, e, _, pe in ev.ranges] + ev.cessations + [c for later in evs[main + 1:] for c in later.cessations]
        own = [f for f in ev.flags if f not in ("unrelated_range_ignored",)]
        fl = own + [f for f in flags if f == "unrelated_range_ignored"]
        if ev.ranges and ev.onsets and min(ev.onsets)[0] < min(r[0] for r in ev.ranges):
            fl.append("onset_before_range")
        start = min(starts, key=lambda x: (x[0], x[1]))
        end = max(ends, key=lambda x: (x[0], -x[1])) if ends else (None, None)
        return TextTimes(start[0], end[0], "range" if ev.ranges else "onset", list(dict.fromkeys(fl)), start[1], end[1])
    cess = [c for ev in evs for c in ev.cessations]
    if cess:
        last = next(ev for ev in reversed(evs) if ev.cessations)
        end = max(last.cessations, key=lambda x: (x[0], -x[1]))
        return TextTimes(None, end[0], "end_only", list(dict.fromkeys(flags)), None, end[1])
    return TextTimes(flags=list(dict.fromkeys(f for f in flags if f == "unrelated_range_ignored")))


def precision(tt: TextTimes, time_source: str) -> tuple:
    """(start_precision_min, end_precision_min): the written resolution of text times; None
    where the time is a notification fallback (it does not measure the impact)."""
    if time_source == "text":
        return tt.start_prec, tt.end_prec
    if time_source == "text+notification":
        return tt.start_prec, None
    if time_source == "notification+text":
        return None, tt.end_prec
    return None, None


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
            src = "notification"
            start, end = first_note, last_note
            flags.append("text_end_before_first_notification")
    elif end is None:
        src = "text+notification"
        end = last_note
        flags.append("end_not_stated")
        if end is not None and end < start:
            end = None
            flags.append("end_unknown")
    else:
        src = "text"
    if src.startswith("text") and first_note is not None and start > first_note:
        flags.append("start_after_first_notification")
    if end is not None and last_note is not None and end > last_note + TEXT_TOLERANCE:
        flags.append("end_after_last_notification")
    if start is not None and end is not None and end - start > timedelta(days=7):
        flags.append("duration_gt_7d")
    return start, end, src, flags
