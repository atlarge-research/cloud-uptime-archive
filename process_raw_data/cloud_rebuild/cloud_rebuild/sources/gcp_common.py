"""Helpers for the Google Cloud status feed: keys, times, text and locations.

Feed eras (snapshot json-feed.html):
- old (Nov 2017 - 19 Apr 2021): ``number`` is a per-service counter (17018, 21005, ...),
  unique only together with ``service_key``; ``uri`` is ``/incident/<service_key>/<number>``.
- new (20 Apr 2021 - ): ``id`` is a 20-char opaque id, ``uri`` is ``incidents/<id>``,
  ``number`` is a large opaque integer string.
Both eras put one product per record (a multi-product outage is several records).
"""

import ast
import re
from html.parser import HTMLParser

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


# Real HTML tags that may be dropped. Anything else that looks like a tag (`<your_project>`,
# `<instance1,instance2,...>`) is plain text and is kept verbatim, as are lone '<' / '>'.
HTML_TAGS = frozenset("a abbr b blockquote br code div em font h1 h2 h3 h4 h5 h6 hr i img li ol p pre "
                      "small span strong sub sup table tbody td th thead tr u ul".split())
BLOCK_TAGS = frozenset("br div h1 h2 h3 h4 h5 h6 hr li p pre tr".split())


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def _tag(self, tag, verbatim):
        if tag in HTML_TAGS:
            if tag in BLOCK_TAGS:
                self.out.append("\n")
        else:
            self.out.append(verbatim)

    def handle_starttag(self, tag, attrs):
        self._tag(tag, self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self._tag(tag, self.get_starttag_text())

    def handle_endtag(self, tag):
        self._tag(tag, f"</{tag}>")

    def handle_data(self, data):
        self.out.append(data)

    def handle_comment(self, data):
        self.out.append(f"<!--{data}-->")

    def handle_decl(self, decl):
        self.out.append(f"<!{decl}>")

    def unknown_decl(self, data):
        self.out.append(f"<![{data}]>")

    def handle_pi(self, data):
        self.out.append(f"<?{data}>")


def plain_text(text: str) -> str:
    """Text of an update: real HTML tags removed (via html.parser), entities decoded, other
    '<...>' text kept; spaces normalised, line breaks kept."""
    if not text:
        return ""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    if "<" in t or "&" in t:
        p = _Text()
        p.feed(t)
        p.close()
        t = "".join(p.out)
    lines = [WS_RE.sub(" ", ln).strip() for ln in t.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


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


# Text is split into clauses; a region named in a clause counts as impacted only if the clause
# states impact and contains no negation / exclusion / workaround wording. A clause that is only
# a list of regions ('* asia-east2', 'asia-east1, asia-east2,') takes the status of the clause
# before it (lists under 'impacted regions:' headers).
CLAUSE_SPLIT_RE = re.compile(r"(?<!\bi\.e\.)(?<!\be\.g\.)(?<=[.!?])\s+|\n+|;\s*")
NEGATION_RE = re.compile(
    r"(?:\bnot|n't|\bnever)\s+(?:yet\s+)?(?:been\s+|be\s+|being\s+)?(?:impacted|affected|experiencing|seeing|see|observed?)\b"
    r"|\bno\s+(?:impact|issues?|errors?|longer)\b|\bunaffected\b|\bunimpacted\b|\boutside\b|\bother\s+than\b"
    r"|\bexcept\b|\bexcluding\b|\bexcluded\b|\bworkarounds?\b|\binstead\b|\balternative(?:ly)?\b|\bfail\s?over\b"
    r"|\bfailover\b|\bmigrat\w*|\bmove\b|\bmoving\b|\brelocat\w*|\brecommend\w*|\bunless\b", re.I)
IMPACT_RE = re.compile(
    r"impact|affect|issue|problem|error|fail|unavailab|outage|disrupt|degrad|latenc|loss|elevated"
    r"|experienc|unable|not\s+(?:be\s+|being\s+)?able|delay|unreachable|incident|connectivity|slow"
    r"|time\s?outs?|\b5\d\d\b|5xx|congestion|interrupt|investigat|mitigat|resolved|restor|backlog"
    r"|\bdown\b|\bdrops?\b|regions?\s*/\s*zones?|\b(?:locations?|regions?|zones?)\s*:", re.I)
# Clause made only of location-like tokens and separators ('* asia-east2', 'us-central,', 'global').
_LIST_RE = re.compile(r"(?:[\s*\-•,:()]|\band\b|\bglobal\b|\b[a-z]+-[a-z]+\d*(?:-[a-z])?\b)*", re.I)


def clauses(text: str) -> list[str]:
    return [c for c in CLAUSE_SPLIT_RE.split(text or "") if c and c.strip()]


def impacted_clause(clause: str, need_impact: bool = True) -> bool:
    if NEGATION_RE.search(clause):
        return False
    return bool(IMPACT_RE.search(clause)) or not need_impact


def impacted_regions(text: str, need_impact: bool = True) -> tuple[list[str], list[str]]:
    """Regions named in clauses that state impact (see impacted_clause)."""
    regions, raw = set(), []
    prev_ok = False
    for c in clauses(text):
        r, t = text_regions(c)
        is_list = bool(_LIST_RE.fullmatch(c))
        ok = prev_ok if is_list else impacted_clause(c, need_impact)
        if r and ok:
            regions.update(r)
            raw += [x for x in t if x not in raw]
        if not is_list:
            prev_ok = ok
    return sorted(regions), raw


# Explicit global assertions (not the bare word 'global', which is often a product name such
# as 'global load balancer' or the Cloud Logging 'global region').
GLOBAL_ASSERT_RE = re.compile(
    r"\b(?:impacted|affected|affecting|impacting|failing|unavailable|degraded|disrupted|down"
    r"|operations|requests|errors|traffic|users|customers|services|outage)\s+globally\b"
    r"|\bglobally\s+(?:impacted|affected|unavailable|degraded)\b|\bglobal\s+outage\b", re.I)
# A global statement about only part of the impact ('with some APIs impacted globally').
PARTIAL_RE = re.compile(r"\b(?:some|a\s+few|few|certain|subset)\b", re.I)


def global_assertion(title: str, desc: str) -> str:
    """'title' for a 'Global:' title tag, 'text' for an explicit global statement, else ''."""
    if GLOBAL_TITLE_RE.match(title or ""):
        return "title"
    for c in clauses(title) + clauses(desc):
        m = GLOBAL_ASSERT_RE.search(c)
        if m and not NEGATION_RE.search(c) and not PARTIAL_RE.search(c):
            return "text"
    return ""


# GCP multi-region locations named in text ('US multi-region', 'EU multi-regions',
# 'Multi-region/US', 'multi-region: eu'). 'us-central' (old App Engine name) is not mapped.
MULTI_TEXT_RE = re.compile(
    r"\b(?P<a>US|EU|Europe|Asia)\s+multi[- ]?regions?\b"
    r"|\bmulti[- ]?regions?\s*[/:]\s*(?P<b>US|EU|Europe|Asia)\b", re.I)
MULTI_CODES = {"us": "us", "eu": "eu", "europe": "europe", "asia": "asia"}


def text_multi_regions(text: str) -> tuple[list[str], list[str]]:
    codes, raw = set(), []
    for m in MULTI_TEXT_RE.finditer(text or ""):
        codes.add(MULTI_CODES[(m["a"] or m["b"]).lower()])
        if m.group(0) not in raw:
            raw.append(m.group(0))
    return sorted(codes), raw


def impacted_locations(text: str, need_impact: bool = True) -> tuple[list[str], list[str], bool]:
    """impacted_regions plus multi-region names; returns (codes, raw, has_multi)."""
    regions, raw = impacted_regions(text, need_impact)
    multi, mraw = set(), []
    prev_ok = False
    for c in clauses(text):
        mc, mr = text_multi_regions(c)
        ok = impacted_clause(c, need_impact) if not _LIST_RE.fullmatch(c) else prev_ok
        if mc and ok:
            multi.update(mc)
            mraw += [x for x in mr if x not in mraw]
        if not _LIST_RE.fullmatch(c):
            prev_ok = ok
    return sorted(set(regions) | multi), raw + mraw, bool(multi)


def text_location(title: str, desc: str) -> dict:
    """Rule 3: known GCP region codes and multi-regions ('US multi-region' -> us) named in
    text that states impact.

    Title regions are used if there are any (negated title clauses excluded), else regions from
    impact clauses in the updates. Scope: regional (one region) or multi_region (several).
    Global scope is decided separately (``global_assertion``).
    """
    regions, raw, multi = impacted_locations(title, need_impact=False)
    if not regions:
        regions, raw, multi = impacted_locations(desc)
    if regions:
        scope = "multi_region" if multi or len(regions) > 1 else "regional"
        return {"regions": ";".join(regions), "location_raw": "; ".join(raw),
                "scope": scope, "location_source": "text"}
    return {"regions": "", "location_raw": "", "scope": "unspecified", "location_source": "none"}


# --- Impact window stated in the text --------------------------------------------------
# Only incident-level windows with an explicit time zone are parsed:
#   A  labelled pairs "Incident Start: 24 May 2022 18:04" / "Incident End: 25 May 2022 12:19"
#      (zone inline or from the report header "(All Times US/Pacific)"). Several pairs in one
#      update ("Impact Window #1/#2/#3") -> their envelope.
#   B  summary sentences at the start of a line (not in a product bullet):
#      "On Tuesday, 17 July 2018, from 12:17 to 12:49 PDT" (also between .. and ..),
#      "On Tuesday, 19 July 2022 from 06:33 to Wednesday, 20 July 2022 21:20 US/Pacific",
#      "Between Saturday, 01 April 2023 at 03:30 US/Pacific and Monday, 03 April 2023 at 05:30 US/Pacific".
#      Several such sentences in one update -> envelope.
# A (newest update having it) wins over B (newest update having it). B is skipped when it
# continues with another window ("and again from", ", on 02 April ... between"), when the
# end clock time is before the start with one date, and local times that do not exist or are
# ambiguous at a DST change are rejected.

MONTHS = {m: i for i, ms in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
     ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
     ("oct", "october"), ("nov", "november"), ("dec", "december")], 1) for m in ms}
