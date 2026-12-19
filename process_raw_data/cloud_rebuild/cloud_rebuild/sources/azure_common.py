"""Shared helpers for the Azure sources.

- ``REGIONS`` / ``find_regions``: gazetteer of Azure region display names -> region codes.
- ``parse_history_html``: incident blocks of the Azure status history page (both layouts).
- ``parse_impact_times``: start/end from the impact sentence ("Between 03:30 and 15:20 UTC on
  19 Apr 2019", ...).
- ``split_title``: tracking ID and status suffix out of a history title.
"""

from __future__ import annotations

import copy
import datetime as dt
import re
from dataclasses import dataclass, field

import lxml.html

# ---------------------------------------------------------------------------------------------
# Region gazetteer
# ---------------------------------------------------------------------------------------------

# code -> display name (as on the Azure status pages / Azure docs)
REGION_NAMES = {
    # Americas
    "eastus": "East US", "eastus2": "East US 2", "centralus": "Central US",
    "northcentralus": "North Central US", "southcentralus": "South Central US",
    "westcentralus": "West Central US", "westus": "West US", "westus2": "West US 2", "westus3": "West US 3",
    "canadacentral": "Canada Central", "canadaeast": "Canada East",
    "brazilsouth": "Brazil South", "brazilsoutheast": "Brazil Southeast",
    "mexicocentral": "Mexico Central", "chilecentral": "Chile Central",
    "eastus2euap": "East US 2 EUAP", "centraluseuap": "Central US EUAP",
    # Europe
    "northeurope": "North Europe", "westeurope": "West Europe",
    "uksouth": "UK South", "ukwest": "UK West",
    "francecentral": "France Central", "francesouth": "France South",
    "germanywestcentral": "Germany West Central", "germanynorth": "Germany North",
    "germanycentral": "Germany Central", "germanynortheast": "Germany Northeast",
    "switzerlandnorth": "Switzerland North", "switzerlandwest": "Switzerland West",
    "norwayeast": "Norway East", "norwaywest": "Norway West",
    "swedencentral": "Sweden Central", "swedensouth": "Sweden South",
    "polandcentral": "Poland Central", "italynorth": "Italy North", "spaincentral": "Spain Central",
    "austriaeast": "Austria East", "belgiumcentral": "Belgium Central", "denmarkeast": "Denmark East",
    "finlandcentral": "Finland Central", "greececentral": "Greece Central",
    # Asia Pacific
    "eastasia": "East Asia", "southeastasia": "Southeast Asia",
    "australiaeast": "Australia East", "australiasoutheast": "Australia Southeast",
    "australiacentral": "Australia Central", "australiacentral2": "Australia Central 2",
    "japaneast": "Japan East", "japanwest": "Japan West",
    "koreacentral": "Korea Central", "koreasouth": "Korea South",
    "centralindia": "Central India", "southindia": "South India", "westindia": "West India",
    "jioindiawest": "Jio India West", "jioindiacentral": "Jio India Central",
    "newzealandnorth": "New Zealand North", "indonesiacentral": "Indonesia Central",
    "malaysiawest": "Malaysia West", "malaysiasouth": "Malaysia South",
    "taiwannorth": "Taiwan North", "taiwannorthwest": "Taiwan Northwest",
    # Middle East / Africa
    "uaenorth": "UAE North", "uaecentral": "UAE Central", "qatarcentral": "Qatar Central",
    "israelcentral": "Israel Central", "southafricanorth": "South Africa North",
    "southafricawest": "South Africa West", "saudiarabiacentral": "Saudi Arabia Central",
    # Government
    "usgovvirginia": "US Gov Virginia", "usgoviowa": "US Gov Iowa", "usgovarizona": "US Gov Arizona",
    "usgovtexas": "US Gov Texas", "usdodcentral": "US DoD Central", "usdodeast": "US DoD East",
    # China
    "chinaeast": "China East", "chinaeast2": "China East 2", "chinaeast3": "China East 3",
    "chinanorth": "China North", "chinanorth2": "China North 2", "chinanorth3": "China North 3",
}

