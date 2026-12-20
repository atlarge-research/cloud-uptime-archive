# azure_incidents + azure_impacts (combined Azure release files)

`cloud_rebuild/sources/azure_incidents.py`, stage `azure_incidents` (run after azure_status_history,
azure_pir_history and azure_dashboard). Per-row `source` stays azure_status_history /
azure_pir_history / azure_dashboard. See the three source notes for parsing rules and caveats.

## Rules
1. Posts are the primary rows: azure_status_history (199) + azure_pir_history (132), deduplicated by
   incident_id (37 in both; the history row wins - it has first_seen/last_seen; times, regions and scope
   are identical in both): 294 posts.
2. Each dashboard outage (296) is matched to posts:
   - by tracking ID (outage ID or alias, from the banners, 2022+) first;
   - otherwise by time overlap (post window vs dashboard bounds: previous poll .. end, +-6 h) with a
     compatible location - a shared region when both name regions, else the same cloud (public / Gov /
     China / Germany; a post's cloud from its regions or wording such as "Azure China") - never with a
     post whose tracking ID differs from the outage's. A time candidate also needs support: shared
     title / service words (region words excluded) or a dashboard service named in the post, or a
     shared region with a cell-based outage. Accepted with exactly one such candidate, or when one is
     better supported than the others (more shared words); flag `matched_by_time`.
   - Several equally supported candidates, or only unsupported (time-and-location only) ones: no
     match; the outage stays a row of its own with `possible_match:<post ids>`.
3. Matched posts keep their own times, text and precision (minutes). A post without regions takes the
   matched outages' regions (location_source dashboard_cell, `regions_from_dashboard`, scope from the
   number of regions); severity = the highest of the matched outages (`severity_from_dashboard`;
   banner-only outages have none); `dashboard_outage:<id>` for every matched outage. One post can get
   several outages (e.g. an early banner outage and the later cell outage).
4. Unmatched dashboard outages are rows of their own (source azure_dashboard, `dashboard_only`).
5. azure_impacts: posts with dashboard detail and dashboard-only rows get the outages' (service,
   region) interval rows from azure_dashboard_impacts (evidence `dashboard_cell`, own start/end and
   polling precision; banner-only outages: evidence `post`), keyed to the azure_incidents incident_id;
   posts without dashboard detail get service x post regions (service "", evidence `post`). metro /
   subdivision / country are left empty for the outputs stage.

## Result
- 364 incidents: 199 azure_status_history, 95 azure_pir_history, 70 azure_dashboard (dashboard-only).
- azure_impacts: 4546 rows (4361 dashboard_cell, 185 post); 255 with region "" (non-regional columns or
  no region stated), 185 with service "".
- Posts with dashboard detail: 214 of 294 - 25 by tracking ID, 189 by time only. 226 of 296 dashboard
  outages are attached to a post. 48 posts got regions from the dashboard.
- Severity: degraded 162, informational 50, outage 6, unknown 146 (posts without a matched cell outage,
  banner-only rows). Precision (start): 1 min 289 rows, 60 min 41, ~178 min 28, NA 6.

| start year | posts | with dashboard: by tracking ID | by time | dashboard-only rows | of which banner-only | possible_match |
|---|---|---|---|---|---|---|
| 2017 | 13 | 0 | 2 | 0 | 0 | 0 |
| 2018 | 89 | 0 | 73 | 15 | 14 | 4 |
| 2019 | 63 | 0 | 48 | 17 | 12 | 7 |
| 2020 | 37 | 0 | 25 | 10 | 8 | 2 |
| 2021 | 32 | 0 | 23 | 3 | 3 | 0 |
| 2022 | 24 | 1 | 18 | 8 | 4 | 1 |
| 2023 | 13 | 10 | 0 | 8 | 3 | 0 |
| 2024 | 17 | 11 | 0 | 8 | 4 | 1 |
| 2025 | 5 | 2 | 1 | 1 | 0 | 0 |
| total | 293 + 1 without start | 24 | 190 | 70 | 48 | 15 |

(Year = start, else first_seen; 1 PIR post has neither. Per-post counts by tracking ID / time in the
table count posts whose matches are all of that kind, so they differ by 1 from the 25 / 189 above.)

- A random sample of 30 time matches read by hand: all pairs describe the same event (e.g. "RCA -
  Storage - West Europe" 2019-10-21 <- "Storage - West Europe - Applying Mitigation"); the support
  requirement removed matches such as "Azure Bot Services" <- "Service Bus - North Europe" and "Virtual
  Machines - Metrics Unavailable" <- "Major Weather Events".
- Known incidents: 1K80-N_8 (142 impact rows), PLP3-1W8 (18), VN11-JD8 (51) get their outage by
  tracking ID; SM79-F88, LN01-P8Z, NMB2-ND0, MFA 2018-11-19 and DNS 2019-05-02 by time. DNS 2019-05-02
  has no regions in the post and takes the Network Infrastructure outage's 32 marked regions (flagged
  `regions_from_dashboard`; the post describes a global DNS problem).

## Caveats
- Count events with care: posts and their dashboard outages are one row now, but Azure's own twin posts
  (4LRL-V8G / 4VWK-LPZ, 8V39-P9Z / PKJ8-TTZ) stay two rows, and the 15 `possible_match` dashboard rows
  may duplicate a post.
- Dashboard-only rows (70, 48 of them banner-only) have polling bounds, not impact times; their severity
  is the icon level (cell outages) or unknown (banner-only).
- Per-year counts follow Azure's posting policy (see azure_pir_history.notes.md, May 2020 - Nov 2024
  section); they are not reliability trends.
- `severity` for posts comes only from the dashboard: 98 posts have none; `informational` on a post
  means the matched cells were Information icons (2018-2020 advisories), not that the post was minor.
