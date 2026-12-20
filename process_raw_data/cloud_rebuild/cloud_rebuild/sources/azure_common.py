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
import pandas as pd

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
# "East US metro locations" are edge metros, not the region
_REGION_RE = re.compile(rf"(?<![A-Za-z0-9])({_alias_alt})(?![A-Za-z0-9])(?!\s+metro)", re.I)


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
# status words that Azure appends/prepends to a title while the incident evolves
_STATUS_WORDS = (r"(?:applying|applied|validating|validate|validation|monitoring|investigating|investigation|"
                 r"mitigat\w*|recover\w*|resolved|active|update[ds]?|final|advisory|extended|in\s+progress|"
                 r"in\s+place|fix|potential|majority|partial|some|with|and|signs\s+of|continuing\s+to|to|"
                 r"preliminary\s+rca|rca|statement|alerts?|apply|confirmed|continuing|ongoing)")
_STATUS_SUFFIX_RE = re.compile(rf"\s*[-\u2013\u2014|]\s*(?:{_STATUS_WORDS}[\s.()]*)+$", re.I)
_STATUS_PREFIX_RE = re.compile(rf"^\s*(?:{_STATUS_WORDS}[\s.()]*)+[-\u2013\u2014:|]\s*", re.I)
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
        t = _STATUS_PREFIX_RE.sub("", t)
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
_APX = r"(?:\s*\((?:approx\.?|approximately)\))?"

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
    """Regex for 'HH:MM [TZ] [on DATE]' or 'DATE [at] HH:MM [TZ]' with group prefix p.
    "(approx.)" may follow the time, the zone or the date."""
    date = _DATE_PAT.format(p=p, mon=_MON, ord=_ORD)
    date_b = _DATE_PAT.format(p=p + "b", mon=_MON, ord=_ORD)
    return (
        rf"(?:(?:as\s+early\s+as|as\s+late\s+as|approximately|approx\.?|around|about|roughly|circa|~)\s*)?"
        rf"(?:at\s+)?"
        rf"(?:{date_b}\s*,?\s*(?:at\s+)?)?"
        rf"{_TIME.format(p=p)}\s*{_TZ.format(p=p)}{_APX}"
        rf"(?:\s*\((?:China|Pacific|Eastern|Central European) (?:Standard|Daylight) Time\))?"
        rf"(?:\s*,?\s*{date}{_APX}|\s+on(?=\s+(?:and|to|until)\b))?"
    )


_P1 = _point("a")
_P2 = _point("b")
_SEP = r"(?:and\s+until|and\s+up\s+to|and|to|until|till|through|-|\u2013|(?:mitigation|end)\s+time:?)"
_RANGE_RE = re.compile(
    rf"\b(?P<kw>[Bb]etween|[Ff]rom|[Ss]tarting\s+(?:at|from)|[Bb]eginning\s+at|[Ss]tart\s+time:?)\s+{_P1}\s*,?\s*"
    rf"{_SEP}\s+{_P2}", re.S
)
_BARE_RANGE_RE = re.compile(rf"{_P1}\s*,?\s*{_SEP}\s+{_P2}", re.S)
# start-only phrases; bare "At"/"On" only count when the sentence is about customer impact
_START_RE = re.compile(
    rf"\b(?P<kw>[Ss]tarting\s+(?:at|from|on)|[Bb]eginning\s+(?:at|on)|[Ss]ince|[Ss]tarting"
    rf"|(?:[Cc]ustomer\s+)?[Ii]mpact\s+(?:began|started|start(?:ed)?)\s+(?:at|on|from)?|[Aa]t|[Oo]n)\s+{_P1}",
    re.S,
)
_IMPACT_WORDS = re.compile(
    r"customer|users?\b|impact|experienc|outage|unavailab|unable|fail|error|degrad|latenc|timeout|"
    r"time out|could not|cannot|disrupt|interrupt|issue", re.I)
# end of impact written after a start-only sentence
_END_PHRASE_RE = re.compile(
    rf"\b(?P<kw>fully\s+(?:restored|recovered|mitigated)"
    rf"|full\s+(?:recovery|mitigation)(?:\s+(?:occurred|was\s+not|was\s+achieved|was\s+confirmed|was))?"
    rf"|impact\s+(?:ended|was\s+mitigated|subsided|stopped))\s+(?:at|by|on|until)\s+{_point('a')}",
    re.S | re.I,
)

