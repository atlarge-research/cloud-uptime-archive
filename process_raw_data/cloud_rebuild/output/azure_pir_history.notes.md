# azure_pir_history

Azure status history as pulled once from the history API (`cloud_rebuild/sources/azure_pir_history.py`).

## What this list is
- The same posting stream as the status history page, not a curated selection: from the list's start
  (2019-11-20) to Apr 2020, all 18 history posts are in this list with identical text, times and
  regions (the 4 other history posts of Nov 2019 are older than the list's first entry). It also holds
  non-RCA posts ("Mitigated" statements: 9 of 37 in 2020, 10 of 32 in 2021, 3 of 24 in 2022). What it
  lacks are posts Azure removed later (CMT9-L_0: "This message will be removed once we publish the
  final PIR").
- What differs over time is Azure's posting policy: status-page posts drop from ~90 a year (2018,
  history page) to 37 (2020), 32 (2021), 24 (2022), 13 (2023), 14 (2024); other incidents went to
  Service Health only, which is not archived. Per-year counts here reflect that policy, not reliability.

## Input and coverage
- Nov 2024 pull: `azure_descriptions.parquet` (127 rows) + 13 raw pages `azure history data/`;
  May 2025 pull: `upto_may_2025/azure_provider.parquet` (108 rows) + 11 raw pages `azure history 2025/`.
  The stage fails if an input is missing, if a raw page has a post block that was not read, or if a
  parquet row does not give exactly one post: all 470 posts from the 26 inputs are read.
- Deduplicated by tracking ID (all 132 posts have one): May 2025 before Nov 2024 (later text), raw
  page before parquet row of the same pull. 103 posts are in both pulls, 24 only in Nov 2024 (the May
  2025 pull stops at May 2020), 5 only in May 2025.
- 132 incidents, start 2019-11-20 - 2025-03-18. By start year: 2019: 4, 2020: 37, 2021: 32, 2022: 24,
  2023: 13, 2024: 14, 2025: 4, no start: 4.

## Rules
Same parsing as azure_status_history (`azure_common`): times from the impact section (customer-impact
headings first, "and until", one-sided dates, several windows, explicit end phrases incl. "At HH:MM
<zone> ... reverted to normal", CST only when defined); regions title-first with explicit region
lists, body corrections only with an impact statement, negations, metro exclusion and count
extensions; same scope rules incl. `cloud_wide`. Pointer notices without impact time get
`superseded_notice` and scope unspecified (none in this file). `incident_id` = `azure:<tracking ID>`.
first_seen/last_seen are empty (no snapshots).

## Quality
- 4 without start (CrowdStrike 2024-07-19 has no time; 3 Azure China posts with plain "CST"); 1 more
  without end (ZKP4-NSG, start-only sentence). 0MMR-5V0 now ends 08:50 UTC ("At 16:50 CST ... reverted
  to normal"); 1LG8-1X0 has its 9 listed US regions (multi_region).
- location_source: title 47, text 17, none 68. scope: regional 44, multi_region 28, global 4,
  unspecified 56. Flags include regions_from_text_list 2, title_body_inconsistent 1 (PKJ8-TTZ: title
  "Azure Data Factory V2 - West Europe", body the global ARM incident - Azure's own inconsistency).
- Twin posts by Azure (one event, two posts) stay two rows: 4LRL-V8G / 4VWK-LPZ (Cognitive Services
  public / Gov, same window), 8V39-P9Z / PKJ8-TTZ (ARM). Event counts should allow for this.
- The 37 incidents also in azure_status_history have identical start, end, regions and scope there.

## Comparison with azure_status_history (overlap periods; by tracking ID, a time match only where the
history post has no tracking ID)
- Nov 2019 - Apr 2020: 22 history incidents, 18 in this list (the 4 others start before 2019-11-20,
  the list's first entry); 20 PIR incidents, 18 in the history snapshots.
- Jul 2024 - Apr 2025: 19 history incidents, 18 in this list (missing: CMT9-L_0, removed by Azure);
  15 PIR incidents, all 15 in the history snapshots.
- The parent combines the two files into one release file; same tracking ID = same row.

## Comparison with azure_dashboard (outages) and known incidents
- Matching (azure_validate.match): exact tracking ID (incl. dashboard aliases) first; else time
  overlap ±1 h with the dashboard bounds, never with an outage carrying a different tracking ID,
  sharing a region when both have regions; "supported" when services/title words agree, otherwise
  only a time-overlap candidate.
- Per year (tracking ID / supported / candidate / none): 2019 0/2/1/1, 2020 0/24/2/11, 2021 0/24/0/8,
  2022 1/19/2/2, 2023 10/0/0/3, 2024 9/0/0/5, 2025 2/0/0/2. Banners carry tracking IDs from 2022 on.
- Known incidents: SM79-F88 (2020-09-28), LN01-P8Z (2021-03-15), NMB2-ND0 (2022-06-07), VSG1-B90
  (2023-01-25), VN11-JD8 (2023-02-07), 1K80-N_8 (2024-07-18), PLP3-1W8 (2025-01-08) match to the minute.
  YKYN-BWZ (Oct 2025) is after the pulls. The list calls SM79-F88/LN01-P8Z/VSG1-B90 global; the posts
  do not say so explicitly, so scope is unspecified or derived from the regions named.

## May 2020 - Nov 2024: what a user can and cannot conclude
What exists for this window:
- azure_status_history: nothing (no history.html snapshots 2020-04-21 15:00 - 2024-07-09 18:00; the
  page shows ~90 days, so posts from about 2024-04 on are present again).
- azure_pir_history: 103 posts with start 2020-05 - 2024-11, all with a tracking ID; 84 RCAs/PIRs, 19
  "Mitigated" statements. Azure's own text windows, minute precision. 52 of 103 name regions. Scope:
  unspecified 41, regional 36, multi_region 22, global 4. By year: 2020 (May-Dec) 21, 2021 32,
  2022 24, 2023 13, 2024 13.
- azure_dashboard: 112 outages, of them 29 banner-only (no icon changed) and 14 advisories; polling
  1 h until 2020-11-16, then 3 h. 67 match a PIR post (19 by tracking ID - available from Oct 2022 -,
  48 by services/title), 5 only overlap one in time, 40 match none (dashboard-only, incl. banner-only).
  Dashboard banners carry text too (written starts), so the PIR list is not the only text source.

Can conclude:
- Which broadly communicated Azure incidents happened, with Azure-stated UTC impact windows and, for
  about half, named regions; how they overlap in time and across regions.
- For dashboard-visible incidents, which services and region columns Azure marked, with polling bounds.
- Lower bounds ("at least N publicly posted incidents touching region R").

Cannot conclude:
- Incident totals, rates or trends: the per-year counts follow Azure's status-page / PIR policy; most
  incidents went to Service Health only (not archived). Not comparable with 2017-2019
  (azure_status_history 2018: 88) or with the AWS/GCP feeds.
- Per-region frequency: empty regions means "not stated", not global.
- A combined count: PIR + dashboard double-count the same events (match by tracking ID / overlap).
- True start or impact footprint from the dashboard: its start lags the PIR start by up to ~15 h; its
  regions are marked columns, often "all regions" for global services.
- "No incident" from an empty month: months empty in both sources (2022-12, 2023-04, 2023-05, 2023-11,
  2023-12, 2024-05) are not proof that nothing happened.
- Posts that Azure removed before the Nov 2024 / May 2025 pulls cannot be recovered for this window.

## Phase 2: severity, precision, impacts
- `severity` is "" for every post: Azure posts carry no level. azure_incidents takes it from a matched
  dashboard outage (`severity_from_dashboard`).
- `start_precision_min` / `end_precision_min` = 1 when the time was parsed from the text (all Azure text
  times are stated to the minute, even when "approximately"), NA when there is no such time.
- `output/azure_pir_history_impacts.parquet`: one row per post region (region "" when none), service "" (posts have
  no service field), the post's times and precision, evidence `post`. 231 rows.

## Phase 3: has_review, review_url, source_id
- `has_review`: True when the post is a post-incident review - its title says so ("RCA - ...", "Post
  Incident Review (PIR) - ...", "Preliminary PIR", "... - Preliminary RCA") or it has the PIR section
  "What went wrong and why?" (`azure_common.review_info`). The review text itself is in `description`
  (the archived post). A final title that is still preliminary gets `preliminary_review` (0 rows: every
  preliminary review in the archive was later replaced by its final version, which is what the row keeps).
  Status updates ("... - Mitigated", "Active - ...") are False.
- `review_url`: only an event-specific link, `https://azure.status.microsoft/en-us/status/history/?trackingId=<ID>`,
  when the post has a tracking ID; "" otherwise (posts before Sep 2019 have no ID; there is no
  event-specific link for them). Azure's live history keeps about 5 years, so older tracking-ID links
  may no longer resolve (or show an empty page) - the review text is in the `description` column.
- 108 of 132 posts are reviews, all with a tracking-ID link. By start year: 2019: 4, 2020: 28, 2021: 22,
  2022: 21, 2023: 13, 2024: 13, 2025: 4.
- Spot check (10 random reviews in azure_incidents): all are RCAs / PIRs with root cause and next
  steps (e.g. BS81-390, ZLXD-HT8, YKDK-TT8, CNF4-N_0 with tracking-ID links; 2018 RCAs "Networking - UK
  West", "Storage - North Central US" without a link). 4 reviews are found by text only ("... -
  RCA" titles, and one "Mitigated - ..." statement with a "What went wrong and why?" section).
- Impacts: `source_id` = the post id (`azure:<id>`) on every row of this file.

## Limitations
- One-off pulls: no first/last seen, no edit history; only posts the API still listed.