# Extra spellings seen in titles / text / dashboard headers -> code.
REGION_VARIANTS = {
    "East US2": "eastus2", "EastUS2": "eastus2", "US East 2": "eastus2", "US East": "eastus", "EastUS": "eastus",
    "US Central": "centralus", "US North Central": "northcentralus", "US South Central": "southcentralus",
    "US West Central": "westcentralus", "US West 2": "westus2", "West US2": "westus2", "US West": "westus",
    "US West 3": "westus3", "West US3": "westus3",
    "North Central": "northcentralus", "South Central": "southcentralus",
    "Europe North": "northeurope", "Europe West": "westeurope", "N. Europe": "northeurope", "W. Europe": "westeurope",
    "South East Asia": "southeastasia", "SE Asia": "southeastasia", "Asia Southeast": "southeastasia",
    "Asia East": "eastasia", "Asia Pacific East": "eastasia", "Asia Pacific Southeast": "southeastasia",
    "Japan-East": "japaneast", "Japan-West": "japanwest",
    "Australia South East": "australiasoutheast", "Australia Central2": "australiacentral2",
    "India Central": "centralindia", "India South": "southindia", "India West": "westindia",
    "UK-South": "uksouth", "UK-West": "ukwest", "United Kingdom South": "uksouth", "United Kingdom West": "ukwest",
    "Brazil South East": "brazilsoutheast",
    "US Gov Virgina": "usgovvirginia", "USGov Virginia": "usgovvirginia", "US Government Virginia": "usgovvirginia",
    "USGov Iowa": "usgoviowa", "US Government Iowa": "usgoviowa",
    "USGov Arizona": "usgovarizona", "US Government Arizona": "usgovarizona",
    "USGov Texas": "usgovtexas", "US Government Texas": "usgovtexas",
    "US DoD Central": "usdodcentral", "US DOD Central": "usdodcentral", "DoD Central": "usdodcentral",
    "US DoD East": "usdodeast", "US DOD East": "usdodeast", "DoD East": "usdodeast",
    "China East2": "chinaeast2", "China North2": "chinanorth2", "China East3": "chinaeast3", "China North3": "chinanorth3",
    "Germany West-Central": "germanywestcentral", "Germany Northeast": "germanynortheast",
    "Germany North East": "germanynortheast",
    "Switzerland-North": "switzerlandnorth", "UAE-North": "uaenorth",
}

# Localised dashboard header cells (one German-localised snapshot, 2022-08-31). Exact lookup only.
HEADER_VARIANTS = {
    "Australien, Mitte": "australiacentral", "Australien, Mitte 2": "australiacentral2",
    "Australien, Osten": "australiaeast", "Australien, Südosten": "australiasoutheast",
    "China, Norden": "chinanorth", "China, Norden 2": "chinanorth2", "China, Norden 3": "chinanorth3",
    "China, Osten": "chinaeast", "China, Osten 2": "chinaeast2", "China, Osten 3": "chinaeast3",
    "Indien, Mitte": "centralindia", "Indien, Süden": "southindia", "Indien, Westen": "westindia",
    "Japan Osten": "japaneast", "Japan Westen": "japanwest", "Jio Indien, Mitte": "jioindiacentral",
    "Jio-Region Indien, Westen": "jioindiawest", "Katar, Mitte": "qatarcentral", "Ostasien": "eastasia",
    "Südafrika, Norden": "southafricanorth", "Südafrika, Westen": "southafricawest",
    "Südkorea Mitte": "koreacentral", "Südkorea, Süden": "koreasouth", "Südostasien": "southeastasia",
    "VAE, Mitte": "uaecentral", "VAE, Norden": "uaenorth",
}

# Columns of the dashboard that are not regions (kept as location_raw only).
NON_REGIONAL_RE = re.compile(r"non[- ]?regional|^global$|azure stack", re.I)