_END_AT_RE = re.compile(
    rf"\b[Aa]t\s+{_point('a')}\s*,?\s+[^.\n]{{0,100}}?\b(?:reverted\s+to\s+normal|returned\s+to\s+normal|"
    rf"(?:was|were|has\s+been|have\s+been)\s+(?:fully\s+)?(?:mitigated|resolved|recovered)|fully\s+recovered)",
    re.S)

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
    return h, mi, d, g.get(p + "tz"), g.get(p + "off")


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


def _zone_offset(tz: str | None, off: str | None, context: str) -> tuple[float | None, list[str]]:
    """Offset of a written zone; plain CST counts as UTC+8 only when the post defines it so."""
    if tz == "CST" and not off and re.search(
            r"\bCST\s*\(\s*(?:UTC|GMT)\s*\+\s*0?8(?::?00)?\s*\)|China Standard Time", context or ""):
        off = "+8"
    return _offset_hours(tz, off)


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


def _has_tz(m: re.Match, p: str) -> bool:
    g = m.groupdict()
    return bool(g.get(p + "tz") or g.get(p + "off"))


def _sentence(text: str, a: int, b: int) -> str:
    lo = max(text.rfind(".", 0, a), text.rfind("\n", 0, a)) + 1
    ends = [x for x in (text.find(".", b), text.find("\n", b)) if x >= 0]
    return text[lo:min(ends) if ends else len(text)]


def _first_start(text: str):
    """First acceptable start-only match: bare "At"/"On" only in a sentence about impact (so
    "At 08:42 UTC, lightning caused a large swell" is not an impact start)."""
    for m in _START_RE.finditer(text):
        kw = m.group("kw").lower()
        if kw in ("at", "on") and not _IMPACT_WORDS.search(_sentence(text, m.start(), m.end())):
            continue
        return m
    return None


