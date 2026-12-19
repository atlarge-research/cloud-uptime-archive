# azure_dashboard (outages) and azure_dashboard_cells (per service)

Incidents reconstructed from the status icons of the Azure status dashboard
(`status-dashboard.html` snapshots; `cloud_rebuild/sources/azure_dashboard.py`). Two files, same schema:
- `output/azure_dashboard_cells.parquet` (source `azure_dashboard_cells`): one row per service incident.
- `output/azure_dashboard.parquet` (source `azure_dashboard`): one row per outage, i.e. service
  incidents grouped by the banner they belong to. Use this one for counts.

## Input and coverage
- 43257 distinct versions, 64998 snapshots, 2017-11-22 - 2025-04-30. Cadence: hourly until
  2020-11-16, then every 3 h (three snapshots within 2 minutes). Gaps > 3.5 h: 12 (longest
  2018-08-26 23:00 - 2018-08-29 08:00). 1 version without status tables (an error page: treated as a
  missing poll, like a snapshot absent from the archive).
- Grid per geography tab (`table.region-status-table`): rows = services, header cells = regions.
  Labels Good / Information / Warning / Error (2017-2019) / Critical (2021+) / Not available / Blank;
  non-Good = Information, Warning, Error, Critical. The "*Non-Regional" column (repeated in every tab)
  and the "Impacted services" block are counted once (cells keyed by service and region code / header
  text); the 2023+ `current-impact` table is skipped; one German-localised version maps to the same
  codes. Footnote marks on service names are dropped ("Azure DevOps †" = "Azure DevOps": the mark
  links to the status by geography; 2019-10-21 no longer gives two DevOps rows).
- Banners above the grid (`div.status-alert`, `div.incidents`, `<meta name="Tracking ID">` from 2022)
  are captured: level, title, tracking ID, text.

## Rules
- Parse each version once (lxml, process pool), cached in `$CUA_WORK/azure_dashboard_states_v3.parquet`.
- Intervals per (service, region, level) over the valid snapshots: start = first snapshot showing it,
  end = first later valid snapshot not showing it; if that is > 3.5 h after the last one showing it,
  end = last showing + `snapshot_gap` (end censored).
- Service incident (cells file) = one service, overlapping/adjacent intervals across regions and
  levels. severity_raw = highest level; regions = region columns (non-regional columns stay in
  location_raw, `some_columns_not_regions`); scope = multi_region if > 1 region, regional if 1,
  unspecified if only non-regional columns. incident_id = `azure-dashboard-cell:<service>:<start>`.
