# azure_dashboard

Incidents reconstructed from the status icons of the Azure status dashboard
(`status-dashboard.html` snapshots; `cloud_rebuild/sources/azure_dashboard.py`).

## Input and coverage
- 43257 distinct versions, 64998 snapshots, 2017-11-22 - 2025-04-30, all years. Cadence: hourly until
  2020-11-16, then every 3 h (three snapshots within 2 minutes). Gaps > 3.5 h: 12 (longest
  2018-08-26 23:00 - 2018-08-29 08:00). 1 version without status tables (treated as a missing snapshot).
- Grid per geography tab (`table.region-status-table`, `data-zone-name`): rows = services, header
  cells = regions. Cell labels Good / Information / Warning / Error (2017-2019) / Critical (2021+) /
  Not available / Blank. Non-Good = Information, Warning, Error, Critical.
- The "*Non-Regional" column repeats in every geography table and the 2020+ "Impacted services" block
  repeats rows; cells are a set keyed by (service, column) so each is counted once. The 2023+
  `current-impact` table is skipped (duplicate of the geography tables). One 2022-08-31 version has
  German header cells ("Australien, Osten"); they map to the same region codes.
- Banners above the grid (`div.status-alert` old site, `div.incidents` new site, with a
  `<meta name="Tracking ID">` from 2022) are captured: level, title, tracking ID, text.

## Rules
- Parse each version once (lxml, 20 processes, regex pre-check to skip all-Good pages without
  banners); cached in `$CUA_WORK/azure_dashboard_states_v3.parquet`.
- Intervals per (service, column, level) walking all snapshots: start = first snapshot showing it,
  end = first later snapshot not showing it. If that snapshot is > 3.5 h after the last one showing it
  (archive gap), end = last snapshot showing it + `snapshot_gap` (0 cases).
- Incident = per service, overlapping or adjacent intervals across columns and levels.
  severity_raw = highest level (Information < Warning < Error = Critical); regions = all columns that
  are regions (codes; "Non-Regional", "US Gov Non-Regional", "China Non-Regional" stay in
  location_raw only, `some_columns_not_regions`); location_source = dashboard_cell; scope =
  multi_region if > 1 region, regional if 1, unspecified if only non-regional columns.
  incident_id = `azure-dashboard:<service slug>:<start snapshot>`.
- No cross-service grouping: one outage often lights up many rows (143 service incidents overlap 1K80-N_8,
  Central US 2024; 49 overlap VN11-JD8, 2023). The rows share the same start snapshot and banner, but services also
  have independent concurrent issues, and grouping by time overlap chains unrelated events in busy
  periods. Users who want outage-level counts can group rows with the same start_time
  (column "dashboard_start_snapshots" below) or by the banner tracking ID in the description.
- description = "Dashboard: <service>: <level> in <columns>" + every banner shown while the incident
  was on the dashboard (latest version of each; all 1320 incidents had at least one; 455 had several,
  so the banner is context, not proof of attribution).
- time_source = snapshot. Start/end are polling bounds: the true start lies between the previous
  snapshot and first_seen, the true end between last_seen and end_time. time_flags starts with
  `poll_1h` / `poll_3h` / `poll_gt3h` from the actual spacing (max of first_seen - previous snapshot,
  end - last_seen).

## Counts per start year
| year | incidents | start snapshots | services | poll_1h | poll_3h | Information | Warning | Error/Critical |
|---|---|---|---|---|---|---|---|---|
| 2017 (from Nov 22) | 6 | 2 | 6 | 6 | 0 | 4 | 2 | 0 |
| 2018 | 370 | 114 | 86 | 369 | 1 | 40 | 330 | 0 |
| 2019 | 213 | 79 | 76 | 213 | 0 | 27 | 185 | 1 |
| 2020 | 169 | 46 | 64 | 169 | 0 | 31 | 138 | 0 |
| 2021 | 44 | 22 | 34 | 0 | 44 | 5 | 35 | 4 |
| 2022 | 52 | 25 | 32 | 0 | 52 | 4 | 48 | 0 |
| 2023 | 255 | 20 | 153 | 0 | 255 | 3 | 252 | 0 |
| 2024 | 178 | 22 | 147 | 0 | 178 | 9 | 163 | 6 |
| 2025 (to Apr 30) | 33 | 10 | 23 | 0 | 33 | 1 | 32 | 0 |

Durations (end - start): median 3 h, 75% 6 h, max 70 h.

## Validation
- vs azure_status_history, 2017-11-22 - 2020-04-22: 127 of 168 history incidents with a start time
  (76%) have an overlapping dashboard incident (time overlap ±1 h, sharing a region when both have
  regions); 602 of 658 dashboard incidents (91%) overlap a history incident (time only when either
  side has no region, so this is an upper bound). Dashboard first_seen - history start: median +2.75 h
  (10%: +0.9 h, 90%: +14 h); dashboard end - history end: median +1.3 h (10%: 0, 90%: +2.5 h). The
  dashboard turns red late and green late, as expected from hourly polling plus manual updates.
- vs azure_pir_history: 2020 22/37, 2021 21/32, 2022 18/24, 2023 9/13, 2024 8/14 PIR incidents have an
  overlapping dashboard incident. The dashboard fills May 2020 - Nov 2024 only partly: 2021-2022 have few
  dashboard events (22-25 start snapshots/year), about two thirds of the PIR incidents.
- Known incidents: AAD 2020-09-28 (official 21:25 - 00:23): one incident "Azure Active Directory",
  Non-Regional, Warning, first_seen 23:00, end 04:00 (the 22:00 snapshot was still Good). MFA
  2018-11-19: 07:00 - 21:00 (official 04:39 - 18:38). DNS 2019-05-02: 21:00 - 00:00 (19:29 - 22:35).
  LN01-P8Z 2021-03-15: 3 services, 21:00 - 12:00. NMB2-ND0, VSG1-B90, VN11-JD8 (49 services),
  1K80-N_8 (143), PLP3-1W8 (18) all present, first_seen 1.9 - 6.7 h after the official start.

## Limitations
- Polling bounds only (1 h until Nov 2020, 3 h after); short events between snapshots are missed.
- Shows what Azure chose to mark on the public dashboard; many incidents were communicated only via
  Service Health, especially 2021-2022.
- "Information" cells (124 incidents) are often advisories rather than outages; filter on
  severity_raw if needed.
- A cell that flaps (shown, gone for one snapshot, shown again) gives two incidents (16 cases with a
  gap <= 3 h between incidents of the same service).