def parse_impact_times(text: str, ref_date: dt.date | None, context: str | None = None) -> ImpactTimes:
    """Start/end of the first impact window in ``text``.

    ``ref_date`` (date of the post) supplies a missing date/year. ``context`` (the whole post) is
    only used to decide what "CST" means. A date written on one endpoint only belongs to that
    endpoint; the other endpoint takes it and, if that would put the end before the start, the
    window crosses midnight (flagged). Missing years are taken from the other endpoint (with a
    Dec -> Jan rollover only) or the post. Returns flags for anything inferred; start/end stay None
    when they cannot be determined.
    """
    text = (text or "").replace("\u00a0", " ")
    flags: list[str] = []
    rm = _RANGE_RE.search(text)
    sm = _first_start(text)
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
        # "..., and again between C and D" / "A to B UTC and also C to D UTC on DATE": window spans A..D
        again = re.match(r"[^.\n]{0,40}?\bagain\b[^.\n]{0,20}?(?=\b(?:[Bb]etween|[Ff]rom)\b)", text[m.end():])
        m2 = _RANGE_RE.match(text, m.end() + again.end()) if again else None
        if m2 is None:
            cont = re.match(r"\s*,?\s*and\s+(?:also\s+|again\s+)?(?:(?:between|from)\s+)?", text[m.end():], re.I)
            m2 = _BARE_RANGE_RE.match(text, m.end() + cont.end()) if cont else None
        if m2 is not None:
            p2b = _point_parts(m2, "b")
            if pa[2][0] is None:
                # the first window's date (written after its end) dates its start; with no date in
                # the first window at all, the shared date written at the end dates it
                d = pb[2] if pb[2][0] is not None else p2b[2]
                pa = pa[:2] + (d,) + pa[3:]
                pb = pb[:2] + (d,) + pb[3:]
            if not (pa[3] or pa[4]) and not (pb[3] or pb[4]):
                pa, pb = pa[:3] + p2b[3:], pb[:3] + p2b[3:]
            p2a = _point_parts(m2, "a")
            # gap between the windows? (compare dates when both are written, else clock times)
            if pb[2][0] is not None and p2a[2][0] is not None and pb[2][:2] != p2a[2][:2]:
                gap = (p2a[2][1], p2a[2][0]) > (pb[2][1], pb[2][0])
            else:
                gap = (p2a[0], p2a[1]) > (pb[0], pb[1])
            pb = p2b
            matched = text[m.start():m2.end()]
            flags.append("multiple_windows")
            if gap:
                flags.append("disjoint_windows")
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
    # Dates: an explicit date stays with its endpoint.
    da = pa[2]
    db = pb[2] if pb else (None, None, None)
    mode = "both"
    if da[0] is None and db[0] is not None:
        da, mode = (db[0], db[1], db[2]), "date_on_end"
    elif pb and da[0] is not None and db[0] is None:
        db, mode = (da[0], da[1], da[2]), "date_on_start"
    elif da[0] is None:
        if ref_date is None:
            return ImpactTimes(None, None, flags + ["no_date"], matched)
        da = (ref_date.day, ref_date.month, ref_date.year)
        db = da if pb else db
        mode = "date_from_post"
        flags.append("date_from_post")
    # Years: from the other endpoint (Dec -> Jan rollover only), else from the post.
    if da[2] is None and pb and db[2] is not None:
        y = db[2] - (1 if (da[1] == 12 and db[1] == 1) else 0)
        da = (da[0], da[1], y)
        flags.append("year_inferred")
    if pb and db[2] is None and da[2] is not None:
        y = da[2] + (1 if (da[1] == 12 and db[1] == 1) else 0)
        db = (db[0], db[1], y)
        flags.append("year_inferred")
    if da[2] is None:
        if ref_date is None:
            return ImpactTimes(None, None, flags + ["no_year"], matched)
        y, f = _infer_year(da[0], da[1], ref_date)
        da = (da[0], da[1], y)
        flags += f
        if pb and db[2] is None:
            db = (db[0], db[1], y + (1 if (da[1] == 12 and db[1] == 1) else 0))
    try:
        start = dt.datetime(da[2], da[1], da[0], pa[0], pa[1], tzinfo=dt.timezone.utc) - dt.timedelta(hours=oa)
        end = None
        if pb:
            end = dt.datetime(db[2], db[1], db[0], pb[0], pb[1], tzinfo=dt.timezone.utc) - dt.timedelta(hours=ob)
    except ValueError:
        return ImpactTimes(None, None, flags + ["bad_date"], matched)
    if end is not None and end < start:
        if start - end < dt.timedelta(hours=24) and mode == "date_on_end":
            # one date written after the end time: it dates the end; the window crosses midnight
            start -= dt.timedelta(days=1)
            flags.append("crosses_midnight")
        elif start - end < dt.timedelta(hours=24) and mode in ("date_on_start", "date_from_post"):
            end += dt.timedelta(days=1)
            flags.append("end_date_inferred")
        else:
            flags.append("end_before_start")
            end = None
    if not pb:
        flags.append("no_end_in_text")
    if oa != 0 or (ob not in (None, 0)):
        flags.append("converted_tz")
    return ImpactTimes(start, end, list(dict.fromkeys(flags)), matched)


# Section headings of a post. Customer-impact headings win over generic summaries ("Summary of
# event:" describes the cause, not the impact).
_IMPACT_HEAD_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:\[\d+\]\s*)?(?P<h>Customer impact|Summary of impact|Impact statement|Impact summary"
    r"|What happened\??)[ \t]*(?::|\n)", re.I)
_GENERIC_HEAD_RE = re.compile(r"(?:^|\n)[ \t]*(?P<h>Summary[^:\n]{0,25}|Impact)[ \t]*:", re.I)
_NEXT_HEAD_RE = re.compile(
    r"\n(?:[A-Z][A-Za-z ,'/&()-]{2,60}\??[ \t]*:|What went wrong|How did we respond|What happens next|"
    r"How are we making|Preliminary root cause|Root cause|Mitigation|Next steps|Workaround|Summary of event)")


def _section(text: str, m: re.Match) -> str:
    rest = text[m.end():]
    n = _NEXT_HEAD_RE.search(rest)
    return rest[: n.start()].strip() if n else rest.strip()