- Banner threads over every valid snapshot (also those without banners): same tracking ID; same
  normalised title (status words dropped) within 6 h; or, for a banner that replaced one gone since
  the previous valid snapshot (within 6 h), shared content: the same written impact start or similar
  text (>= 0.6). Page position and poll timing are never evidence. A tracking-ID change is accepted
  only with the same title or start, similar text and cells continuing across the two snapshots; the
  old ID is kept as an alias. Banners join one group when one explicitly refers to the other ("Please
  review the message above which is also impacting resources in Azure China regions"), or when they
  state the same impact start within 6 h of each other (never across different tracking IDs).
- Each service incident gets the banner group shown while it was on the dashboard: the only one; or
  the only one naming the service, else its region, else its cloud (China / Government columns); for
  one message posted twice, the one shown longest; otherwise none (`banner_ambiguous`).
- Outages: rule 1 = banner group with a tracking ID -> one outage (`grouped_by_tracking_id`,
  `tracking_id_aliases`; incident_id = the latest tracking ID); rule 2 = group without one,
  overlapping/adjacent service incidents (`grouped_by_banner`); rule 3 = no banner assigned -> the
  service incident alone. service_id/service_name ';'-joined, regions/location_raw = union, severity
  max, start min, end max, title = the group's own (root) banner, latest version in the window.
  `noncontiguous` = the outage envelope has gaps between its observed intervals; `advisory` = only
  Information cells. Each cells row starts its description with `Outage: <incident_id>`.
- time_source = snapshot. Start/end are polling bounds: the true start lies between the previous valid
  snapshot and first_seen, the true end between last_seen and end_time. time_flags starts with
  `poll_<n>h` = the larger bound in hours from the actual spacing; `start_poll_<n>h` + `end_censored`
  when the end is not bounded; `missed_poll` when a bound exceeds the regular cadence (1 h until Nov
  2020, 3 h after) by > 30 min (e.g. 2018-04-06 AAD: 11:00 shown, 12:00 absent, 13:00 Good -> poll_2h;
  missed_poll, previously labelled poll_3h).
- Output is deterministic (identical with PYTHONHASHSEED=1 and 2; keys, regions, flags and IDs sorted).

## Counts per start year
| year | outages | rule 1 | rule 2 | rule 3 | service incidents | services | outages poll_1h / 2h / 3h |
|---|---|---|---|---|---|---|---|
| 2017 (from Nov 22) | 2 | 0 | 2 | 0 | 6 | 6 | 2 / 0 / 0 |
| 2018 | 107 | 0 | 74 | 33 | 370 | 86 | 106 / 1 / 0 |
| 2019 | 49 | 0 | 48 | 1 | 212 | 75 | 49 / 0 / 0 |
| 2020 | 25 | 0 | 24 | 1 | 169 | 64 | 25 / 0 / 0 |
| 2021 | 20 | 0 | 20 | 0 | 44 | 34 | 0 / 0 / 20 |
| 2022 | 20 | 1 | 17 | 2 | 52 | 32 | 0 / 0 / 20 |
| 2023 | 16 | 15 | 0 | 1 | 255 | 153 | 0 / 0 / 16 |
| 2024 | 15 | 15 | 0 | 0 | 172 | 141 | 0 / 0 / 15 |
| 2025 (to Apr 30) | 4 | 4 | 0 | 0 | 33 | 23 | 0 / 0 / 4 |
| total | 258 | 35 | 185 | 38 | 1313 | | |

Outages: 108 of 258 have more than one service (max 144, VLB8-1Z0 West Europe networking 2023-06-16);
duration median 3 h, 75% 6 h, max 87 h. Severity: Warning 196, Information 56 (`advisory`), Critical 5,
Error 1. Service incidents: duration median 3 h, max 70 h.

## Changes from the review
- No page-order threading: 2018-04-26 Traffic Manager (12:46) and App Service Canada Central (12:05)
  are separate outages; 2018-05-30 USGov Virginia VMs and App Service portal experience are separate.
- 8LS6-1B8 -> PLP3-1W8 (East US 2, 2025-01-09, same title and start, continuing cells) is one outage
  `azure-dashboard:PLP3-1W8` with alias 8LS6-1B8 (was two).
- 2022-08-30 Ubuntu 18.04 DNS: the China / Government banners refer to the main one; one outage of 10
  services (was 10 ambiguous rows).
- 1K80-N_8 and CrowdStrike 1VT1-LX0 (which says it is separate) stay separate.
- Rule 3 is now 38 (was 35 with page-order threading): concurrent banners with no content link, e.g.
  2018-05-03 "Investigating Alerts - Networking - West Central US" and "Mitigation in place -
  Multiple Services - West Central US" (only one states a start), Key Vault 2022-11-02 under three
  tracking IDs (public / China / Government).

## Validation (cloud_rebuild/sources/azure_validate.py)
- Matching: exact tracking ID (incl. aliases) first; else time overlap ±1 h with the dashboard bounds,
  never with an outage carrying a different tracking ID, sharing a region when both have regions;
  "supported" when the outage's services/title share words with the incident title or a dashboard
  service is named in its text; otherwise only a time-overlap candidate (not a confirmed match).
- vs azure_status_history, 2017-11-22 - 2020-04-22: of 166 history incidents with a start, 121 have a
  supported dashboard outage, 6 only a time-overlap candidate, 39 none. 153 of 166 dashboard outages in
  the period are confirmed by a history incident, 3 more only overlap one in time. Confirmed matches:
  dashboard first_seen - history start median +2.75 h (10%: +1.1 h, 90%: +10 h); dashboard end -
  history end median +1.3 h (10%: 0, 90%: +2.4 h).
- vs azure_pir_history (tracking ID / supported / candidate / none): 2020 0/21/1/15, 2021 0/21/0/11,
  2022 1/17/1/5, 2023 10/0/0/3, 2024 9/0/0/5. The dashboard fills May 2020 - Nov 2024 only partly
  (2021-2022: 20 outages a year, about two thirds of the PIR incidents).
- Known incidents: AAD 2020-09-28 (official 21:25 - 00:23): "Azure Active Directory", Non-Regional,
  23:00 - 04:00 (the 22:00 snapshot was still Good). MFA 2018-11-19: 07:00 - 21:00 (04:39 - 18:38). DNS
  2019-05-02: 21:00 - 00:00 (19:29 - 22:35), only a time-overlap candidate (Network Infrastructure).
  LN01-P8Z 2021-03-15: 3 services, 21:00 - 12:00. NMB2-ND0 2 services; VSG1-B90, VN11-JD8 (49 services),
  1K80-N_8 (136 services, 00:00 - 06:00 on 07-19; the later CrowdStrike row is no longer counted),
  PLP3-1W8 (16 services) by tracking ID. first_seen is 1.9 - 6.7 h after the official start.

## Limitations
- Polling bounds only (1 h until Nov 2020, 3 h after); short events between polls are missed.
- Shows what Azure chose to mark on the public dashboard; many incidents were communicated only via
  Service Health, especially 2021-2022.
- Grouping depends on banner content: 38 service incidents could not be attributed and stay alone;
  Azure sometimes posts one event as several banners that never reference each other.
- A cell that flaps gives two service incidents; within one banner group they join only if they
  overlap or touch.
