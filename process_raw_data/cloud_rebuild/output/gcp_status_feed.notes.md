# gcp_status_feed

Source: snapshot `json-feed.html` of status.cloud.google.com, 2150 distinct versions
(Nov 2017 - 26 Apr 2025). Code: `cloud_rebuild/sources/gcp_status_feed.py`, `gcp_common.py`;
comparison: `python -m cloud_rebuild.sources.gcp_compare <dir with 20xx_fixed_infra_cloud.parquet>`.
Tests: `tests/test_gcp_status_feed.py` (fixtures are 7 trimmed real versions).

## What the feed looks like
- A rolling window: each version holds the incidents that began in the last ~365 days
  (1118 of the 1221 incidents that left the feed did so 361-365 days after `begin`). The
  whole history is rebuilt by merging all versions.
- Old format until 19 Apr 2021: `number` is a counter per service (`cloud-sql/21005` and
  `cloud-networking/21005` both exist), so the key is `<service_key>/<number>`, the same path
  as the old incident URL. New format from 20 Apr 2021: `id` (URL `incidents/<id>`), `number`
  becomes an opaque big integer.
- Both formats have one record per product. A multi-product outage is several records
  (old format) or one `service_key=zall` record with several `affected_products` (new format).
- Location fields (`currently_/previously_affected_locations`, `updates[].affected_locations`)
  exist only from 25 Mar 2022. They were not filled in for older incidents that were still in the feed.

## Rules
- incident_id: the new-format `id`, or `<service_key>/<number>` for old-format records. At the
  format switch the 132 records in the last old version and the first new version match 1:1 on
  (begin, service_name). Those 132 keep their old key (e.g. `zall/20013`). Their new ids are
  not in the output, but `link_eras()` can recover them.
- Merge: fields come from the latest version that holds the incident. first_seen/last_seen are
  the first/last snapshot that holds it. `begin`/`end` are often revised after the event
  (e.g. 18012 started at 19:34, was later changed to 19:16, 19:15, then 19:17). The final value is kept.
- start/end = `begin`/`end` (ISO with Z/+00:00 offsets) -> UTC, time_source=`feed`. A timestamp
  with no offset raises an error. None were seen. first_notification = `created` (falls back to
  the first update time). last_notification = the last update `when`.
- title = `external_desc`. description = all updates oldest first, each prefixed
  `[YYYY-MM-DD HH:MM UTC]`, HTML tags removed. severity_raw = `severity` (low/medium/high).
- service_id = `service_key` verbatim (old slugs like `compute`; new opaque product ids or `zall`).
  For `Multiple Products`, service_name = the `affected_products` titles joined with `; `.
- Locations, in this order:
  1. Feed location fields (union of current, previous and update-level) -> location_source=`feed_field`.
     `global` -> scope global (other listed regions are still kept in `regions`). A region or zone
     -> the region code. Any other id is a GCP multi-region (`us`, `eu`, `europe`, `asia`,
     `nam5`, `eur3`, ...). It is kept as-is in `regions` and gives scope multi_region.
     Otherwise: 1 region -> regional, >1 -> multi_region.
  2. The GCP pull (`upto_may_2025/gcp_provider.parquet`) by id, only if the final version has no
     location fields at all. **It never applies**: the pull has real ids only from mid-2020, no
     locations before 2022, and every incident it has locations for already has them in the feed.
  3. Text: known GCP region codes (a fixed list; zones are mapped to their region) in the title,
     otherwise in the updates -> location_source=`text`, 1 region -> regional, >1 -> multi_region.
     A title starting `Global:` -> scope global (title regions only).
  4. Else regions="", location_source=`none`, scope=`unspecified`.
- time_flags: `no_end` (10: removed or never closed), `removed_from_feed` (18: gone < 300 days
  after begin; posts withdrawn or merged within hours/days, often near-duplicates of a kept
  incident), `end_before_start` (end set to NaT; 0 seen), `location_from_pull` (0 seen),
  `text_window_differs` (48, see below).