def impact_summary(text: str) -> str:
    """The impact section of a post (customer-impact headings first, then a generic "Summary..."
    heading), else the first paragraph."""
    t = text or ""
    m = _IMPACT_HEAD_RE.search(t) or _GENERIC_HEAD_RE.search(t)
    if m:
        return _section(t, m)
    return t.split("\n", 1)[0]


def _sections(text: str) -> list[tuple[str, str]]:
    """Candidate sections for impact times, in priority order: (name, text)."""
    t = text or ""
    out = []
    for m in _IMPACT_HEAD_RE.finditer(t):
        out.append(("impact_section", _section(t, m)))
    for m in _GENERIC_HEAD_RE.finditer(t):
        out.append(("summary_section", _section(t, m)))
    if not out:
        out.append(("first_paragraph", t.split("\n", 1)[0]))
    out.append(("whole_text", t))
    seen, uniq = set(), []
    for name, sec in out:
        if sec and sec not in seen:
            seen.add(sec)
            uniq.append((name, sec))
    return uniq


LATER_WINDOW_SPAN = dt.timedelta(hours=72)


def _windows(sec: str, post_date: dt.date | None, context: str) -> ImpactTimes:
    """First window of a section, widened by the later explicit windows of the same section (within
    72 h of the first start) and, if it has no end, by an explicit end phrase ("fully restored at")."""
    it = parse_impact_times(sec, post_date, context)
    if it.start is None:
        return it
    flags = list(it.flags)
    start, end = it.start, it.end
    pos = sec.find(it.matched) + len(it.matched) if it.matched and it.matched in sec else 0
    for m in _RANGE_RE.finditer(sec, pos):
        nxt = parse_impact_times(sec[m.start():], start.date(), context)
        if nxt.start is None or nxt.end is None or not (start - dt.timedelta(hours=1) <= nxt.start <= start + LATER_WINDOW_SPAN):
            continue
        cur_end = end or start
        if nxt.start <= cur_end:
            if nxt.end > cur_end:
                flags.append("extended_window")
        else:
            flags.append("disjoint_windows")
        start, end = min(start, nxt.start), max(cur_end, nxt.end)
    if end is None:
        # an explicit end in the same paragraph as the start ("... partially restored at 14:40 UTC and
        # fully restored at 17:39 UTC"); later paragraphs often give ends of single services
        par_end = sec.find("\n", pos)
        cands = list(_END_PHRASE_RE.finditer(sec, pos, par_end if par_end >= 0 else len(sec)))
        # "At 16:50 CST the traffic conditions reverted to normal state ..." anywhere in the section
        cands += list(_END_AT_RE.finditer(sec, pos))
        for m in cands:
            pa = _point_parts(m, "a")
            if pa[3] is None and pa[4] is None:
                continue  # no zone written: unusable
            off, _ = _zone_offset(pa[3], pa[4], context or sec)
            if off is None:
                continue
            d = pa[2] if pa[2][0] is not None else (start.day, start.month, start.year)
            y = d[2] if d[2] is not None else start.year
            try:
                e = dt.datetime(y, d[1], d[0], pa[0], pa[1], tzinfo=dt.timezone.utc) - dt.timedelta(hours=off)
            except (ValueError, TypeError):
                continue
            if e < start and pa[2][0] is None and start - e < dt.timedelta(hours=24):
                e += dt.timedelta(days=1)
                flags.append("end_date_inferred")
            if e >= start:
                end = e
                flags = [f for f in flags if f != "no_end_in_text"] + ["end_from_restore_phrase"]
                break
    if end is not None:
        flags = [f for f in flags if f != "no_end_in_text"]
    return ImpactTimes(start, end, list(dict.fromkeys(flags)), it.matched)


