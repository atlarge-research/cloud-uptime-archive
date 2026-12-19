# azure_status_history

Incidents posted on the Azure status history page, rebuilt from the hourly `history.html` snapshots
(`cloud_rebuild/sources/azure_status_history.py`, helpers in `azure_common.py`).

## Input and coverage
- 8888 distinct versions (27926 snapshots). Old site (azure.microsoft.com) 2017-11-22 - 2020-04-21:
  posts of roughly the last 90 days, so the first snapshot also brings posts back to Oct 2017. New site
  (azure.status.microsoft) 2024-07-16 - 2025-04-30: post-incident reviews only. No history.html
  snapshots between 2020-04-21 and 2024-07 (see azure_pir_history / azure_dashboard for that gap).
- Two layouts: old (`h2` month header, `div.small-1` day "12/4", `div.small-11` with `h3` title + body)
  and new (`div.incident-history-item`, date in `span.hide-text` "MM/DD/YYYY", tracking ID in its own
  element). Tracking IDs appear in titles from Sep 2019 on ("(Tracking ID DMP0-HT8)"); they are split
  off the title and never end up in a location.
- 203 incidents. By start year: 2017: 13, 2018: 90, 2019: 62, 2020: 14, 2024: 12, 2025: 5, no start: 7.

## Rules
- Versions of a post are linked walking the snapshots in time order: same tracking ID; else same post
  date + normalised title (RCA/PIR/Preliminary prefix and "- Mitigated"/"| Resolved"... suffix
  dropped); else "in-place edit" (posts that disappeared and posts that appeared since the previous
  snapshot on the same post date, equal numbers, paired in page order), never across different
  tracking IDs. Then incidents with the same parsed start and end (or one end missing) are merged if
  they re-appeared within 30 days (2 days if one end is missing) and were not on the page together,
  or have the same normalised title (7 merges, flag `merged_reposts`). Posts with the same window
  that were shown side by side with different titles stay separate (1 case: "Metrics Missing -
  Germany" vs "Virtual Machines - Metrics Unavailable", 2018-09-15).
- Final title/description = latest snapshot containing the incident; first_seen/last_seen = first/last
  snapshot containing it. `incident_id` = `azure:<tracking ID>` or `azure:<post date>:<title slug>`.
- Times (time_source=text) from the impact paragraph ("Summary of impact:", "What happened?",
  "Impact Statement:"), else the whole text (flag `time_outside_summary`). Handles "Between A and B UTC on
  D", dates on either side, "10.18", "(approx.)", "as early as", MM/DD/YYYY, two windows ("and again
  between ..." -> first start to last end, `multiple_windows`), a following window that starts at the
  first one's end (`extended_window`). A single date after both times with an earlier end clock time
  is a window across midnight (`crosses_midnight`, start = previous day); never "+12 h". Missing year ->
  post year (previous year if that would be > 31 days after the post; `year_from_post`); missing date ->
  post date (`date_from_post`). Fixed offsets PST/PDT/EST/EDT/CET/CEST, explicit "(UTC+8)"; "CST" only
  when the post defines it as UTC+8 / China Standard Time, otherwise no time (`ambiguous_tz_CST`).
- Regions: gazetteer (all public, Gov, China, Germany sovereign regions + variants such as
  "East US2", "USGov Iowa", "South East Asia", "Australia East/Southeast", "West/North Europe") on the
  final title (location_source=title), else the impact paragraph (text), else earlier titles of the
  post. scope: explicit wording ("multiple regions", "worldwide", "globally", "across all regions")
  first; else multi_region if > 1 region; regional if exactly one region in a title; otherwise
  unspecified. Geography words without a region code ("Azure China", "Europe") go to location_raw only.
- service_id/service_name are left empty: the titles do not have a reliable service field.

## Quality
- 7 incidents without start (5 posts without any time, e.g. "This communication has now been closed";
  2 Azure China posts using plain "CST"); 3 more without end (start-only sentences). Flags:
  approximate 16, converted_tz 10, multiple_windows 5, date_from_post 3, year_from_post 2.
- location_source: title 100, text 16, none 87. scope: regional 90, multi_region 33, global 2,
  unspecified 78.
- Spot-checked 20+ incidents (times, regions, merges) against their text; all consistent. Fixes made
  during the check: "Between A to B UTC and C to D UTC on DATE" windows, "Between 14:12 EST on and ...",
  "(approx.)", repeated posts.

## Comparison with the published files (Azure rows)
- 2018: published 119 rows (110 distinct start times); rebuilt 90 (start year 2018). 97 published rows
  have a rebuilt incident with the same start (±5 min); 88 of 92 rebuilt starts are in the published
  file. The difference is the old bugs: several partial versions of one post kept (e.g. App Service
  2018-05-31 twice), the 2017-12-13 post dated 2018-12-13, EST/EDT posts shifted by the time-zone bug
  (published 03:30 vs 10:30 UTC for "06:30 EDT"), and 106/211 published locations being
  "Multi-region"/"global"/"all".
- 2019: published 78 / rebuilt 62; 62 published rows matched, 59/63 rebuilt found. 2020: 14 / 14; 9 matched
  (published has EST times as UTC, two "MSA Login Failures" rows dated 2020-05-21, and locations such as
  "Networking Issue in South Central US (Tracking ID DMP0").
- Known incidents (tests/known_incidents.csv): MFA 2018-11-19, DNS 2019-05-02, Central US 2024-07-18,
  East US 2 2025-01-08 match to the minute (start and end). The known list marks MFA and DNS as global;
  the posts do not say so explicitly, so scope stays unspecified here.

## Limitations
- Only what the page showed while snapshotted: posts that appeared and were removed between
  snapshots are missing; before 2020 the page held ~90 days, so nothing is lost at the hourly cadence.
- Linking without tracking IDs relies on the rules above; a post re-created with a new title, date and
  a different time window stays a separate incident.
- Times are those written by Azure (often "approximately"); end missing when the post gives none.