def _norm_key(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\u00a0", " ")).strip().lower()


_ALIASES: dict[str, str] = {}
for _code, _name in REGION_NAMES.items():
    _ALIASES[_norm_key(_name)] = _code
for _name, _code in REGION_VARIANTS.items():
    assert _code in REGION_NAMES, _code
    _ALIASES[_norm_key(_name)] = _code

# Longest alias first so "West US 2" wins over "West US", "North Central US" over "Central US".
_alias_alt = "|".join(
    re.escape(a).replace(r"\ ", r"\s+") for a in sorted(_ALIASES, key=len, reverse=True)
)
# Word boundaries; do not match "West US 2" as "West US" followed by " 2" (the longer alias is tried
# first). The negative lookahead stops "East US 2" being read as "East US" + "2" where the digit
# is part of something else, and "China East" inside "China East 2".
_REGION_RE = re.compile(rf"(?<![A-Za-z0-9])({_alias_alt})(?![A-Za-z0-9])", re.I)


_HEADER_ALIASES = {_norm_key(k): v for k, v in HEADER_VARIANTS.items()}


def region_code(name: str) -> str | None:
    """Exact lookup of one region display name (dashboard header cells)."""
    k = _norm_key(name)
    return _ALIASES.get(k) or _HEADER_ALIASES.get(k)


def clean_header(text: str) -> str:
    """Dashboard header text without footnote marks and (Public)/(Sovereign) qualifiers."""
    t = re.sub(r"[*\u2021\u2020\u00a7\u00b9\u00b2\u00b3]", "", text)
    t = re.sub(r"\((?:Public|Sovereign|Preview)\)", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


_DIRS = r"(?:North|South|East|West|Central|Southeast|Northeast|North Central|South Central|West Central)"
# "Australia East/Southeast" -> "Australia East / Australia Southeast"
_SHARED_PREFIX_RE = re.compile(rf"\b([A-Z][A-Za-z]+) ({_DIRS})\s*(?:/|and|&)\s*({_DIRS})\b(?!\s+[A-Z])")
# "West/North Europe", "West and South India" -> "West Europe / North Europe"
_SHARED_SUFFIX_RE = re.compile(rf"\b({_DIRS})\s*(?:/|and|&)\s*({_DIRS}) ([A-Z][A-Za-z]+(?: \d)?)\b")


def _expand_shared(text: str) -> str:
    def pre(m):
        a, b = f"{m.group(1)} {m.group(2)}", f"{m.group(1)} {m.group(3)}"
        return f"{a} / {b}" if region_code(a) and region_code(b) else m.group(0)

    def suf(m):
        a, b = f"{m.group(1)} {m.group(3)}", f"{m.group(2)} {m.group(3)}"
        return f"{a} / {b}" if region_code(a) and region_code(b) else m.group(0)

    return _SHARED_SUFFIX_RE.sub(suf, _SHARED_PREFIX_RE.sub(pre, text))


def find_regions(text: str) -> list[tuple[str, str]]:
    """All region mentions in ``text`` as (code, matched text), in order of first appearance.

    Shared-word lists are expanded first ("Australia East/Southeast", "West/North Europe",
    "West and South India") when both expanded names are regions.
    """
    out: list[tuple[str, str]] = []
    seen = set()
    for m in _REGION_RE.finditer(_expand_shared(text or "")):
        code = _ALIASES[_norm_key(m.group(1))]
        if code not in seen:
            seen.add(code)
            out.append((code, re.sub(r"\s+", " ", m.group(1))))
    return out


# Explicit scope wording (title / impact summary only).
GLOBAL_RE = re.compile(
    r"\b(?:worldwide|globally|global\s+(?:outage|impact|issue|incident)|across\s+all\s+(?:azure\s+)?regions"
    r"|in\s+all\s+(?:azure\s+)?regions|all\s+azure\s+regions)\b",
    re.I,
)
MULTI_RE = re.compile(
    r"\b(?:multiple|several|various|numerous)\s+(?:azure\s+)?(?:regions|geographies)\b|\bmulti[- ]region(?:al)?\b", re.I
)


def scope_words(text: str) -> str | None:
    if GLOBAL_RE.search(text or ""):
        return "global"
    if MULTI_RE.search(text or ""):
        return "multi_region"
    return None


# ---------------------------------------------------------------------------------------------
# Titles
# ---------------------------------------------------------------------------------------------

TRACKING_RE = re.compile(r"\(?\s*Tracking\s*ID\s*[:#]?\s*([A-Z0-9][A-Z0-9_]{2,4}-[A-Z0-9_]{2,4})\s*\)?", re.I)
_STATUS_SUFFIX_RE = re.compile(
    r"\s*[-\u2013\u2014|]\s*(?:Mitigated|Resolved|Investigating|Active|Monitoring|Update|Updated|Final"
    r"|Mitigation in progress|Recovered|Recovery)\s*$",
    re.I,
)
_PREFIX_RE = re.compile(
    r"^\s*(?:(?:Final|Preliminary)\s+)?(?:RCA|PIR|Post[- ]Incident Review(?:\s*\(PIR\))?|Root Cause Analysis)"
    r"\s*(?:\(PIR\))?\s*[-\u2013\u2014:|]\s*",
    re.I,
)


def split_title(title: str) -> tuple[str, str]:
    """(title without tracking ID, tracking ID or "")."""
    t = re.sub(r"\s+", " ", (title or "").replace("\u00a0", " ")).strip()
    m = TRACKING_RE.search(t)
    tid = ""
    if m:
        tid = m.group(1).upper()
        t = re.sub(r"\s+", " ", t[: m.start()] + " " + t[m.end():]).strip()
        t = re.sub(r"\s*[-\u2013\u2014]\s*$", "", t).strip()
        t = re.sub(r"\s+([-\u2013\u2014])\s+[-\u2013\u2014]\s+", r" \1 ", t)
    return t, tid


def title_key(title: str) -> str:
    """Normalised title for matching versions of the same post (RCA/PIR prefix, status suffix dropped)."""
    t, _ = split_title(title)
    prev = None
    while prev != t:
        prev = t
        t = _PREFIX_RE.sub("", t)
        t = _STATUS_SUFFIX_RE.sub("", t)
    t = t.lower().replace("\u2013", "-").replace("\u2014", "-")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


# ---------------------------------------------------------------------------------------------
# HTML -> text, history page blocks
# ---------------------------------------------------------------------------------------------

_BLOCK_TAGS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "tr", "table"}


def html_to_text(el) -> str:
    """Plain text of an lxml element, paragraphs separated by newlines."""
    parts: list[str] = []

    def walk(e):
        if not isinstance(e.tag, str):  # comments
            if e.tail:
                parts.append(e.tail)
            return
        block = e.tag in _BLOCK_TAGS
        if block:
            parts.append("\n")
        if e.tag == "li":
            parts.append("- ")
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c)
        if block:
            parts.append("\n")
        if e.tail:
            parts.append(e.tail)

    walk(el)
    s = "".join(parts).replace("\u00a0", " ").replace("\r", "")
    s = re.sub(r"[ \t\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], 1)}
_MON_ABBR = {k[:3]: v for k, v in MONTHS.items()}
_MON_ABBR["sept"] = 9


def month_number(s: str) -> int | None:
    s = s.lower().rstrip(".")
    return MONTHS.get(s) or _MON_ABBR.get(s[:4] if s.startswith("sept") else s[:3])


@dataclass
class HistoryItem:
    post_date: dt.date | None       # date shown next to the post
    title: str                      # title without tracking ID
    title_raw: str
    tracking_id: str
    text: str                       # plain text of the body
    layout: str                     # old | new
    date_flags: list[str] = field(default_factory=list)


_MONTH_YEAR_RE = re.compile(r"^\s*([A-Za-z]+)\s+(\d{4})\s*$")


def _cls(e) -> str:
    return " " + (e.get("class") or "") + " "


def _old_block(div, cur_month: tuple[int, int] | None, day_text: str | None) -> HistoryItem:
    h3 = div.find(".//h3")
    title_raw = re.sub(r"\s+", " ", h3.text_content()).strip() if h3 is not None else ""
    title, tid = split_title(title_raw)
    if h3 is not None:
        # body text without the title (work on a copy: the caller is iterating the tree)
        div = copy.deepcopy(div)
        div.find(".//h3").drop_tree()
    text = html_to_text(div)
    flags = []
    date = None
    if day_text:
        m = re.match(r"\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*$", day_text)
        if m:
            mon, day = int(m.group(1)), int(m.group(2))
            year = int(m.group(3)) if m.group(3) else None
            if year is None and cur_month:
                year = cur_month[1]
                # the month header groups posts by month; the day label must agree
                if cur_month[0] != mon:
                    flags.append("post_month_mismatch")
            if year:
                try:
                    date = dt.date(year, mon, day)
                except ValueError:
                    flags.append("bad_post_date")
    return HistoryItem(date, title, title_raw, tid, text, "old", flags)


def _new_block(div) -> HistoryItem:
    t = div.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " incident-history-title ")]')
    title_raw = re.sub(r"\s+", " ", t[0].text_content()).strip() if t else ""
    title, tid = split_title(title_raw)
    k = div.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " incident-history-tracking-id ")]')
    if k:
        m = TRACKING_RE.search(k[0].text_content())
        if m:
            tid = m.group(1).upper()
    date = None
    flags = []
    h = div.xpath('.//span[contains(@class, "hide-text")]')
    if h:
        m = re.match(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*$", h[0].text_content())
        if m:
            try:
                date = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
            except ValueError:
                flags.append("bad_post_date")
    body = div.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " card-body ")]')
    if not body:
        body = div.xpath('.//*[contains(concat(" ", normalize-space(@class), " "), " incident-history-collapse ")]')
    text = html_to_text(body[0]) if body else ""
    return HistoryItem(date, title, title_raw, tid, text, "new", flags)