_DATE = (r"\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Z][a-z]+,?\s+\d{4}"
         r"|[A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}")
_ZONE = r"US/\s?Pacific(?:\s+Time)?|Pacific\s+Time|PDT|PST|PT|UTC|GMT"
_WEEKDAY = r"(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,?\s+)?"
_HM = r"\d{1,2}:\d{2}"
_A_RE = {k: re.compile(rf"Incident {k}:\**\s*(?P<date>{_DATE}),?\s*(?:at\s+)?(?P<t>{_HM})"
                       rf"(?:\s*(?P<z>{_ZONE})(?![A-Za-z]))?") for k in ("Start", "End")}
_A_HEADER = re.compile(r"\(All times (?:in )?(?P<z>[^)]*)\)", re.I)
# one date: On <date>, from|between t1 to|and t2 <zone>
_B1_RE = re.compile(rf"On\s+{_WEEKDAY}(?P<d1>{_DATE}),?\s+(?:from|between)\s+(?P<t1>{_HM})"
                    rf"\s*(?:to|and|until|-)\s*(?P<t2>{_HM})\s*(?P<z>{_ZONE})(?![A-Za-z])", re.I)
# two dates: On <d1> from t1 [zone] to <d2> t2 <zone> / Between|From <d1> [at] t1 [zone] and|to <d2> [at] t2 <zone>
_B2_RE = re.compile(
    rf"(?:On\s+{_WEEKDAY}(?P<d1a>{_DATE}),?\s+from\s+(?P<t1a>{_HM})"
    rf"|(?:Between|From)\s+{_WEEKDAY}(?P<d1b>{_DATE}),?\s+(?:at\s+)?(?P<t1b>{_HM}))"
    rf"(?:\s*(?:{_ZONE})(?![A-Za-z]))?\s*,?\s+(?:to|and|until|through)\s+{_WEEKDAY}(?P<d2>{_DATE}),?\s+"
    rf"(?:at\s+)?(?P<t2>{_HM})\s*(?P<z>{_ZONE})(?![A-Za-z])", re.I)
