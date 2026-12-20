# azure_status_history

Incidents posted on the Azure status history page, rebuilt from the hourly `history.html` snapshots
(`cloud_rebuild/sources/azure_status_history.py`, helpers in `azure_common.py`).

## Input and coverage
- 8888 distinct versions / 27926 snapshots: 8881 versions parsed, 6 invalid (no history section: the
  generic status page or the dashboard served under history.html; 8 snapshots), 1 genuinely empty
  history section (1 snapshot), 0 absent. Invalid snapshots are unavailable observations: they
  neither end nor link posts.
- Old site (azure.microsoft.com) 2017-11-22 - 2020-04-21 15:00: the page lists posts of roughly the
  last 90 days, so the first snapshot also brings posts back to Oct 2017. New site
  (azure.status.microsoft) 2024-07-09 18:00 - 2025-04-30; again ~90 days, so 2024 rows start
  2024-04-19 (QS3K-BPZ) and 2024 is a partial year. No history.html snapshots from 2020-04-21 15:00 to
  2024-07-09 18:00 (see azure_pir_history / azure_dashboard).
- Two layouts (old `h2` month + `div.small-1` day + `div.small-11`; new `div.incident-history-item`
  with MM/DD/YYYY date and its own tracking-ID element). Tracking IDs ("(Tracking ID DMP0-HT8)") are
  split off titles and never end up in a location.
- 199 incidents. By start year: 2017: 13, 2018: 88, 2019: 62, 2020: 14, 2024: 12, 2025: 5, no start: 5.
  (The checks report counts by start-or-first_seen year; the notes count by start year.)

## Two eras in one file - do not compare their counts
- 2017-11 - 2020-04: Azure posted (almost) everything on the status page, small single-service
  incidents included (2018: 88 incidents, about half of them RCAs).
- 2024-04 - 2025-04: the page carries broadly communicated incidents with a post-incident review
  (12 + 5). Azure moved most incidents to Service Health (not archived) from about 2019/2020 on:
  status-page posts per year drop from ~90 (2018) to 37 (2020), 24 (2022), 13 (2023) (see
  azure_pir_history, the same posting stream).
- Per-year counts in this file reflect Azure's posting policy, not reliability; 2018 vs 2024 is not a
  trend. Empty regions mean "not stated", not global.