def parse_history_html(html: str | bytes) -> list[HistoryItem]:
    """All incident posts of a history page (or a fragment holding one or more posts)."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    if not html.strip():
        return []
    root = lxml.html.fromstring(html)
    container = root.xpath('//*[@id="history-results-container"]')
    scope = container[0] if container else root
    items: list[HistoryItem] = []
    cur_month = None
    last_day = None
    for e in list(scope.iter()):
        if not isinstance(e.tag, str):
            continue
        c = _cls(e)
        if e.tag == "h2":
            m = _MONTH_YEAR_RE.match(e.text_content())
            if m and month_number(m.group(1)):
                cur_month = (month_number(m.group(1)), int(m.group(2)))
        if " small-1 " in c and e.tag == "div":
            last_day = e.text_content().strip()
        elif " small-11 " in c and e.tag == "div" and e.find(".//h3") is not None:
            items.append(_old_block(e, cur_month, last_day))
            last_day = None
        elif " incident-history-item " in c:
            items.append(_new_block(e))
    return items


# ---------------------------------------------------------------------------------------------
# Impact time sentences
# ---------------------------------------------------------------------------------------------

_MON = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?"
        r"|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
_ORD = r"(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s*(?P<{p}y>(?:19|20)\d{{2}}))?"

_DATE_PAT = (
    r"(?:(?:on|of)\s+)?(?:(?:the\s+)?(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,?\s+)?(?:the\s+)?"
    r"(?:(?P<{p}d1>\d{{1,2}}){ord}(?:\s+of)?[\s-]+(?P<{p}m1>{mon})" + _YEAR.replace("{p}y", "{p}y1") +
    r"|(?P<{p}m2>{mon})\s+(?P<{p}d2>\d{{1,2}}){ord}" + _YEAR.replace("{p}y", "{p}y2") +
    r"|(?P<{p}nm>\d{{1,2}})/(?P<{p}nd>\d{{1,2}})/(?P<{p}ny>(?:19|20)\d{{2}}))"
)

_TZ = (r"(?P<{p}tz>UTC|GMT|PST|PDT|EST|EDT|CET|CEST|CST|BST|IST|JST|KST|AEST|AEDT)?"
       r"(?:\s*\(\s*(?:UTC|GMT)\s*(?P<{p}off>[+-]\s*\d{{1,2}}(?::?\d{{2}})?)\s*\))?")

_TIME = (r"(?P<{p}h>\d{{1,2}})[:.](?P<{p}mi>[0-5]\d)(?:\s*(?P<{p}ap>[AaPp]\.?[Mm]\.?))?"
         r"(?:\s*\((?P<{p}apx>approx\.?|approximately)\))?")


def _point(p: str) -> str:
    """Regex for 'HH:MM [TZ] [on DATE]' or 'DATE [at] HH:MM [TZ]' with group prefix p."""
    date = _DATE_PAT.format(p=p, mon=_MON, ord=_ORD)
    date_b = _DATE_PAT.format(p=p + "b", mon=_MON, ord=_ORD)
    return (
        rf"(?:(?:as\s+early\s+as|as\s+late\s+as|approximately|approx\.?|around|about|roughly|circa|~)\s*)?"
        rf"(?:at\s+)?"
        rf"(?:{date_b}\s*,?\s*(?:at\s+)?)?"
        rf"{_TIME.format(p=p)}\s*{_TZ.format(p=p)}(?:\s*\((?:China|Pacific|Eastern|Central European) (?:Standard|Daylight) Time\))?"
        rf"(?:\s*,?\s*{date}|\s+on(?=\s+(?:and|to|until)\b))?"
    )


_P1 = _point("a")
_P2 = _point("b")
_RANGE_RE = re.compile(
    rf"\b(?P<kw>[Bb]etween|[Ff]rom|[Ss]tarting\s+(?:at|from)|[Bb]eginning\s+at|[Ss]tart\s+time:?)\s+{_P1}\s*,?\s*"
    rf"(?:and|to|until|till|through|-|\u2013|(?:mitigation|end)\s+time:?)\s+{_P2}", re.S
)
_BARE_RANGE_RE = re.compile(
    rf"{_P1}\s*,?\s*(?:and|to|until|till|through|-|\u2013)\s+{_P2}", re.S
)
_START_RE = re.compile(
    rf"\b(?P<kw>[Ss]tarting\s+(?:at|from|on)|[Bb]eginning\s+(?:at|on)|[Ss]ince|[Ss]tarting|[Aa]t|[Oo]n)\s+{_P1}",
    re.S,
)

TZ_OFFSETS = {"UTC": 0, "GMT": 0, "PST": -8, "PDT": -7, "EST": -5, "EDT": -4, "CET": 1, "CEST": 2}


@dataclass
class ImpactTimes:
    start: dt.datetime | None
    end: dt.datetime | None
    flags: list[str]
    matched: str


def _date_from(m: re.Match, p: str) -> tuple[int | None, int | None, int | None]:
    g = m.groupdict()
    for d, mo, y in ((p + "d1", p + "m1", p + "y1"), (p + "d2", p + "m2", p + "y2")):
        if g.get(d) and g.get(mo):
            return int(g[d]), month_number(g[mo]), int(g[y]) if g.get(y) else None
    if g.get(p + "nd"):
        # numeric dates on the Azure pages are MM/DD/YYYY
        return int(g[p + "nd"]), int(g[p + "nm"]), int(g[p + "ny"])
    return None, None, None


def _point_parts(m: re.Match, p: str):
    g = m.groupdict()
    h, mi = int(g[p + "h"]), int(g[p + "mi"])
    ap = (g.get(p + "ap") or "").lower().replace(".", "")
    if ap:
        if h == 12:
            h = 0
        if ap.startswith("p"):
            h += 12
    d = _date_from(m, p)
    if d[0] is None:
        d = _date_from(m, p + "b")
    tz = g.get(p + "tz")
    off = g.get(p + "off")
    return h, mi, d, tz, off


def _offset_hours(tz: str | None, off: str | None) -> tuple[float | None, list[str]]:
    if off:
        o = off.replace(" ", "")
        sign = -1 if o[0] == "-" else 1
        o = o[1:]
        if ":" in o:
            hh, mm = o.split(":")
        elif len(o) > 2:
            hh, mm = o[:-2], o[-2:]
        else:
            hh, mm = o, "0"
        return sign * (int(hh) + int(mm) / 60), []
    if tz is None:
        return None, []
    if tz in TZ_OFFSETS:
        return TZ_OFFSETS[tz], []
    return None, [f"ambiguous_tz_{tz}"]


def _infer_year(day: int, mon: int, ref: dt.date) -> tuple[int, list[str]]:
    """Year for a date written without one: the year of the post, or the previous year if that would
    put the date more than 31 days after the post (posts in January about late December)."""
    y = ref.year
    try:
        cand = dt.date(y, mon, day)
    except ValueError:
        return y, ["bad_date"]
    if (cand - ref).days > 31:
        y -= 1
    return y, ["year_from_post"]


def parse_impact_times(text: str, ref_date: dt.date | None, context: str | None = None) -> ImpactTimes:
    """Start/end of the impact window from the first impact-time sentence in ``text``.

    ``ref_date`` (date of the post) supplies a missing date/year. ``context`` (the whole post) is
    only used to decide what "CST" means. Returns flags for anything that was
    inferred; leaves start/end None when they cannot be determined.
    """
    text = (text or "").replace("\u00a0", " ")
    flags: list[str] = []
    rm = _RANGE_RE.search(text)
    sm = _START_RE.search(text)
    # A start-only phrase that occurs before the first range wins (e.g. "At 14:20 UTC on 27 Nov ...")
    use_range = rm is not None and (sm is None or rm.start() <= sm.start() or not _has_tz(sm, "a"))
    if rm is None and sm is None:
        return ImpactTimes(None, None, ["no_time_in_text"], "")
    if use_range:
        m = rm
        pa = _point_parts(m, "a")
        pb = _point_parts(m, "b")
    else:
        m = sm
        pa = _point_parts(m, "a")
        pb = None
        if not _has_tz(sm, "a") and pa[2][0] is None:
            return ImpactTimes(None, None, ["no_time_in_text"], "")
    matched = m.group(0)
    if use_range:
        # "between A and B, and again between C and D": impact window spans A..D
        again = re.match(r"[^.\n]{0,40}?\bagain\b[^.\n]{0,20}?(?=\b(?:[Bb]etween|[Ff]rom)\b)", text[m.end():])
        m2 = _RANGE_RE.match(text, m.end() + again.end()) if again else None
        if m2 is None:
            # "Between 02:45 to 3:28 UTC and 11:53 to 13:30 UTC on April 26, 2018"
            cont = re.match(r"\s*,?\s*and\s+(?:again\s+)?(?:(?:between|from)\s+)?", text[m.end():], re.I)
            m2 = _BARE_RANGE_RE.match(text, m.end() + cont.end()) if cont else None
        if m2 is not None:
            if True:
                p2b = _point_parts(m2, "b")
                if pa[2][0] is None:
                    # the first window's date (written after its end time) dates its start;
                    # if the first window has no date at all, the shared date at the end does
                    pa = pa[:2] + ((pb[2] if pb[2][0] is not None else p2b[2]),) + pa[3:]
                    if pa[3] is None and pa[4] is None:
                        pa = pa[:3] + (pb[3:] if (pb[3] or pb[4]) else p2b[3:])
                pb = p2b
                matched = text[m.start():m2.end()]
                flags.append("multiple_windows")
    if re.search(r"approx|around|about|roughly|circa|~|as early as|as late as", matched, re.I):
        flags.append("approximate")
    # Time zone: each point may carry its own; a single zone written once applies to both.
    tz_a, off_a = pa[3], pa[4]
    tz_b, off_b = (pb[3], pb[4]) if pb else (None, None)
    if tz_a is None and off_a is None:
        tz_a, off_a = tz_b, off_b
    if pb and tz_b is None and off_b is None:
        tz_b, off_b = tz_a, off_a
    # CST is ambiguous (US Central / China); it means UTC+8 only when the post says so.
    cst8 = bool(re.search(r"\bCST\s*\(\s*(?:UTC|GMT)\s*\+\s*0?8(?::?00)?\s*\)|China Standard Time", context or text))
    if cst8:
        if tz_a == "CST" and not off_a:
            off_a = "+8"
        if tz_b == "CST" and not off_b:
            off_b = "+8"
    oa, fa = _offset_hours(tz_a, off_a)
    flags += fa
    ob = None
    if pb:
        ob, fb = _offset_hours(tz_b, off_b)
        flags += [f for f in fb if f not in flags]
    if oa is None or (pb and ob is None):
        if not fa:
            flags.append("no_timezone")
        return ImpactTimes(None, None, flags, matched)
    # Dates: a date written once (usually after the end time) applies to both points.
    da, db = pa[2], (pb[2] if pb else (None, None, None))
    if da[0] is None and db[0] is not None:
        da = db
        shared_date = True
    else:
        shared_date = False
    if pb and db[0] is None:
        db = da
        shared_date = True
    if da[0] is None:
        if ref_date is None:
            return ImpactTimes(None, None, flags + ["no_date"], matched)
        da = (ref_date.day, ref_date.month, ref_date.year)
        db = da if pb else db
        flags.append("date_from_post")
    # Years
    def fix_year(d, other):
        day, mon, y = d
        if y is None and other is not None and other[2] is not None:
            y = other[2]
            # "between 23:00 on 31 Dec and 01:00 UTC on 01 Jan 2019"
            if other[1] is not None and mon > other[1]:
                y -= 1
            return (day, mon, y), []
        if y is None:
            if ref_date is None:
                return (day, mon, None), ["no_year"]
            y, f = _infer_year(day, mon, ref_date)
            return (day, mon, y), f
        return d, []
    da2, f1 = fix_year(da, db if pb else None)
    db2, f2 = fix_year(db, da2) if pb else (None, [])
    for f in f1 + f2:
        if f not in flags:
            flags.append(f)
    if da2[2] is None or (pb and db2[2] is None):
        return ImpactTimes(None, None, flags, matched)
    try:
        start = dt.datetime(da2[2], da2[1], da2[0], pa[0], pa[1], tzinfo=dt.timezone.utc) - dt.timedelta(hours=oa)
        end = None
        if pb:
            end = dt.datetime(db2[2], db2[1], db2[0], pb[0], pb[1], tzinfo=dt.timezone.utc) - dt.timedelta(hours=ob)
    except ValueError:
        return ImpactTimes(None, None, flags + ["bad_date"], matched)
    if end is not None and end < start:
        if shared_date and (start - end) < dt.timedelta(hours=24):
            # One date for both times and the end clock time is earlier: the window crosses midnight.
            # The date is written after the end time, so it is the end date.
            start = start - dt.timedelta(days=1)
            flags.append("crosses_midnight")
        else:
            flags.append("end_before_start")
            end = None
    if not pb:
        flags.append("no_end_in_text")
    if oa != 0 or (ob not in (None, 0)):
        flags.append("converted_tz")
    return ImpactTimes(start, end, flags, matched)


def _has_tz(m: re.Match, p: str) -> bool:
    g = m.groupdict()
    return bool(g.get(p + "tz") or g.get(p + "off"))


def impact_summary(text: str) -> str:
    """The impact paragraph of a post ("Summary of impact:" / "What happened?"), else the first paragraph."""
    t = text or ""
    m = re.search(r"(Summary of impact|What happened\??|Impact Statement|Summary)\s*:?", t, re.I)
    if m:
        rest = t[m.end():]
        # until the next section heading
        n = re.search(
            r"\n(?:[A-Z][A-Za-z ,'/&-]{2,60}\??\s*:|What went wrong|How did we respond|What happens next|"
            r"How are we making|Preliminary root cause|Root cause|Mitigation|Next steps|Workaround)",
            rest,
        )
        return rest[: n.start()].strip() if n else rest.strip()
    return t.split("\n", 1)[0]


# ---------------------------------------------------------------------------------------------
# One history/PIR post -> schema fields
# ---------------------------------------------------------------------------------------------

# Geography words that are kept in location_raw but do not map to a region code.
_GEO_RE = re.compile(
    r"\b(?:Azure\s+(?:China|Government|Germany|US\s+Government)|US\s+Gov(?:ernment)?\s+regions?|"
    r"North\s+America|South\s+America|Europe|Asia(?:\s+Pacific)?|Americas|Australia|Japan|India|Brazil|Canada|"
    r"United\s+Kingdom|UK|France|Germany|Korea|China|Switzerland|Norway|Sweden|UAE|South\s+Africa)\b"
)


def location_fields(title: str, summary: str, other_titles: list[str] = ()) -> dict:
    """regions / location_raw / location_source / scope for a post.

    Regions come from the gazetteer matched against the (final) title first, else the impact
    summary, else earlier titles of the same post. scope: explicit wording (title, then summary)
    wins; else multi_region if >1 region; regional if exactly one region named in a title;
    otherwise unspecified (one region mentioned in the text does not say the impact was limited to it).
    """
    t_regions = find_regions(title)
    if t_regions:
        regs, src = t_regions, "title"
    else:
        regs, src = find_regions(summary), "text"
        if not regs:
            for ot in other_titles:
                regs = find_regions(ot)
                if regs:
                    src = "title"
                    break
    if regs:
        raw = "; ".join(r for _, r in regs)
    else:
        src = "none"
        geo = list(dict.fromkeys(m.group(0) for m in _GEO_RE.finditer(title)))
        raw = "; ".join(geo)
    scope = scope_words(title) or scope_words(summary)
    if scope is None:
        scope = ("multi_region" if len(regs) > 1 else
                 "regional" if len(regs) == 1 and src == "title" else "unspecified")
    return {
        "regions": ";".join(c for c, _ in regs),
        "location_raw": raw,
        "location_source": src,
        "scope": scope,
    }


def time_fields(text: str, post_date: dt.date | None) -> dict:
    """start/end (UTC) from the impact summary, else the whole text (flagged)."""
    summary = impact_summary(text)
    it = parse_impact_times(summary, post_date, text)
    flags = list(it.flags)
    if it.start is None and "no_time_in_text" in it.flags and summary != text:
        it2 = parse_impact_times(text, post_date, text)
        if it2.start is not None:
            it = it2
            flags = ["time_outside_summary"] + list(it2.flags)
    if it.start is not None and it.end is not None:
        # a later window in the summary that starts when the first one ends continues it
        # ("Between 11:45 and 13:58 UTC on 30 July ... From 13:58 to 19:43 UTC, a smaller set ...")
        pos = summary.find(it.matched) + len(it.matched) if it.matched in summary else None
        while pos is not None:
            m = _RANGE_RE.search(summary, pos)
            if not m:
                break
            nxt = parse_impact_times(summary[m.start():], it.end.date(), text)
            pos = m.end()
            if nxt.start == it.end and nxt.end is not None and nxt.end > it.end:
                it = ImpactTimes(it.start, nxt.end, it.flags, it.matched)
                flags.append("extended_window")
    if it.start is None:
        src = "none"
    else:
        src = "text"
    return {
        "start_time": it.start,
        "end_time": it.end,
        "time_source": src,
        "time_flags": ";".join(dict.fromkeys(flags)),
        "time_text": it.matched,
    }