_B_MORE = re.compile(r"\s*(?:time)?\s*,?\s*(?:and\s+)?(?:again\s+)?(?:from|on|between)\b", re.I)
_LINE_LABEL = re.compile(r"[#*\s]*(?:issue summary|summary|description|detailed description of impact)\s*:?[*\s]*", re.I)


def _zone(z: str | None):
    """Zone text -> zone. US/Pacific, Pacific Time, PT -> America/Los_Angeles (DST-aware);
    PDT/PST/UTC/GMT are fixed offsets."""
    from datetime import timedelta, timezone
    if not z:
        return None
    z = re.sub(r"\s+", " ", z).strip().upper()
    if z == "PDT":
        return timezone(timedelta(hours=-7))
    if z == "PST":
        return timezone(timedelta(hours=-8))
    if z in ("UTC", "GMT"):
        return timezone.utc
    if z == "PT" or "PACIFIC" in z:
        return "America/Los_Angeles"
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
    """Local date + HH:MM in zone -> UTC. NaT if unparseable, or nonexistent/ambiguous (DST)."""
    ymd = _date(date)
    if ymd is None or tz is None:
        return pd.NaT
    h, mi = map(int, hhmm.split(":"))
    try:
        naive = pd.Timestamp(year=ymd[0], month=ymd[1], day=ymd[2], hour=h, minute=mi)
        if isinstance(tz, str):
            return naive.tz_localize(tz, ambiguous="raise", nonexistent="raise").tz_convert("UTC")
        return naive.tz_localize(tz).tz_convert("UTC")
    except Exception:  # invalid date, or pandas AmbiguousTimeError / NonExistentTimeError
        return pd.NaT