def time_fields(text: str, post_date: dt.date | None) -> dict:
    """start/end (UTC) from the impact section, else a generic summary section, else the whole text
    (flag ``time_outside_summary``)."""
    it = ImpactTimes(None, None, ["no_time_in_text"], "")
    where = ""
    for name, sec in _sections(text):
        w = _windows(sec, post_date, text)
        if w.start is not None:
            it, where = w, name
            break
        if not it.matched and w.flags != ["no_time_in_text"]:
            it = w  # keep the reason (e.g. ambiguous_tz_CST) from the best section
    flags = list(it.flags)
    if where == "whole_text" and len(_sections(text)) > 1:
        flags.insert(0, "time_outside_summary")
    return {
        "start_time": it.start,
        "end_time": it.end,
        "time_source": "text" if it.start is not None else "none",
        "time_flags": ";".join(dict.fromkeys(flags)),
        "time_text": it.matched,
    }


# ---------------------------------------------------------------------------------------------
# One history/PIR post -> location fields
# ---------------------------------------------------------------------------------------------

# Geography words that are kept in location_raw but do not map to a region code.
_GEO_RE = re.compile(
    r"\b(?:Azure\s+(?:China|Government|Germany|US\s+Government)|US\s+Gov(?:ernment)?\s+regions?|"
    r"North\s+America|South\s+America|Europe|Asia(?:\s+Pacific)?|Americas|Australia|Japan|India|Brazil|Canada|"
    r"United\s+Kingdom|UK|France|Germany|Korea|China|Switzerland|Norway|Sweden|UAE|South\s+Africa)\b"
)
# all regions of one sovereign cloud: several regions, not worldwide
_CLOUD_WIDE_RE = re.compile(
    r"\b(?:all\s+(?:of\s+the\s+)?|the\s+|multiple\s+)?(?:Azure\s+)?(?P<c>China|Government|US\s+Government|US\s+Gov|Germany)"
    r"\s+(?:cloud\s+)?regions\b", re.I)
# a count of regions in the title ("Azure Databricks in 3 regions")
_REGION_COUNT_RE = re.compile(r"\b(?:in|across)\s+(?:\d+|two|three|four|five|several|multiple)\s+regions\b", re.I)


# explicit list of affected regions: "This event impacted customers in the following US regions: ..."
_REGION_LIST_RE = re.compile(
    r"\b(?:following|these|below)\s+(?:[A-Za-z-]+\s+){0,3}regions?\b[^.:\n]{0,40}?:?\s*(?P<list>[^.\n]+)", re.I)
# "customers using ARM in Australia East were not impacted"
_NEGATED_AFTER_RE = re.compile(
    r"[^.;\n]{0,40}?\b(?:(?:were|was|are|is|have\s+been|has\s+been)\s+not\s+(?:been\s+)?(?:impacted|affected)|"
    r"(?:were|was|are|is)\s+unaffected|(?:saw|experienced|had)\s+no\s+impact)", re.I)
_GLOBAL_BODY_RE = re.compile(r"\bglobally\b|\ball\s+(?:azure\s+)?regions\b|\bmultiple\s+regions\b", re.I)
# notices that only point elsewhere ("Communications will be posted in a separate, updated message")
POINTER_RE = re.compile(
    r"re-assessed impact|communications?\s+will\s+(?:be\s+)?(?:posted|provided)\s+in\s+a\s+separate|"
    r"further\s+updates\s+will\s+be\s+provided\s+under\s+tracking\s+id|"
    r"check\s+for\s+status\s+updates\s+in\s+the\s+azure\s+portal|"
    r"will\s+continue\s+to\s+receive\s+communications\s+in\s+their\s+(?:azure\s+)?management\s+portals?|"
    r"will\s+be\s+communicated\s+(?:with|to)\s+via\s+their\s+management\s+portal|"
    r"this\s+communication\s+has\s+now\s+been\s+closed", re.I)
POINTER_TID_RE = re.compile(r"under\s+tracking\s+id\s+([A-Z0-9_]{3,4}-[A-Z0-9_]{3,4})", re.I)


def is_pointer_notice(text: str, has_time: bool) -> bool:
    """A post without an impact time that only points to another message / the portal."""
    return not has_time and bool(POINTER_RE.search(text or ""))


def negated_regions(text: str) -> set[str]:
    """Regions the text says were not impacted."""
    out = set()
    t = _expand_shared(text or "")
    for m in _REGION_RE.finditer(t):
        if _NEGATED_AFTER_RE.match(t, m.end()):
            out.add(_ALIASES[_norm_key(m.group(1))])
    return out