## Impact window stated in the text (flag only)
Updates are searched newest first (incident reports are usually the last update). The first one
that states an explicit window with a time zone is used. Two forms are parsed:
- `Incident Start: <date> [at] HH:MM` + `Incident End: ...` (218 incidents). The zone comes from
  the same line or from the report header `(All Times US/Pacific)`.
- `On [weekday] <date>, from|between HH:MM to|and HH:MM <zone>` (61 incidents, mostly 2017-2020
  ISSUE SUMMARY texts).

Zones: US/Pacific / Pacific Time / PT use America/Los_Angeles (DST-aware). PDT=UTC-7 and PST=UTC-8
are fixed offsets. Some texts are skipped: no zone, no year, several windows
("and again from"), or end clock time before start clock time with only one date. Sub-windows
("Cloud NAT ... from 19:51 to 20:00") are never used.
`text_window_differs` is set when |text start - begin| or |text end - end| is more than 30 min.
The parsed window is not in the schema; numbers below come from `run()` output.

| year | rows | text window parsed | differs > 30 min |
|---|---|---|---|
| 2016 | 6 | 1 | 0 |
| 2017 | 70 | 9 | 5 |
| 2018 | 96 | 11 | 2 |
| 2019 | 144 | 11 | 4 |
| 2020 | 149 | 5 | 2 |
| 2021 | 145 | 53 | 6 |
| 2022 | 210 | 75 | 10 |
| 2023 | 351 | 58 | 7 |
| 2024 | 164 | 50 | 11 |
| 2025 | 19 | 6 | 1 |
| total | 1354 | 279 | 48 |

Of the 279: start within 1 min 232, end within 1 min 221. No cluster at exactly 1 h (one case:
aCXLk4u6, where GCP seems to have used PST while US/Pacific was still on DST), so the zone
handling is consistent with the feed.
The 10 largest differences (UTC). Several are clear typos in the report (wrong year or month):

| incident | feed begin - end | text window | max diff | text |
|---|---|---|---|---|
| NAU2p9yeFgrsj8iVU2Xh | 2022-07-25 14:08 - 2022-08-03 16:47 | 2021-07-25 07:00 - 2022-08-03 16:45 | 365 d 7 h | Start 25 July 2021 (year typo?) |
| JqefFhK5oa22EzFGhtg3 | 2022-05-23 08:26 - 16:30 | 2021-05-23 08:26 - 16:30 | 365 d | year typo (2021 for 2022) |
| BNZwWJfvtjg3HxKA3bjY | 2022-04-21 00:59 - 05:18 | 2021-04-21 00:59 - 05:18 | 365 d | year typo |
| 1pLp2jKxWiiMPFXPHXkh | 2023-07-27 14:44 - 18:00 | 2023-06-27 14:04 - 17:33 | 30 d 0.7 h | month typo (June for July) |
| sCsR34eVfCzGQMGssusu | 2021-10-20 15:06 - 2021-10-21 16:27 | 2021-10-04 23:20 - 2021-10-20 18:24 | 15 d 16 h | report starts 16 days earlier |
| QSirAFiyN5yMeeE6GNxq | 2021-09-27 17:17 - 2021-09-29 13:52 | 2021-09-22 07:00 - 2021-09-29 12:40 | 5 d 10 h | report starts 5 days earlier |
| 285CgEr7WAXjNeEC78gX | 2025-01-08 17:36 - 19:43 | 2025-01-03 20:14 - 2025-01-08 19:08 | 4 d 21 h | report starts 5 days earlier |
| BVCGAyXLANdqK1E6Mn9h | 2022-12-20 09:42 - 19:15 | 2022-12-16 02:30 - 2022-12-20 17:54 | 4 d 7 h | report starts 4 days earlier |
| EtHubEVR7CQBHiRMnViw | 2023-04-01 10:30 - 2023-04-03 12:30 | 2023-04-01 10:30 - 12:14 | 2 d 0.3 h | 'On 01 April 2023 between 03:30 and 05:14 US/Pacific' |
| m617oqASdckYoegRtPJr | 2021-10-18 18:04 - 20:18 | 2021-10-18 14:30 - 2021-10-20 11:35 | 1 d 15 h | report ends 2 days later |