def _labelled_windows(text: str) -> list[tuple]:
    """Form A: every Incident Start/End pair, in order."""
    header = _A_HEADER.search(text)
    hz = _zone(re.sub(r"(?i)\s*(daylight|standard)?\s*time$", "", header["z"])) if header else None
    starts, ends = list(_A_RE["Start"].finditer(text)), list(_A_RE["End"].finditer(text))
    if not starts or len(starts) != len(ends):
        return []
    out = []
    for a, b in zip(starts, ends):
        if b.start() < a.end():
            return []
        s = _ts(a["date"], a["t"], _zone(a["z"]) or hz)
        e = _ts(b["date"], b["t"], _zone(b["z"]) or hz)
        if pd.isna(s) or pd.isna(e) or e < s:
            return []
        out.append((s, e, f"{a.group(0)} | {b.group(0)}"))
    return out


def _at_line_start(text: str, pos: int) -> bool:
    """True if nothing but an optional section label ('**Summary:**', '## Description')
    precedes pos on its line, i.e. the sentence is not inside a product bullet."""
    prefix = text[text.rfind("\n", 0, pos) + 1:pos].strip()
    return prefix == "" or bool(_LINE_LABEL.fullmatch(prefix))


def _summary_windows(text: str) -> list[tuple]:
    """Form B: summary sentences at the start of a line."""
    out = []
    for m in _B2_RE.finditer(text):
        if not _at_line_start(text, m.start()) or _B_MORE.match(text, m.end()):
            continue
        tz = _zone(m["z"])
        d1, t1 = (m["d1a"], m["t1a"]) if m["d1a"] else (m["d1b"], m["t1b"])
        s, e = _ts(d1, t1, tz), _ts(m["d2"], m["t2"], tz)
        if pd.notna(s) and pd.notna(e) and e >= s:
            out.append((s, e, m.group(0)))
    for m in _B1_RE.finditer(text):
        if not _at_line_start(text, m.start()) or _B_MORE.match(text, m.end()):
            continue
        if tuple(map(int, m["t2"].split(":"))) < tuple(map(int, m["t1"].split(":"))):
            continue
        tz = _zone(m["z"])
        s, e = _ts(m["d1"], m["t1"], tz), _ts(m["d1"], m["t2"], tz)
        if pd.notna(s) and pd.notna(e):
            out.append((s, e, m.group(0)))
    return out