def list_regions(text: str) -> list[tuple[str, str]]:
    """Regions of an explicit list ("in the following US regions: A, B and C"), if it names >= 2."""
    for m in _REGION_LIST_RE.finditer(text or ""):
        regs = find_regions(m.group("list"))
        if len(regs) >= 2:
            return regs
    return []


def location_fields(title: str, summary: str, other_titles: list[str] = (), text: str = "",
                    has_impact: bool = True) -> dict:
    """regions / location_raw / location_source / scope (+ location flags) for a post.

    Regions come from the gazetteer on the (final) title first. An explicit region list in the text
    ("the following US regions: ...") wins when the title names none or a subset of it
    (``regions_from_text_list``). The impact summary overrides the title when it names regions and
    does not contain the title's regions (a correction), but only if it has an impact statement
    (``has_impact``; a pointer like "related to an underlying Storage issue in West US, further updates
    under tracking ID ..." is no correction); it extends the title when the title gives a count ("in 3
    regions") or says multiple regions. Else the impact summary, else earlier titles. Regions the text
    says were not impacted are removed (``region_negated_in_text``). A title naming a region while the
    body names none and speaks of all/multiple regions or "globally" is flagged
    ``title_body_inconsistent``. scope: explicit wording first ("all Azure China regions" =
    multi_region, not global; "worldwide" = global); else multi_region if > 1 region; regional if
    exactly one region named in a title; otherwise unspecified.
    """
    flags: list[str] = []
    text = text or summary
    t_regions = find_regions(title)
    s_regions = find_regions(summary)
    l_regions = list_regions(text)
    tset, sset, lset = ({c for c, _ in x} for x in (t_regions, s_regions, l_regions))
    if l_regions and tset <= lset:
        regs = t_regions + [r for r in l_regions if r[0] not in tset]
        src = "text"
        flags.append("regions_from_text_list")
    elif t_regions and s_regions and not tset <= sset and has_impact:
        regs, src = s_regions, "text"
        flags.append("title_region_corrected_by_text")
    elif t_regions and s_regions and sset > tset and (_REGION_COUNT_RE.search(title) or MULTI_RE.search(title)):
        regs = t_regions + [r for r in s_regions if r[0] not in tset]
        src = "text"
        flags.append("regions_extended_from_text")
    elif t_regions:
        regs, src = t_regions, "title"
        if not s_regions and _GLOBAL_BODY_RE.search(text) and has_impact:
            flags.append("title_body_inconsistent")
    else:
        regs, src = s_regions, "text"
        if not regs:
            for ot in other_titles:
                regs = find_regions(ot)
                if regs:
                    src = "title"
                    break
    neg = negated_regions(text) - {c for c, _ in find_regions(_strip_negated(summary))}
    if neg & {c for c, _ in regs}:
        regs = [r for r in regs if r[0] not in neg]
        flags.append("region_negated_in_text")
    geo = list(dict.fromkeys(m.group(0) for t in (title, *other_titles) for m in _GEO_RE.finditer(t)))
    if regs:
        raw = "; ".join(r for _, r in regs)
    else:
        src = "none"
        raw = "; ".join(geo)
    cloud = _CLOUD_WIDE_RE.search(title) or _CLOUD_WIDE_RE.search(summary)
    scope = scope_words(title) or scope_words(summary)
    if cloud and scope in (None, "global"):
        scope = "multi_region"
        flags.append("cloud_wide")
        cw = f"all Azure {cloud.group('c')} regions"
        raw = f"{raw}; {cw}" if raw else cw
    if scope is None:
        scope = ("multi_region" if len(regs) > 1 else
                 "regional" if len(regs) == 1 and src == "title" else "unspecified")
    return {
        "regions": ";".join(c for c, _ in regs),
        "location_raw": raw,
        "location_source": src,
        "scope": scope,
        "location_flags": flags,
    }


def _strip_negated(text: str) -> str:
    """Text without the clauses that say a region was not impacted."""
    t = _expand_shared(text or "")
    out, pos = [], 0
    for m in _REGION_RE.finditer(t):
        n = _NEGATED_AFTER_RE.match(t, m.end())
        if n:
            out.append(t[pos:m.start()])
            pos = n.end()
    out.append(t[pos:])
    return "".join(out)


