# gcp_status_feed

Source: snapshot `json-feed.html` of status.cloud.google.com, 2150 distinct versions
(Nov 2017 - 26 Apr 2025). Code: `cloud_rebuild/sources/gcp_status_feed.py`, `gcp_common.py`.
Comparison: `python -m cloud_rebuild.sources.gcp_compare <dir with 20xx_fixed_infra_cloud.parquet>`.
Tests: `tests/test_gcp_status_feed.py` (52 tests). Fixtures are 7 trimmed real versions plus
`final_records.json`, which holds the real final records of 11 incidents named in the code review.

## What the feed looks like
- A rolling window: each version holds the incidents that began in the last ~365 days
  (1118 of the 1221 incidents that left the feed did so 361-365 days after `begin`). The
  whole history is rebuilt by merging all versions.
- Old format until 19 Apr 2021: `number` is a counter per service (`cloud-sql/21005` and
  `cloud-networking/21005` both exist), so the key is `<service_key>/<number>`, the same path
  as the old incident URL. New format from 20 Apr 2021: `id` (URL `incidents/<id>`).
- Both formats have one record per product. A multi-product outage is several records
  (old format) or one `service_key=zall` record with several `affected_products` (new format).
- Location fields (`currently_/previously_affected_locations`, `updates[].affected_locations`)
  exist only from 25 Mar 2022. They were not filled in for older incidents that were still in the feed.
- The feed text contains no real HTML. Some `<...>` are placeholders (`<your_project>`) and
  some `<` / `>` are comparisons (`version < 2.1`).

## Rules
- incident_id: the new-format `id`, or `<service_key>/<number>` for old-format records. At the
  format switch the 132 records in the last old version and the first new version match 1:1 on
  (begin, service_name). Those 132 keep their old key (e.g. `zall/20013`). `link_eras()` raises
  an error giving both versions' snapshot times if the switch is not clean or a match is ambiguous.
- Merge: fields come from the latest version that holds the incident. first_seen/last_seen are
  the first/last snapshot that holds it. `begin`/`end` are often revised after the event; the
  final value is kept.
- **Merged posts**: 19 records whose title or newest update is GCP's template "This incident is
  being merged with an existing incident ... <url>" are dropped. All 19 targets are present.
  The target gets `merged_from:<child id>` in time_flags; its times and text are not changed.
  If the target were missing, the child would be kept and flagged `merged_target_missing`.
  The 19 children: 2 in 2022-05 -> 4Qvmd4q81VnA9RirCMqV, 2Hd52dn3 -> eWat683p, Lvd7FBrP -> fc7GCA6k,
  tNca2hH1 -> pNGXL7ec, Je11MRGk -> 5DLSHVRM, hGG6Cfq3 -> zpBMVGTU, BWK7QzFB -> dS9ps52M,
  7 on 2023-06-13 -> VuCtCwkRXueAyusvrXfG, 2 -> QGLbjf9r, agVmSRSd -> TzTbUF4s, eRgqHQLk -> PtQCvMMd.
  Other cross-links ("linked to a single Google incident", "please refer to <url>") are not merged.
- start/end = `begin`/`end` (ISO with Z/+00:00) -> UTC, time_source=`feed`. A timestamp with no
  offset raises an error; none were seen.
- Notifications: first_notification = the earliest of `created` and the update `when` times;
  last_notification = the latest update `when`. `created`/`modified` are used only when there
  are no updates. So last >= first always holds. `modified` is not used when updates exist
  because it moves on later edits. Updates can be backdated, i.e. their `when` is before `created`.
- title = `external_desc`. description = all updates oldest first, each prefixed
  `[YYYY-MM-DD HH:MM UTC]`. Text cleanup uses `html.parser`: only real HTML tags are dropped and
  entities are decoded. Other `<...>` and lone `<` / `>` are kept verbatim.