def _envelope(ws: list[tuple], form: str):
    s, e = min(w[0] for w in ws), max(w[1] for w in ws)
    if len({(w[0], w[1]) for w in ws}) > 1:
        form += "_envelope"
    return s, e, form, " || ".join(dict.fromkeys(w[2] for w in ws))


def window_in_text(text: str):
    """(start_utc, end_utc, form, raw) for the incident-level window in one update text, else None."""
    text = text or ""
    ws = _labelled_windows(text)
    if ws:
        return _envelope(ws, "incident_start_end")
    ws = _summary_windows(text)
    if ws:
        return _envelope(ws, "summary_sentence")
    return None


def text_windows(rec: dict) -> tuple[list[tuple], str]:
    """The incident-level windows: labelled Incident Start/End pairs from the newest update that
    has them, otherwise summary sentences from the newest update that has them ([], '' if none)."""
    texts = [plain_text(u.get("text", "")) for u in reversed(updates_of(rec))]
    for t in texts:
        ws = _labelled_windows(t)
        if ws:
            return ws, "incident_start_end"
    for t in texts:
        ws = _summary_windows(t)
        if ws:
            return ws, "summary_sentence"
    return [], ""


def text_window(rec: dict):
    """(start, end, form, raw) envelope of text_windows(rec), else None."""
    ws, form = text_windows(rec)
    return _envelope(ws, form) if ws else None


def largest_gap(intervals: list[tuple]) -> pd.Timedelta:
    """Largest gap between the merged (start, end) intervals (end NaT = start); 0 if none."""
    iv = sorted((s, e if pd.notna(e) else s) for s, e in intervals if pd.notna(s))
    gap, cur_end = pd.Timedelta(0), None
    for s, e in iv:
        if cur_end is not None and s > cur_end:
            gap = max(gap, s - cur_end)
        cur_end = e if cur_end is None else max(cur_end, e)
    return gap


# --- Posts merged by GCP into another incident ------------------------------------------
MERGED_RE = re.compile(r"^\s*This incident is being merged with (?:an existing|another) incident", re.I)
TARGET_RE = re.compile(r"status\.cloud\.google\.com/incidents?/([A-Za-z0-9]{20}|[a-z0-9-]+/\d+)")


def merged_into(rec: dict) -> str | None:
    """Target key if GCP's merge template is the title or the newest update, else None."""
    ups = updates_of(rec)
    for t in [rec.get("external_desc") or ""] + ([ups[-1].get("text", "")] if ups else []):
        if MERGED_RE.match(t):
            for u in [t] + [u.get("text", "") for u in reversed(ups)]:
                m = TARGET_RE.search(u)
                if m:
                    return m.group(1)
    return None



# --- Onset stated in the text: "beginning at|on [weekday,] <date> [at] HH:MM <zone>" ------
_ONSET_RE = re.compile(
    rf"\b(?:beginning|starting)\s+(?:(?:at|on|from)\s+)?{_WEEKDAY}(?P<date>{_DATE}),?\s+(?:at\s+)?(?P<t>{_HM})"
    rf"\s*(?P<z>{_ZONE})(?![A-Za-z])", re.I)


def text_onset(rec: dict):
    """(onset_utc, raw) from the newest update that states 'beginning at/on <date> HH:MM <zone>'
    (first such phrase in that update), else None. Phrases without a date or zone are skipped."""
    for u in reversed(updates_of(rec)):
        t = plain_text(u.get("text", ""))
        for m in _ONSET_RE.finditer(t):
            ts = _ts(m["date"], m["t"], _zone(m["z"]))
            if pd.notna(ts):
                return ts, m.group(0)
    return None


# --- Links to other incidents in the text ---------------------------------------------
LINK_RE = re.compile(r"status\.cloud\.google\.com/incidents?/([A-Za-z0-9]{20}|[a-z0-9-]+/\d+)(?![\w/])")


def linked_incidents(rec: dict) -> list[str]:
    """Incident keys named by status-page URLs in the title or updates (in order, no repeats)."""
    out = []
    for t in [rec.get("external_desc") or ""] + [u.get("text", "") for u in updates_of(rec)]:
        for m in LINK_RE.finditer(t):
            if m.group(1) not in out:
                out.append(m.group(1))
    return out


