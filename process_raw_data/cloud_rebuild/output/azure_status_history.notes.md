# azure_status_history

Incidents posted on the Azure status history page, rebuilt from the hourly `history.html` snapshots
(`cloud_rebuild/sources/azure_status_history.py`, helpers in `azure_common.py`).

## Input and coverage
- 8888 distinct versions / 27926 snapshots: 8881 versions parsed, 6 invalid (no history section: the
  generic status page or the dashboard served under history.html; 8 snapshots), 1 genuinely empty
  history section (1 snapshot), 0 absent. Invalid snapshots are unavailable observations: they
  neither end nor link posts.
- Old site (azure.microsoft.com) 2017-11-22 - 2020-04-21: posts of roughly the last 90 days. New site
  (azure.status.microsoft) 2024-07-16 - 2025-04-30: post-incident reviews. No history.html snapshots
  between 2020-04-21 and 2024-07 (see azure_pir_history / azure_dashboard).
- Two layouts (old `h2` month + `div.small-1` day + `div.small-11`; new `div.incident-history-item`
  with MM/DD/YYYY date and its own tracking-ID element). Tracking IDs ("(Tracking ID DMP0-HT8)") are
  split off titles and never end up in a location.
- 201 incidents. By start year: 2017: 13, 2018: 88, 2019: 62, 2020: 14, 2024: 12, 2025: 5, no start: 7.

## Rules
- Versions of a post are linked over the valid snapshots: same tracking ID; else same post date +
  normalised title (RCA/PIR prefixes and status words such as "- Mitigated", "- Applying
  Mitigation", "Active -" dropped); else an in-place edit only with evidence beyond date and order
  (compatible parsed impact windows, overlapping within 2 h; or, with no window on one side, shared
  title words / title regions or a similar impact paragraph). A post whose date changed with the edit
  needs the same normalised title and overlapping windows. Never across different tracking IDs. An
  unrelated replacement on the same date is a new incident (e.g. 2018-10-24 "Azure Machine Learning
  Studio Web Service" is no longer absorbed by "Networking in West US").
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
  `end_from_restore_phrase`).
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
  "West and South India") on the final title (location_source=title); the impact paragraph instead
  when it names regions and does not contain the title's (a correction; `title_region_corrected_by_text`,
  e.g. Service Bus 2018-10-08: title "East US", text "East US 2 and West US"); title + text when the
  title gives a count or says multiple regions (`regions_extended_from_text`); else the impact
  paragraph (text), else earlier titles. scope: explicit wording first; "all/the Azure China
  (Government) regions" = multi_region (`cloud_wide`, no codes invented for unnamed regions), not
  global; "worldwide"/"globally"/"across all regions" = global; else multi_region if > 1 region,
  regional if one region in a title, otherwise unspecified. Post-date problems from the page
  (`post_month_mismatch`, `bad_post_date`) are copied to time_flags (none occur).
- service_id/service_name are empty: the titles have no reliable service field.

## Quality
- 7 incidents without start (5 posts without any time, e.g. "This communication has now been
  closed"; 2 Azure China posts with plain "CST"); 1 more without end.
- Flags: approximate 18, converted_tz 10, year_inferred 7, multiple_windows 6, disjoint_windows 6,
  cloud_wide 6, extended_window 5, merged_reposts 5, title_region_corrected_by_text 2,
  end_from_restore_phrase 1, regions_extended_from_text 1, date_from_post 1.
- location_source: title 96, text 19, none 86. scope: regional 85, multi_region 37, global 2,
  unspecified 77.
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

## Limitations
- Only what the page showed while snapshotted (old site ~90 days, so nothing is lost at hourly cadence).
- Without tracking IDs, a post re-created with a new title, a new date and an unrelated-looking window
  stays a separate incident; posts with the same window shown side by side under different titles
  stay separate unless their texts are near copies.
- Times are Azure's own (often "approximately"); end missing when no version gives one.
