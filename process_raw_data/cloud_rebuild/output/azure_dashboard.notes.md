# azure_dashboard (outages) and azure_dashboard_cells (per service)

Incidents reconstructed from the Azure status dashboard (`status-dashboard.html` snapshots;
`cloud_rebuild/sources/azure_dashboard.py`). Two files, same schema:
- `output/azure_dashboard_cells.parquet` (source `azure_dashboard_cells`): one row per service
  incident (one service, one cloud).
- `output/azure_dashboard.parquet` (source `azure_dashboard`): one row per outage - service incidents
  grouped by the banner they belong to, plus banner-only events. Use this one for counts, and filter
  `advisory` rows for outage counts.

## Input and coverage
- 43257 distinct versions, 64998 snapshots, 2017-11-22 - 2025-04-30. Polling: hourly until 2020-11-16,
  then every 3 h (three snapshots within 2 minutes). Gaps > 3.5 h: 12 (longest 2018-08-26 23:00 -
  2018-08-29 08:00). 1 version without status tables (an error page: a missing poll, like a snapshot
  absent from the archive).
- Grid per geography tab: rows = services, header cells = regions. Labels Good / Information /
  Warning / Error (2017-2019) / Critical (2021+) / Not available / Blank; non-Good = Information,
  Warning, Error, Critical. "*Non-Regional" (repeated in every tab) and "Impacted services" counted
  once; the 2023+ `current-impact` table skipped; a German-localised version maps to the same codes;
  footnote marks on service names dropped ("Azure DevOps †" = "Azure DevOps").
- Banners above the grid are captured (level, title, tracking ID from 2022, text).

## Rules
- Parse each version once (lxml, process pool), cached in `$CUA_WORK/azure_dashboard_states_v3.parquet`.
- Intervals per (service, region, level) over the valid snapshots: start = first snapshot showing it,
  end = first later valid snapshot not showing it; if that is > 3.5 h after the last one showing it,
  end = last showing + `snapshot_gap` (end censored).
- Service incident (cells file) = one service in one cloud (public / Gov / China / Germany sovereign),
  overlapping/adjacent intervals across its regions and levels; 2020-04-22 SQL Database in UK South and
  China North are two incidents. A service incident is also split when the banners shown during it
  name disjoint parts of its regions (`split_by_banner_region`; does not occur after the cloud split).
  severity_raw = highest level; regions = region columns (non-regional columns stay in location_raw,
  `some_columns_not_regions`); scope = multi_region if > 1 region, regional if 1, unspecified if only
  non-regional columns. incident_id = `azure-dashboard-cell:<service>:<start>`.
- Banner threads over every valid snapshot (also those without banners): same tracking ID; same
  normalised title (status words dropped) within 6 h; or, for a banner that replaced one gone since the
  previous valid snapshot, shared content (same written impact start or similar text), never between
  titles naming different regions, never by page position or poll timing. A tracking-ID change needs
  the same title or start and continuing cells; the old ID stays an alias. Banners join one group when
  one explicitly refers to the other ("Please review the message above ...") or when they state the
  same impact start within 6 h (not across different tracking IDs or titles naming different regions).
- Each service incident gets the banner group shown while it was on the dashboard: the only one; else
  drop banners whose title names only other regions, then the only one naming the service, else its
  region, else its cloud; for one message posted twice, the one shown longest; otherwise none.
- Outages:
  - rule 1: banner group with a tracking ID -> one outage (`grouped_by_tracking_id`,
    `tracking_id_aliases`; incident_id = the latest tracking ID);
  - rule 2: group without one, overlapping/adjacent service incidents (`grouped_by_banner`);
  - unattributed service incidents join the outage they overlap or touch when all candidate banners
    name the same region (one of theirs) or cloud and the outage is one of those banners, or when the
    outage has a service incident with the same start snapshot sharing a region column
    (`joined_ambiguous_cells`, 10 outages; 2018-10-16 France Central is now 1 outage, not 11);
  - rule 3: the rest; those starting in the same snapshot and sharing a region column form one outage
    (`banner_ambiguous`, 3 outages);
  - rule 4: banner-only events - a banner group no service incident was assigned to (or was a
    candidate of) - one outage each (`banner_only`; start = first snapshot showing the banner, end =
    first valid snapshot without it; regions from the banner title via the gazetteer, location_source
    title, else empty with location_source none; no service). Skipped when the banner is an
    "Investigating" notice and an outage in its regions starts while it is shown or within 3.5 h, when
    it names regions and an outage in them overlaps it, or when its tracking ID is already an outage's.
  - service_id/service_name ';'-joined, regions/location_raw = union, severity max, start min, end max,
    title = the group's own banner (latest version in the window). `noncontiguous` = the outage
    envelope has gaps between its observed intervals; `advisory` = cell-based outage with only
    Information cells (banner-only rows never get it: the new site shows most banners with the
    Information icon). Each cells row starts its description with `Outage: <incident_id>`.