# --- Post-incident reviews ---------------------------------------------------------------
# A review is an update with a heading line (the whole line, ignoring markdown):
#   full: "Incident Report", "ISSUE SUMMARY"      mini: "Mini Incident Report", "Mini-IR"
_HEADING = r"^[\W_]*(?:#+\s*)?(?:\*\*)?\s*{}(?:\s*\([^)\n]*\)|\s+while\s+[^\n]{{0,60}})?\s*(?:\*\*)?\s*:?\s*(?:\*\*)?\s*$"
REVIEW_FULL_RE = re.compile(_HEADING.format(r"(?:incident\s+report|issue\s+summary)") +
                            r"|^\W*following\s+is\s+the\s+incident\s+report\b", re.I | re.M)
# Old-format reports without a title heading (bigquery/18022): at least 2 of these section
# headings, each on its own line, in one update (old-format records only: new-format mini
# reports use the same section names).
REPORT_SECTIONS = ["summary", "detailed description of impact", "root cause", "remediation and prevention"]
_SECTION_RES = [re.compile(_HEADING.format(re.escape(h).replace(r"\ ", r"\s+")), re.I | re.M) for h in REPORT_SECTIONS]
REVIEW_MINI_RE = re.compile(_HEADING.format(r"mini[\s-]+(?:incident\s+report|ir)") +
                            r"|this is a preliminary incident report", re.I | re.M)
_REVIEW_LINK_BEFORE = re.compile(r"(?:mini\s+)?incident\s+report|mini\s+ir\b", re.I)
_REVIEW_LINK_FUTURE = re.compile(r"may\s+follow|forthcoming|will\s+(?:be\s+)?(?:publish|post|provide)", re.I)


def review_kind(rec: dict) -> str:
    """'full', 'mini' (only a mini/preliminary report) or '' for the incident's updates."""
    kinds = set()
    for u in updates_of(rec):
        t = plain_text(u.get("text", ""))
        mini = bool(REVIEW_MINI_RE.search(t))
        sections = not rec.get("id") and not mini and sum(bool(r.search(t)) for r in _SECTION_RES) >= 2
        if REVIEW_FULL_RE.search(t) or sections:
            kinds.add("full")
        if mini:
            kinds.add("mini")
    return "full" if "full" in kinds else ("mini" if kinds else "")


# Explicit link to an official Google Workspace (G Suite) status-dashboard report:
# 'A (mini|full|detailed) incident report has been posted on the Google Workspace Status Dashboard [1]
#  [1] https://www.google.com/appsstatus/...'. Legacy G Suite links that no longer resolve are
# mapped to the migrated report, checked by hand (see the notes).
_WORKSPACE_PHRASE = re.compile(r"(?P<kind>mini|full|detailed)?\s*incident\s+report\s+has\s+been\s+posted\s+on\s+the\s+"
                               r"(?:google\s+workspace|g\s+suite)\s+status\s+dashboard", re.I)
_WORKSPACE_URL = re.compile(r"https://www\.google\.com/appsstatus[^\s)\]]*")
WORKSPACE_LEGACY = {
    # Aug 19-20 2020 multi-product incident (zall/20008, bigquery/20006): legacy iid link ->
    # the migrated 'Google Cloud Issue Summary, Multiple Products - 2020-08-19' PDF.
    "https://www.google.com/appsstatus#hl=en&v=issue&sid=1&iid=a45de3b26d6c5872f4cfe8e3424d7a82":
        "https://www.google.com/appsstatus/ir/bd9m3vkqwpvkk4j.pdf",
}