- severity_raw = `severity`. service_id = `service_key` verbatim (old slugs; new opaque product
  ids or `zall`). For `Multiple Products`, service_name = the `affected_products` titles joined.
- Locations, in this order:
  1. Feed location fields (union of current, previous and update-level) -> location_source=`feed_field`.
     `global` -> scope global (listed regions are kept). A region or zone -> the region code.
     Any other id is a GCP multi-region (`us`, `eu`, `nam5`, ...). It is kept in `regions`
     and gives scope multi_region. Otherwise: 1 region -> regional, >1 -> multi_region.
  2. The GCP pull (`upto_may_2025/gcp_provider.parquet`) by id, only if the final version has no
     location fields at all. **It never applies**: it has no locations that the feed lacks.
  3. Text -> location_source=`text`. Known GCP region codes (zones mapped to their region), from
     the title if it names any, else from the updates. Text is split into clauses (sentences,
     lines, `;`). A region counts only if its clause:
     - states impact (issue, error, latency, unavailable, `Regions/Zones:`, `Locations:`, ...), and
     - has no negation, exclusion or workaround wording ("not impacted/affected", "no impact",
       "outside", "other than", "except", "excluding", "workaround", "instead", "fail over",
       "migrate", "move", "recommend", "unless").

     A clause that is only a list of regions ("* asia-east2") takes the status of the clause
     before it. Title clauses only need to pass the negation check.
     1 region -> regional, >1 -> multi_region.
  4. Else regions="", location_source=`none`, scope=`unspecified`.
  5. **Global scope** is decided separately and overrides 1-4 (regions are kept):
     - a title starting `Global:` (flag `global_from_title`, 61 rows), or
     - an explicit statement in a clause (flag `global_from_text`, 28 rows): "<impacted|failing|
       requests|operations|...> globally", "globally <impacted|affected|...>", "global outage".
       Not when the clause is negated or partial ("some", "a few", "certain", "subset").
       The bare word "global" is never used (it is often a product name: "Global Load Balancer",
       the Cloud Logging "global region").
- Impact window stated in the text (diagnostic only; feed start/end are kept). See below.
- time_flags:

  | flag | rows | meaning |
  |---|---|---|
  | `no_end` | 10 | no end time |
  | `removed_from_feed` | 18 | gone < 300 days after begin (withdrawn/duplicate posts) |
  | `end_before_start` | 0 | end set to NaT |
  | `location_from_pull` | 0 | location from the GCP pull |
  | `global_from_title` / `global_from_text` | 61 / 28 | see scope rule 5 above |
  | `merged_from:<id>` | 19 | a merged child was dropped into this incident |
  | `created_vs_first_update` | 5 | `created` and the first update time differ by > 1 h |
  | `start_after_first_notice` | 3 | `begin` is later than the first update or first snapshot (google-stackdriver/19002 by 20 h, rjF86Fbo 20 min, 6sfxucMj 7 min). Not corrected. |
  | `text_window_differs` | 44 | see below |

## Impact window stated in the text (flag only)
Only incident-level windows with an explicit time zone are used:
- **A. Labelled pairs** `Incident Start: <date> [at] HH:MM` / `Incident End: ...`. The zone comes
  from the same line or from the report header `(All Times US/Pacific)`. They are taken from the
  newest update that has any. Several pairs in that update ("Impact Window #1/#2/#3") give their
  envelope (min start, max end).
- **B. Summary sentences**, only if no update has form A. The sentence must start a line (or
  follow only a section label such as `**Summary:**`), never inside a product bullet such as
  `* **Google Cloud Storage:** On ... between 07:18 and 08:54`. Accepted shapes:
  - `On <date>, from|between HH:MM to|and HH:MM <zone>`
  - `On <date> from HH:MM to <date> HH:MM <zone>`
  - `Between|From <date> [at] HH:MM [zone] and|to <date> [at] HH:MM <zone>`

  Several such sentences in the newest update that has them give their envelope. A sentence
  that continues with another window ("and again from", ", on 02 April ... between") is skipped.
  A one-date window whose end clock time is before its start is also skipped.