- time_source = snapshot. Start/end are polling and posting bounds, not impact times: the true start
  lies between the previous valid snapshot and first_seen, the true end between last_seen and
  end_time; end - start is not the incident duration. time_flags starts with `poll_<n>h` = the larger
  bound in hours from the actual spacing; `start_poll_<n>h` + `end_censored` when the end is not
  bounded; `missed_poll` when a bound exceeds the regular cadence by > 30 min.
- Output is deterministic (identical with PYTHONHASHSEED=1 and 2).

## Counts per start year
| year | outages | rule 1 | rule 2 | rule 3 | banner-only | advisory | poll 1h / 2h / 3h | service incidents | services |
|---|---|---|---|---|---|---|---|---|---|
| 2017 (from Nov 22) | 2 | 0 | 2 | 0 | 0 | 1 | 2 / 0 / 0 | 6 | 6 |
| 2018 | 93 | 0 | 74 | 0 | 19 | 16 | 92 / 1 / 0 | 371 | 86 |
| 2019 | 67 | 0 | 48 | 0 | 19 | 15 | 67 / 0 / 0 | 217 | 75 |
| 2020 | 37 | 0 | 24 | 0 | 13 | 7 | 36 / 0 / 1 | 174 | 64 |
| 2021 | 27 | 0 | 20 | 0 | 7 | 4 | 0 / 0 / 27 | 44 | 34 |
| 2022 | 28 | 1 | 17 | 3 | 7 | 3 | 0 / 0 / 28 | 57 | 32 |
| 2023 | 18 | 15 | 0 | 0 | 3 | 1 | 0 / 0 / 18 | 255 | 153 |
| 2024 | 19 | 15 | 0 | 0 | 4 | 3 | 0 / 0 / 19 | 173 | 141 |
| 2025 (to Apr 30) | 5 | 4 | 0 | 0 | 1 | 0 | 0 / 0 / 5 | 33 | 23 |
| total | 296 | 35 | 185 | 3 | 73 | 50 | | 1330 | |

Outages: 113 of 296 have more than one service (max 144, VLB8-1Z0 West Europe networking 2023-06-16);
duration median 3 h, 75% 5 h, max 114 h (a 2018-09-13 "Major Weather Events" banner). Severity:
Warning 168, Information 92, Critical 5, Error 1, none 30 (older banners without a level icon).

## Validation (cloud_rebuild/sources/azure_validate.py)
- Matching: exact tracking ID (incl. aliases) first; else time overlap ±1 h with the dashboard bounds,
  never with an outage carrying a different tracking ID, sharing a region when both have regions;
  "supported" when services/title share words with the incident or a dashboard service is named in its
  text; otherwise only a time-overlap candidate.
- vs azure_status_history, 2017-11-22 - 2020-04-22: of 166 history incidents with a start, 133 have a
  supported dashboard outage, 8 only a time-overlap candidate, 25 none. 139 of 175 dashboard outages in
  the period are confirmed by a history incident, 6 more only overlap one in time. Confirmed matches:
  dashboard first_seen - history start median +2.75 h (10%: +1.1 h, 90%: +10 h); end - history end
  median +1.25 h (10%: +0.1 h, 90%: +2.4 h).
- vs azure_pir_history (tracking ID / supported / candidate / none): 2020 0/24/2/11, 2021 0/24/0/8,
  2022 1/19/2/2, 2023 10/0/0/3, 2024 9/0/0/5. For the tracking-ID matches the dashboard start lags the
  PIR start by +1.5 to +15 h (median about +4.5 h).
- Known incidents: AAD 2020-09-28 (official 21:25 - 00:23): 23:00 - 04:00 (the 22:00 snapshot was still
  Good). MFA 2018-11-19: 07:00 - 21:00 (04:39 - 18:38). DNS 2019-05-02: 21:00 - 00:00, only a
  time-overlap candidate. LN01-P8Z 2021-03-15: 3 services, 21:00 - 12:00. NMB2-ND0 2 services; VSG1-B90,
  VN11-JD8 (49 services), 1K80-N_8 (136 services, 00:00 - 06:00 on 07-19), PLP3-1W8 (16 services, alias
  8LS6-1B8) by tracking ID.

## May 2020 - Nov 2024: what a user can and cannot conclude
What exists for this window:
- azure_status_history: nothing (no history.html snapshots 2020-04-21 15:00 - 2024-07-09 18:00; the
  page shows ~90 days, so posts from about 2024-04 on are present again).
- azure_pir_history: 103 posts (84 RCAs/PIRs, 19 "Mitigated" statements), Azure's own minute-precision
  windows, 52 with named regions.