def review_link(rec: dict) -> tuple[str, str] | None:
    """(review URL, 'full'|'mini') when an update says the incident report is posted elsewhere:
    another status-page incident ('For a full Incident Report, please refer to <url>', 'The Mini
    Incident Report is available on the <url>') or the Google Workspace status dashboard. A full
    report wins over a mini one."""
    found = None

    def take(url, kind):
        nonlocal found
        if found is None or (kind == "full" and found[1] == "mini"):
            found = (url, kind)

    for u in updates_of(rec):
        t = plain_text(u.get("text", ""))
        for m in LINK_RE.finditer(t):
            start = max(t.rfind(". ", 0, m.start()), t.rfind("\n\n", 0, m.start()), t.rfind(".\n", 0, m.start())) + 1
            before = re.sub(r"\s+", " ", t[start:m.start()])
            if _REVIEW_LINK_BEFORE.search(before) and not _REVIEW_LINK_FUTURE.search(before):
                take(status_url(m.group(1)), "mini" if re.search(r"mini|preliminary", before, re.I) else "full")
        for m in _WORKSPACE_PHRASE.finditer(t):
            um = _WORKSPACE_URL.search(t, m.end(), m.end() + 300)
            if um:
                url = WORKSPACE_LEGACY.get(um.group(0), um.group(0))
                take(url, "mini" if (m["kind"] or "").lower() == "mini" else "full")
    return found


def status_url(key: str) -> str:
    """Status page URL of an incident key (new id or old <service_key>/<number>)."""
    if "/" in key:
        return f"https://status.cloud.google.com/incident/{key}"
    return f"https://status.cloud.google.com/incidents/{key}"


# --- Explicit "same event" links ------------------------------------------------------------
# A status-page link counts as "this post and that incident are the same event" only when the
# sentence before the URL (whitespace collapsed) uses one of these phrasings, or reads
# 'please refer to|check|follow <url> for (the) full|more|additional|further ...'.
REDIRECT_PHRASES = [
    r"linked\s+to\s+(?:a|the)\s+single\s+google\s+incident", r"issue\s+is\s+linked\s+to",
    r"status\s+updates,?\s+please\s+(?:visit|follow|see)", r"view\s+all\s+status\s+updates\s+in",
    r"(?:all|further|future|latest|regular)\s+(?:future\s+)?updates", r"the\s+broader\s+incident",
    r"for\s+further\s+(?:details|information)", r"please\s+see\s+the\s+latest\s+status",
    r"externalized\s+at", r"posting\s+at", r"prior\s+post", r"own\s+thread",
    r"incident\s+report", r"mini\s+ir\b", r"detailed\s+analysis\s+has\s+been\s+written",
    r"by\s+the\s+google\s+incident", r"incident\s+is\s+tracked\s+at", r"incident\s+running\s+for\s+this\s+issue",
    r"information\s+about\s+this\s+incident", r"for\s+further\s+details\s+on\s+this\s+incident",
    r"^please\s+follow$",
]
_REDIRECT_BEFORE = re.compile("|".join(f"(?:{p})" for p in REDIRECT_PHRASES), re.I)
_REFER_BEFORE = re.compile(r"please\s+(?:refer\s+to|check|follow)$", re.I)
_REFER_AFTER = re.compile(r"^[\s\])]*(?:for\s+(?:the\s+)?(?:full|more|additional|further)\b)", re.I)


def redirect_links(rec: dict) -> list[str]:
    """Incident keys this record explicitly points to as the same event (see REDIRECT_PHRASES)."""
    out = []
    for u in updates_of(rec):
        t = plain_text(u.get("text", ""))
        for m in LINK_RE.finditer(t):
            start = max(t.rfind(". ", 0, m.start()), t.rfind("\n\n", 0, m.start()), t.rfind(".\n", 0, m.start())) + 1
            before = re.sub(r"\s+", " ", t[start:m.start()]).strip()
            before = re.sub(r"\[https?://[^\]]*\]\($", "", before)  # 2nd copy of a markdown link
            before = re.sub(r"[\[(:]?\s*(?:https?://)?$", "", before).strip().rstrip(":").strip()
            after = re.sub(r"^[^\s\])]*\]\([^)]*\)", "", t[m.end():m.end() + 200])
            ok = bool(_REDIRECT_BEFORE.search(before)) or (
                bool(_REFER_BEFORE.search(before)) and bool(_REFER_AFTER.match(after)))
            if ok and m.group(1) not in out:
                out.append(m.group(1))
    return out
