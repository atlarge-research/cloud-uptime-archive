# azure_incidents + azure_impacts (combined Azure release files)

`cloud_rebuild/sources/azure_incidents.py`, stage `azure_incidents` (run after azure_status_history,
azure_pir_history and azure_dashboard). Per-row `source` stays azure_status_history /
azure_pir_history / azure_dashboard. See the three source notes for parsing rules and caveats.

## Rules
1. Posts are the primary rows: azure_status_history (199) + azure_pir_history (132), deduplicated by
   incident_id (37 in both; the history row wins - it has first_seen/last_seen; times, regions and scope
   are identical in both): 294 posts.
2. Each dashboard outage (296) is matched to posts in three steps (`exact_id_matches`, `evidence`,
   `decide`):
   - Exact ID: a tracking ID of the outage (banner ID or alias, 2022+) that is a post's own ID or an ID
     the post declares for itself ("communications ... under Tracking IDs YTGZ-1Z8 (Azure Public),
     7LHZ-1S0 (Azure Government) and YTHP-180 (Azure China)"); an unattributed outage whose candidate
     banners all carry IDs of one post also matches. An ID set pointing to two posts matches neither
     (`possible_match`).
   - Time candidates: post window vs dashboard bounds (previous poll .. end) overlapping within +-6 h,
     compatible location (shared region when both name regions, else the same cloud: public / Gov /
     China / Germany; a post naming "Azure Public / Government / China" is all three), never a post
     whose tracking ID differs from the outage's.
   - Disqualifiers (from the banner text): a stated onset after the post's impact ended (+1 h) or more
     than 24 h before it began; an onset more than 2 h from the post's start without strong title
     agreement (>= 2 shared distinctive title words, all of the post title's words, or a primary
     dashboard service named in the post title - RCAs often revise the onset); an underlying cause
     ("caused by an underlying Storage incident") the post does not mention, unless onsets or titles
     agree strongly. An onset after the banner was shown is ignored as a typo.
   - Support: distinctive words (shared tokenizer `azure_common.words`, region words excluded) shared
     by the post title and the outage / banner titles; the outage's primary services (named in its
     banner title, or its only service) named in the post title (+2); >= 2 post-title words in the
     banner body; banner onset within 30 min of the post's start (+2); a shared region with a cell
     outage counts 1. Other cells of a multi-service outage are downstream and count only 0.5 (never
     enough alone).
   - Decision: exactly one supported candidate, or one with a higher score than all others ->
     `matched_by_time`; otherwise no match and `possible_match:<post ids>` on the outage.
3. Matched posts keep their own times, text and precision. A post without regions takes the matched
   cell outages' regions (location_source dashboard_cell, `regions_from_dashboard`); severity = the
   highest of the matched cell outages (`severity_from_dashboard`); `dashboard_outage:<id>` for every
   matched outage. A matched banner-only outage (no cells) is metadata only: its id is recorded,
   nothing else changes.
4. Unmatched dashboard outages are rows of their own (source azure_dashboard, `dashboard_only`).
5. azure_impacts: posts matched to cell outages get those outages' (service, region) interval rows
   (evidence `dashboard_cell`, own times and polling precision) plus one row per post region that no
   cell covers (service "", the post's times, evidence `post`; 9 posts, e.g. NKRF-1TG: five post regions
   besides a non-regional ARM cell) - no service-region pairs are invented. Posts without cells
   (incl. those with only a banner-only match) get service x post regions (evidence `post`).
   Dashboard-only rows get their outage's rows. metro / subdivision / country are left empty for the
   outputs stage.

## Result
- 355 incidents: 199 azure_status_history, 95 azure_pir_history, 61 azure_dashboard (dashboard-only,
  45 of them banner-only).
- azure_impacts: 4588 rows (4367 dashboard_cell, 221 post); 250 with region "" (non-regional columns or
  no region stated), 221 with service "".
- Posts with a dashboard outage: 220 of 294 (26 by tracking ID, 193 by time and 1 by review window); 200 of them with
  cells (the others matched only banner-only outages: metadata). 235 of 296 dashboard outages are
  attached to a post; 9 remain `possible_match`. 51 posts got regions from the dashboard.
- Severity: degraded 161, informational 50, outage 6, unknown 139 (94 of the 294 posts: no matched cell
  outage; banner-only rows). Start precision: 1 min 289 rows, 60 min 37, ~178 min 24, NA 6.