# ---------------------------------------------------------------------------------------------
# Phase 2 helpers: precision, impacts for posts
# ---------------------------------------------------------------------------------------------

def text_precision(start, end) -> tuple:
    """Times parsed from a post are stated to the minute: precision 1, NA when there is no time."""
    return (1 if pd.notna(start) else pd.NA, 1 if pd.notna(end) else pd.NA)


def post_impacts(incidents: pd.DataFrame) -> pd.DataFrame:
    """One impact row per post region (region "" when none), service = the post's service_name (empty
    for Azure posts), the post's times, evidence post."""
    rows = []
    for r in incidents.to_dict("records"):
        for reg in (r["regions"].split(";") if r["regions"] else [""]):
            rows.append({"provider": "azure", "incident_id": r["incident_id"], "service": r["service_name"],
                         "region": reg, "start_time": r["start_time"], "end_time": r["end_time"],
                         "start_precision_min": r["start_precision_min"], "end_precision_min": r["end_precision_min"],
                         "severity": r["severity"], "severity_raw": r["severity_raw"], "evidence": "post",
                         "source_id": r["incident_id"]})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------
# Shared tokenizer for matching posts, banners and dashboard outages
# ---------------------------------------------------------------------------------------------

STOP_WORDS = {"azure", "rca", "pir", "issue", "issues", "and", "the", "in", "of", "for", "with", "to", "a", "on",
              "mitigated", "investigating", "resolved", "multiple", "services", "service", "post", "incident",
              "review", "preliminary", "final", "us", "via", "using", "impacting", "impacted", "customers",
              "warning", "information", "critical", "non", "regional", "region", "regions", "applying",
              "mitigation", "subset", "may", "experience", "experienced", "have", "been", "some", "when",
              "this", "that", "are", "were", "was", "from", "their", "error", "errors", "failures", "failure",
              "starting", "approximately", "utc", "engineers", "update", "updated", "message", "last", "next",
              "provided", "minutes", "events", "warrant", "status", "page", "active", "advisory", "into"}
def words(text: str) -> set[str]:
    """Distinctive lower-case words (status words, stop words dropped; tokens > 2 chars)."""
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP_WORDS and len(w) > 2}


REGION_WORDS = {w for n in REGION_NAMES.values() for w in re.findall(r"[a-z0-9]+", n.lower())} | {"gov", "usgov", "dod"}


def content_words(text: str) -> set[str]:
    """``words`` without region words."""
    return words(text) - REGION_WORDS


# ---------------------------------------------------------------------------------------------
# Post-incident reviews
# ---------------------------------------------------------------------------------------------

HISTORY_URL = "https://azure.status.microsoft/en-us/status/history/"
_REVIEW_TITLE_RE = re.compile(
    r"^\s*(?:(?:Final|Preliminary)\s+)?(?:RCA\b|PIR\b|Post[- ]Incident Review|Root Cause Analysis)"
    r"|[-\u2013\u2014]\s*(?:Preliminary\s+)?RCA\s*$|\bPreliminary\s+(?:RCA|PIR)\b", re.I)
_REVIEW_TEXT_RE = re.compile(r"(?:^|\n)\s*What went wrong(?: and why)?\??", re.I)


def review_info(title: str, text: str, tracking_id: str) -> tuple[str, list[str]]:
    """(review_url, flags) for a post. A post is a post-incident review when its title says so ("RCA -",
    "Post Incident Review (PIR) -", "Preliminary PIR", "- Preliminary RCA") or it has the PIR section
    "What went wrong and why?". review_url = the status history link with the tracking ID, else the
    history page (``review_url_generic``: old posts without an ID are no longer listed there). A
    preliminary review gets ``preliminary_review``."""
    if not (_REVIEW_TITLE_RE.search(title or "") or _REVIEW_TEXT_RE.search(text or "")):
        return "", []
    flags = []
    if re.search(r"\bPreliminary\b", title or "", re.I):
        flags.append("preliminary_review")
    if tracking_id:
        return f"{HISTORY_URL}?trackingId={tracking_id}", flags
    return HISTORY_URL, flags + ["review_url_generic"]