- azure_dashboard: 112 outages - 29 banner-only, 14 advisories; polling 1 h until 2020-11-16, then 3 h.
  67 match a PIR post (19 by tracking ID, available from Oct 2022; 48 by services/title), 5 only overlap
  one in time, 40 match none (dashboard-only events, incl. banner-only ones such as 2022-02-21 Brazil
  South Storage/VM/App Service, 2024-09-25 UK South connectivity).

Can conclude:
- Which broadly communicated Azure incidents happened, with Azure-stated UTC impact windows (PIR) and,
  for dashboard-visible ones, which services and region columns Azure marked, with polling bounds.
- How those incidents overlap in time and across regions; lower bounds ("at least N publicly posted
  incidents touching region R").

Cannot conclude:
- Incident totals, rates or trends: the counts follow Azure's status-page / PIR policy; most incidents
  went to Service Health only (not archived). Not comparable with 2017-2019 or with AWS/GCP.
- Per-region frequency: empty regions means "not stated", not global; dashboard regions are marked
  columns, often "all regions" for global services, and scope on the dashboard is never `global`.
- A combined count: PIR + dashboard double-count the same events.
- True start or duration from the dashboard: it lags the PIR start by up to ~15 h; 3-hourly polling
  after Nov 2020 gives 1-minute "durations" (one batch) and joins episodes (`noncontiguous`).
- "No incident" from an empty month (empty in PIR and dashboard: 2022-12, 2023-04, 2023-05, 2023-11,
  2023-12, 2024-05).
- Posts Azure removed before the pulls.

## Phase 2: severity, precision, impacts
- `severity` from the dashboard icon: Information -> informational, Warning -> degraded, Error /
  Critical -> outage (highest level of the cells). Source: the Azure Service Health event levels
  (https://learn.microsoft.com/en-us/azure/service-health/metadata-filter): "Informational: There's no
  current service availability impact, but there's a potential for future problems"; "Warning:
  Potential service problems in a region could affect availability or performance"; "Critical: ...
  Widespread problems affect multiple regions or services". The status page legend itself only names
  the levels (old site: Good / Warning / Error / Information; new: Good / Information / Warning /
  Critical); the red "Error" icon of 2017-2019 is the Critical level. Caveat: Azure marks real outages
  Warning too (AAD 2020-09-28 was Warning), so `degraded` here is "Azure's middle level", not a
  measured partial impact. Banner-only rows: severity "" (severity_raw keeps the banner icon; the new
  site shows most banners with the Information icon).
- `start_precision_min` / `end_precision_min` = the actual polling bounds in minutes (first_seen -
  previous valid poll; end - last poll showing it): 60 on the hourly schedule, ~178 (2 h 58 min) on the
  3-hourly one, 120 after a missed hourly poll; NA when the bound is unknown (first archive snapshot) or
  the end is censored (`end_censored`).
- `output/azure_dashboard_impacts.parquet` (keyed to the outage ids): one row per (service, region)
  interval from the cells - overlapping intervals of one pair at different levels combined, severity
  the highest - with its own start, end and polling precision, evidence `dashboard_cell`; non-regional
  columns give region "". Banner-only outages: one row per banner region (or region ""), no service,
  evidence `post`. 4437 rows (4361 dashboard_cell, 76 post).
- The combined Azure release file is azure_incidents / azure_impacts (see azure_incidents.notes.md).

## Phase 3: source_id
- azure_dashboard_impacts: `source_id` = the service incident (cell) id
  (`azure-dashboard-cell:<service>:<start>`) for dashboard_cell rows, the outage id for banner-only rows.
  Rows are per service incident and region (two service incidents of one service in one outage, e.g.
  after the cloud split, stay apart): 4444 rows (4367 dashboard_cell, 77 post). Dashboard rows have no
  review_url (review_url "").
- One dashboard banner is itself a review: "RCA - Azure Email Alerts" shown on 2019-09-26 for the
  2019-08-28 incident. That outage is not a new outage: has_review True, review_url "" (no tracking ID),
  start/end = the impact window the review states (20:22 UTC 28 Aug - 01:35 UTC 29 Aug; time_source
  text, precision 1, flags `review_banner`, `times_from_review_banner`), first_seen/last_seen keep when
  the banner was shown; its impact rows use the stated window with evidence `post`. In
  azure_incidents it is matched to the post with the same window (`matched_by_review_window`).

## Limitations
- Shows what Azure chose to mark on the public dashboard; many incidents were communicated only via
  Service Health, especially 2021-2022.
- Grouping depends on banner content: 3 outages (rule 3) remain unattributed; concurrent banners about
  the same region that never reference each other can still give two outages (2018-06-13 South Central
  US: "App service (Web Apps)" 17:00 and "Multiple Azure Services availability issue" 18:00).
- Banner-only rows have no services and bounds from banner visibility only.
- A cell that flaps gives two service incidents; within one banner group they join only if they
  overlap or touch.