- Zones: US/Pacific, Pacific Time and PT use America/Los_Angeles and are localized explicitly.
  Local times that do not exist (2024-03-10 02:10) or are ambiguous (2024-11-03 01:10) are
  rejected. PDT=UTC-7, PST=UTC-8 and UTC are fixed offsets.
- `text_window_differs`: |text start - begin| or |text end - end| is more than 30 min.

| year | rows | window parsed | differs > 30 min |
|---|---|---|---|
| 2016 | 6 | 1 | 0 |
| 2017 | 70 | 9 | 4 |
| 2018 | 96 | 9 | 2 |
| 2019 | 144 | 13 | 4 |
| 2020 | 149 | 6 | 2 |
| 2021 | 145 | 53 | 8 |
| 2022 | 204 | 75 | 8 |
| 2023 | 339 | 58 | 3 |
| 2024 | 163 | 51 | 12 |
| 2025 | 19 | 6 | 1 |
| total | 1335 | 281 | 44 |

Forms: labelled pair 233, labelled envelope 9, summary sentence 38, summary envelope 1.
Two review cases are fixed:
- fmEL9i2f (europe-west2) now uses its labelled pair, which equals the feed. Before, a GCS
  bullet window was used and gave a false flag.
- EtHubEVR (3 impact windows) now uses the envelope Apr 1 10:30 - Apr 3 12:30 UTC, which equals the feed.

The 10 largest differences (UTC). Several are clear typos in the report (wrong year or month):

| incident | feed begin - end | text window | max diff | note |
|---|---|---|---|---|
| NAU2p9yeFgrsj8iVU2Xh | 2022-07-25 14:08 - 2022-08-03 16:47 | 2021-07-25 07:00 - 2022-08-03 16:45 | 365 d 7 h | start year typo? |
| JqefFhK5oa22EzFGhtg3 | 2022-05-23 08:26 - 16:30 | 2021-05-23 08:26 - 16:30 | 365 d | year typo |
| BNZwWJfvtjg3HxKA3bjY | 2022-04-21 00:59 - 05:18 | 2021-04-21 00:59 - 05:18 | 365 d | year typo |
| 1pLp2jKxWiiMPFXPHXkh | 2023-07-27 14:44 - 18:00 | 2023-06-27 14:04 - 17:33 | 30 d 0.7 h | month typo |
| sCsR34eVfCzGQMGssusu | 2021-10-20 15:06 - 2021-10-21 16:27 | 2021-10-04 23:20 - 2021-10-20 18:24 | 15 d 16 h | report starts 16 d earlier |
| ZvBMWa5Z8yhfCwbp5xTp | 2024-01-10 15:23 - 2024-01-12 11:08 | 2024-01-03 19:23 - 2024-01-12 11:08 | 6 d 20 h | envelope of 2 summary sentences |
| QSirAFiyN5yMeeE6GNxq | 2021-09-27 17:17 - 2021-09-29 13:52 | 2021-09-22 07:00 - 2021-09-29 12:40 | 5 d 10 h | report starts earlier |
| 285CgEr7WAXjNeEC78gX | 2025-01-08 17:36 - 19:43 | 2025-01-03 20:14 - 2025-01-08 19:08 | 4 d 21 h | report starts earlier |
| BVCGAyXLANdqK1E6Mn9h | 2022-12-20 09:42 - 19:15 | 2022-12-16 02:30 - 2022-12-20 17:54 | 4 d 7 h | report starts earlier |
| m617oqASdckYoegRtPJr | 2021-10-18 18:04 - 20:18 | 2021-10-18 14:30 - 2021-10-20 11:35 | 1 d 15 h | report ends later |

Other examples:
- zall/20013: feed 12:07-14:23 vs labelled 11:45-12:35 (flagged).
- 18012: feed 19:17-19:55 vs report 19:17-19:49 (not flagged).