## Rules
- Versions of a post are linked over the valid snapshots: same tracking ID; else same post date +
  normalised title (RCA/PIR prefixes and status words such as "- Mitigated", "- Applying
  Mitigation", "Active -" dropped); else an in-place edit only with evidence beyond date and order
  (compatible parsed impact windows, overlapping within 2 h; or, with no window on one side, shared
  title words / title regions or a similar impact paragraph). A post whose date changed with the edit
  needs the same normalised title and overlapping windows. Never across different tracking IDs. An
  unrelated replacement on the same date is a new incident (e.g. 2018-10-24 "Azure Machine Learning
  Studio Web Service" is no longer absorbed by "Networking in West US").
- Pointer / superseded notices without an impact time ("Communications will be posted in a separate,
  updated message", "further updates ... under tracking ID R6Y4-7WG", "This communication has now been
  closed") are merged into the post they point to (tracking ID named, else the only same-date post
  sharing a title region or word; text kept as "Superseded notice: ...", flag `merged_notice` on the
  target, 2 cases: 2018-01-15 West US, 2018-11-28 SQL -> Storage West US 2); otherwise flagged
  `superseded_notice` with scope unspecified (2: 2018-10-24 ML Studio, 2019-01-05 North Europe).
- Then incidents are merged (group-level union: at most one tracking ID per group) when their final
  texts give the same start and either one replaced the other within 2 days without being shown
  together, or the ends agree and one was re-posted within 30 days / under the same title, or the
  impact paragraphs are near-verbatim copies (similarity >= 0.85) even when shown together ("Metrics
  Missing - Germany" = "Virtual Machines - Metrics Unavailable"; the other title is kept in the
  description as "Also posted as: ..."). 5 incidents carry `merged_reposts`.
- Final title/description = latest snapshot containing the incident; first_seen/last_seen = first/last
  snapshot. `incident_id` = `azure:<tracking ID>` or `azure:<post date>:<title slug>`.
- Times (time_source=text) from the impact section: "Customer impact" / "Summary of impact" / "Impact
  Statement" / "What happened?" headings first, then a generic "Summary...:" heading, else the whole
  text (`time_outside_summary`). Cause/background timestamps are not impact starts: bare "At HH:MM"
  counts only in a sentence about impact (RCA South Central US 2018-09-04: "At 08:42 UTC, lightning
  caused ..." is skipped, "Customer impact began at approximately 09:29 UTC" is the start). Handled:
  "Between A and B", "and until", dates on either side, "(approx.)" after time/zone/date, MM/DD/YYYY,
  several windows ("and again between", "and also C to D" -> first start to last end,
  `multiple_windows`, plus `disjoint_windows` if there is a gap), later windows of the same section
  within 72 h (`extended_window` / `disjoint_windows`), an explicit end after a start-only sentence in
  the same paragraph ("fully restored at 17:39 UTC", "full mitigation was not until ...",
  `end_from_restore_phrase`), or "At HH:MM <zone> ... reverted to normal / was mitigated" anywhere in
  the section (0MMR-5V0: "At 16:50 CST the traffic conditions reverted to normal state").
- A date written on one endpoint stays with it; the other endpoint takes it, and an end clock before
  the start then means the next day (`end_date_inferred`, or `crosses_midnight` when the only date is
  written after the end). Missing years come from the other endpoint with a Dec -> Jan rollover only
  (`year_inferred`), else from the post (`year_from_post`); missing date -> post date
  (`date_from_post`). Never "+12 h". Fixed offsets PST/PDT/EST/EDT/CET/CEST and explicit "(UTC+8)";
  "CST" only when the post defines it as UTC+8 / China Standard Time, else no time (`ambiguous_tz_CST`).
- If the final text cannot give both bounds, the latest earlier version of the same post with a
  compatible window (start within 1 h) supplies the missing end (`end_from_earlier_version`) or both
  (`times_from_earlier_version`); title and body stay those of the final version.
- Regions: gazetteer (public, Gov, China, Germany sovereign + variants, "Australia East/Southeast",
  "West and South India"; "East US metro locations" are edge metros, not regions) on the final title
  (location_source=title); an explicit list in the text ("impacted customers in the following US
  regions: ...") when the title names none or a subset (`regions_from_text_list`, e.g. 1LG8-1X0: 9 US
  regions); the impact paragraph instead when it names regions, does not contain the title's and
  states an impact (a correction; `title_region_corrected_by_text`, e.g. Service Bus 2018-10-08: title
  "East US", text "East US 2 and West US"; a pointer notice is no correction); title + text when the
  title gives a count or says multiple regions (`regions_extended_from_text`); else the impact
  paragraph (text), else earlier titles. Regions the text says were not impacted are dropped
  (`region_negated_in_text`, 2018-04-15: "customers using ARM in Australia East were not impacted").
  A title region with a body that names none and speaks of all/multiple regions or "globally" is
  flagged `title_body_inconsistent` (PKJ8-TTZ, in azure_pir_history). scope: explicit wording first; "all/the Azure China
  (Government) regions" = multi_region (`cloud_wide`, no codes invented for unnamed regions), not
  global; "worldwide"/"globally"/"across all regions" = global; else multi_region if > 1 region,
  regional if one region in a title, otherwise unspecified. Post-date problems from the page
  (`post_month_mismatch`, `bad_post_date`) are copied to time_flags (none occur).
- service_id/service_name are empty: the titles have no reliable service field.

## Quality
- 5 incidents without start (3 posts without any time, 2 of them `superseded_notice`; 2 Azure China
  posts with plain "CST").
- Flags: approximate 18, converted_tz 10, year_inferred 7, multiple_windows 6, disjoint_windows 6,
  cloud_wide 6, extended_window 5, merged_reposts 5, merged_notice 2, superseded_notice 2,
  regions_from_text_list 2, end_from_restore_phrase 2, title_region_corrected_by_text 1,
  region_negated_in_text 1, regions_extended_from_text 1, date_from_post 1.
- location_source: title 94, text 19, none 86. scope: regional 83, multi_region 38, global 2,
  unspecified 76. scope comes from the wording: some multi_region rows name 0 or 1 region
  ("multiple regions"), some unspecified rows name one region in the text only.
- Twin posts by Azure itself (one event posted twice) stay two rows (see azure_pir_history).
- Deterministic: identical output with PYTHONHASHSEED=1 and 2.
- Not merged, for manual confirmation: 2018-05-30 "App Service - Portal Experience" (21:46 - 22:50) and
  the 2018-05-31 RCA "App Service - Service Management Issues" (21:14 - 22:50 on 05-30): same symptoms
  and end, but the RCA backdates the start, so the rules keep them apart.

## Comparison with the published files (Azure rows)
- 2018: published 119 rows (110 distinct starts); rebuilt 88 (start year 2018). 97 published rows have a
  rebuilt incident with the same start (±5 min); 86 of 88 rebuilt starts are in the published file.
  The rest are old bugs: partial versions of one post kept twice, the 2017-12-13 post dated
  2018-12-13, EST/EDT posts shifted by the time-zone bug (published 03:30 vs 10:30 UTC for "06:30
  EDT"), 106/211 published locations "Multi-region"/"global"/"all".
- 2019: published 78 / rebuilt 62; 62 published rows matched, 58/62 rebuilt found. 2020: 14 / 14; 9
  matched (published has EST times as UTC, two "MSA Login Failures" rows dated 2020-05-21, locations
  like "Networking Issue in South Central US (Tracking ID DMP0").
- Known incidents (tests/known_incidents.csv): MFA 2018-11-19, DNS 2019-05-02, Central US 2024-07-18,
  East US 2 2025-01-08 match to the minute. The list calls MFA and DNS global; the posts do not say
  so, so scope stays unspecified.

## Phase 2: severity, precision, impacts
- `severity` is "" for every post: Azure posts carry no level. azure_incidents takes it from a matched
  dashboard outage (`severity_from_dashboard`).
- `start_precision_min` / `end_precision_min` = 1 when the time was parsed from the text (all Azure text
  times are stated to the minute, even when "approximately"), NA when there is no such time.
- `output/azure_status_history_impacts.parquet`: one row per post region (region "" when none), service "" (posts have
  no service field), the post's times and precision, evidence `post`. 285 rows.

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
- 127 of 199 posts are reviews; 45 of them have a tracking-ID link (82 old RCAs have none). Reviews by
  start year: 2017: 8, 2018: 41, 2019: 51, 2020: 10, 2024: 13, 2025: 4.
- Spot check (10 random reviews in azure_incidents): all are RCAs / PIRs with root cause and next
  steps (e.g. BS81-390, ZLXD-HT8, YKDK-TT8, CNF4-N_0 with tracking-ID links; 2018 RCAs "Networking - UK
  West", "Storage - North Central US" without a link). 4 reviews are found by text only ("... -
  RCA" titles, and one "Mitigated - ..." statement with a "What went wrong and why?" section).
- Impacts: `source_id` = the post id (`azure:<id>`) on every row of this file.

## Limitations
- Only what the page showed while snapshotted (old site ~90 days, so nothing is lost at hourly cadence).
- Without tracking IDs, a post re-created with a new title, a new date and an unrelated-looking window
  stays a separate incident; posts with the same window shown side by side under different titles
  stay separate unless their texts are near copies.
- Times are Azure's own (often "approximately"); end missing when no version gives one.