Other examples: zall/20013 feed 12:07-14:23 vs report 11:46-12:33 (flagged); 18012 feed
19:17-19:55 vs report 19:17-19:49 (not flagged).

## Coverage (rows by start year)
| year | rows | feed_field | text | none | scope global / multi / regional / unspecified |
|---|---|---|---|---|---|
| 2016 | 6 (Nov-Dec only) | 0 | 0 | 6 | 0 / 0 / 0 / 6 |
| 2017 | 70 | 0 | 15 | 55 | 0 / 6 / 9 / 55 |
| 2018 | 96 | 0 | 33 | 63 | 0 / 9 / 24 / 63 |
| 2019 | 144 | 0 | 38 | 106 | 0 / 10 / 28 / 106 |
| 2020 | 149 | 0 | 54 | 95 | 0 / 7 / 47 / 95 |
| 2021 | 145 | 0 | 90 | 55 | 16 / 30 / 44 / 55 |
| 2022 | 210 | 163 | 26 | 21 | 43 / 91 / 55 / 21 |
| 2023 | 351 | 326 | 8 | 17 | 57 / 199 / 78 / 17 |
| 2024 | 164 | 156 | 1 | 7 | 52 / 82 / 23 / 7 |
| 2025 | 19 (Jan-Mar) | 19 | 0 | 0 | 7 / 10 / 2 / 0 |

Total 1354. 2024 (164) and 2023 (351) match the number of distinct ids in the GCP pull.
From 2021 on, snapshots are every ~6 h, so first_seen/last_seen are only accurate to 6 h.

## Known limitations
- Times are GCP's own `begin`/`end`. These sometimes differ from the window stated in the
  incident report. Such cases are only flagged (see below); start/end are not changed.
- Text regions can include regions that were not affected (e.g. "regions outside us-central1",
  workaround regions). Multi-region words ("US multi-region") and old names ("us-central")
  are not mapped. Before 2022, location_source=`text` is the only source of regions.
- Feed fields often list every region (+Global) for global products. dS9ps52MUnxQfyDGPfkY
  (europe-west9 fire) lists europe-west9 + Global, so it gets scope global, even though the
  title names one zone.
- Removed/duplicate posts and "linked to a single Google incident" child records are kept.
  Filter on `removed_from_feed` if needed.
- service_id changes format in 2021 (slug -> opaque id) because the feed changed. This also
  applies to linked 2020-21 incidents, whose final record is new-format.

## Comparison with published 2018-2020 files (vendor=GCP)
Published rows are matched on `first_notification`, which equals the feed `created` value
(it never changes between versions), plus service_id/name. All 442 published rows match.
| year | published rows | distinct incidents | rebuilt rows | rebuilt not in published |
|---|---|---|---|---|
| 2018 | 130 | 93 | 96 | 3 |
| 2019 | 161 | 135 | 144 | 9 |
| 2020 | 151 | 142 | 149 | 7 |
- 65 published rows are partial copies of the same incident (58 incidents have 2 rows, 7 have 3).
  Their start differs from the final begin (median 1 h 08 m, max 10 d). Every matched incident
  has one published row with the final start. So the old GCP times were not shifted by a time
  zone error, only duplicated across versions.
- Published `location` was 'Unknown'/'Multi-region'/NaN for 414 of 442 rows. Here those become
  regions from text, or `none`/unspecified.
- Not in published (19): 10 `removed_from_feed` posts. The other 9 are cloud-datastore/19001
  (began Dec 2018, posted Feb 2019), 3 from Dec 2019-Jan 2020, and 5 from Oct-Dec 2020.

## Known incidents (tests/known_incidents.csv, gcp)
7 of 8 found (the Jun 2025 outage is after the archive). Starts match within 1 min for 6. Ends match
for 4 (see the time limitations above). Scope matches for 4. The mismatches are: 18012 and
zall/20013 are unspecified (the feed has no location), and dS9ps is global (see above).