| start year | posts | with dashboard: by tracking ID | by time / review window | dashboard-only rows | of which banner-only | possible_match |
|---|---|---|---|---|---|---|
| 2017 | 13 | 0 | 2 | 0 | 0 | 0 |
| 2018 | 89 | 0 | 74 | 14 | 13 | 3 |
| 2019 | 63 | 0 | 51 | 14 | 11 | 4 |
| 2020 | 37 | 0 | 26 | 9 | 8 | 1 |
| 2021 | 32 | 0 | 23 | 3 | 3 | 0 |
| 2022 | 24 | 1 | 19 | 4 | 3 | 0 |
| 2023 | 13 | 10 | 0 | 8 | 3 | 0 |
| 2024 | 17 | 11 | 0 | 8 | 4 | 1 |
| 2025 | 5 | 2 | 1 | 1 | 0 | 0 |
| total | 293 + 1 without start | 24 | 196 | 61 | 45 | 9 |

(Year = start, else first_seen; 1 PIR post has neither. A post with both kinds of match is counted
under tracking ID in the overall 26 and under time in the table, hence the small differences.)

- Review fixes: 1V2C-NZ0 (VM / Databricks, 10-29 23:40 - 10-30 06:15) no longer absorbs the West Europe
  Storage outage of 10-30 12:00 (banner: "Starting at 10:17 UTC ... caused by an underlying Storage
  incident"); that outage now belongs to GKXC-PP8 "RCA - Storage - West Europe". Banner bodies now match
  App Service 2018-01-23 ("Active Advisory": App Services service management operations from 20:00 UTC)
  and Portal MSA 2019-07-30 ("Intermittent login issues": logging into the Azure Portal with a Microsoft
  account). 2022-11-02 Key Vault: the public / Gov / China outages join YTGZ-1Z8 through the IDs the PIR
  declares (no dashboard-only Key Vault rows left). Cognitive Services 2019-04-12 and 8V39-P9Z keep
  their own regions and windows (the matched outages are banner-only).
- The 9 remaining `possible_match` rows are the pairs a reviewer judged too generic or wrong
  (Bot Service vs Service Bus North Europe, metrics vs weather, DevTest Labs vs Portal login, Cloud Shell
  vs broad sign-in, Azure Portal 2018-05-23, Portal Australia 2019-04-16,
  West/North Europe 2019-08-23, July 2020 advisory, Portal 2024-07-30 during KTY1-HW8); the former
  "AKS vs Email Alerts" candidate was the Email Alerts RCA banner, now matched to its post. Each may still
  be a duplicate of the post, so the row count is not a lower bound on distinct events.
- Known incidents: 1K80-N_8, PLP3-1W8, VN11-JD8 get their outage by tracking ID; SM79-F88, LN01-P8Z,
  NMB2-ND0, MFA 2018-11-19 and DNS 2019-05-02 by time. DNS 2019-05-02 has no regions in the post and
  takes the Network Infrastructure outage's 32 marked regions (`regions_from_dashboard`; the post
  describes a global DNS problem).

## Phase 3: has_review, review_url, source_id
- `has_review` / `review_url` come from the post (see the source notes): has_review = the post is an
  RCA / PIR (review text in `description`); review_url only the event-specific tracking-ID link (""
  for the 82 old RCAs without an ID). Azure's live history keeps about 5 years, so older tracking-ID
  links may no longer resolve; the review text is in the `description` column. A dashboard review
  banner ("RCA - Azure Email Alerts", 2019-09-26) is matched to its post by the stated impact window
  (`matched_by_review_window`, metadata only) instead of being a dashboard-only row.
- 204 of 355 incidents have a review, 122 with a link. Reviews by start year: 2017: 8, 2018: 41,
  2019: 51, 2020: 28, 2021: 22, 2022: 21, 2023: 13, 2024: 15, 2025: 4; with a link: 2019: 18, 2020: 28,
  2021: 22, 2022: 21, 2023: 13, 2024: 15, 2025: 4. Dashboard-only rows have no review. An Azure incident
  row is already one event (posts and their dashboard outages are merged here), so no further grouping.
- azure_impacts `source_id`: the service incident (cell) id for dashboard_cell rows, the post id for post
  rows, the dashboard outage id for banner-only rows. Never empty; 4588 rows (4367 dashboard_cell, 221
  post).

## Caveats
- Count events with care: Azure's own twin posts (4LRL-V8G / 4VWK-LPZ, 8V39-P9Z / PKJ8-TTZ) stay two
  rows, and the 10 `possible_match` rows may duplicate a post.
- Dashboard-only rows (62, 45 banner-only) have polling bounds, not impact times; their severity is the
  icon level (cell outages) or unknown (banner-only).
- Posts matched to cells carry the cells' service-region pairs plus their own uncovered regions; a post
  region covered by a cell keeps only the cell rows (dashboard times).
- Per-year counts follow Azure's posting policy (see azure_pir_history.notes.md, May 2020 - Nov 2024);
  they are not reliability trends.
- `severity` for posts comes only from the dashboard; `informational` on a post means the matched cells
  were Information icons, not that the post was minor.