## Coverage (rows by start year, after dropping 19 merged posts)
| year | rows | feed_field | text | none | scope global / multi / regional / unspecified |
|---|---|---|---|---|---|
| 2016 | 6 (Nov-Dec only) | 0 | 0 | 6 | 0 / 0 / 0 / 6 |
| 2017 | 70 | 0 | 15 | 55 | 1 / 6 / 8 / 55 |
| 2018 | 96 | 0 | 28 | 68 | 0 / 5 / 23 / 68 |
| 2019 | 144 | 0 | 40 | 104 | 3 / 10 / 27 / 104 |
| 2020 | 149 | 0 | 62 | 87 | 9 / 6 / 47 / 87 |
| 2021 | 145 | 0 | 91 | 54 | 19 / 27 / 45 / 54 |
| 2022 | 204 | 159 | 24 | 21 | 64 / 68 / 51 / 21 |
| 2023 | 339 | 318 | 8 | 13 | 79 / 173 / 74 / 13 |
| 2024 | 163 | 155 | 1 | 7 | 53 / 80 / 23 / 7 |
| 2025 | 19 (Jan-Mar) | 19 | 0 | 0 | 7 / 10 / 2 / 0 |

Total 1335 (1354 feed incidents minus 19 merged posts). From 2021 on, snapshots are every ~6 h,
so first_seen/last_seen are only accurate to 6 h.
Text-region changes from the review fix (9 incidents), for example:
- google-stackdriver/21002 loses us-central1 ("should not be impacted").
- appengine/18003 and 3 sibling posts lose europe-west1;us-central1 ("outside").
- compute/17003 loses europe-west1 ("all GCE regions except europe-west1").

## Known limitations
- Times are GCP's own `begin`/`end`; the window stated in the report is only flagged.
- Text regions are conservative. A region is dropped when its clause contains exclusion wording
  even if it was impacted (e.g. "resolved everywhere except europe-west1"). Status lists
  ("us-central1: In progress") and command examples are not used. Multi-region words
  ("US multi-region") and old names ("us-central") are not mapped.
- Feed fields often list every region (+Global) for global products. dS9ps52MUnxQfyDGPfkY
  (europe-west9 fire) is scope global: the feed lists `Global` and an update says
  "Cloud Console: Experienced a global outage".
- Removed/duplicate posts and "linked to a single Google incident" child records are kept.
  Filter on `removed_from_feed` if needed.
- service_id changes format in 2021 (slug -> opaque id) because the feed changed.

## Comparison with published 2018-2020 files (vendor=GCP)
Published `first_notification` is the feed `created`. Matching:
- `first_notification` within 2 min plus the same service_id/name (436 rows, 435 exact);
- otherwise the same service_id with start within 1 day, nearest (6 rows whose updates are backdated).

All 442 published rows match.

| year | published rows | distinct incidents | rebuilt rows | rebuilt not in published |
|---|---|---|---|---|
| 2018 | 130 | 93 | 96 | 3 |
| 2019 | 161 | 134 | 144 | 10 |
| 2020 | 151 | 142 | 149 | 7 |

- 66 published rows are partial copies (59 incidents have 2 rows, 7 have 3). Their start differs
  from the final begin (median 1 h 08 m, max 10 d). Every matched incident has one published row
  with the final start: there was no time-zone shift, only duplicates from earlier versions.
- Published `location` was 'Unknown'/'Multi-region'/NaN for 414 of 442 rows.

## Known incidents (tests/known_incidents.csv, gcp)
7 of 8 found (the Jun 2025 outage is after the archive).
- Start within 1 min: 6/7 (zall/20013 is off by 21 min).
- End within 1 min: 4/7 (18012, 19009 and zall/20013 differ).
- Scope matches 5/7. 18012 is unspecified (the feed has no location statement). dS9ps is
  global (see above). zall/20013 is now global from "experienced a global outage".
