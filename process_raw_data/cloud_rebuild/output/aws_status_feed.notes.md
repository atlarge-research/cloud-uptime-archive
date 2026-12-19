# aws_status_feed

Old AWS Service Health Dashboard JSON feed (`json-feed.html`), 1446 distinct document
versions, snapshots 2017-11-22 .. 2023-04-26. 2166 distinct entries -> **777 incidents**.
Code: `cloud_rebuild/sources/aws_status_feed.py`, `aws_common.py`; tests `tests/test_aws_status_feed.py`.

## Rules
- **Entries.** `archive` and `current` lists of every version are read; identical entries are
  parsed once. `first_seen`/`last_seen` = first/last snapshot that contained any entry of the incident.
- **Update times.** Each `<span class="yellowfg">` stamp (`2:04 PM PST`, `Jan 23, 6:08 PM PST`) is
  read with its own zone (PST=UTC-8, PDT=UTC-7, as written; no DST guessing). First update = the
  occurrence of that clock time nearest to `date` (in 1561 entry versions `date` is within 1 min of
  the first stamp for 1444; the rest within 12 h). Later updates: same local day, +1 day when the clock
  goes backwards; a written date wins (year = nearest to the previous update).
  `first_notification`/`last_notification` = first/last update.
- **Incidents.** Entries of one service are one incident when they share `date`, or the same
  first-update time, or have first updates <= 30 min apart with the same first-update text (AWS
  re-dated entries when moving them from `current` to `archive`, edited first stamps, and in 2019
  kept two copies of some entries, e.g. backup-eu-central-1 dated 1570493040 and 1570579440 = +86400 s).
  14 incidents merge entries with different `date` (flag `merged_entries_with_different_date`).
  Text, title, status come from the entry in the latest snapshot (ties: more updates).
  `incident_id = service|date` of that entry.
- **start/end** (`aws_common.times_from_updates`), from the latest update that has:
  1. `Between A and B` / `From A to B` (optional dates "August 22 8:36 PM", "June 30th", "on December 7",
     zones PST/PDT/EST/EDT/UTC/GMT/JST/KST/CET/CEST/UTC+8). Several ranges in one update ->
     earliest A, latest B (`multiple_ranges`). B without a date = latest occurrence at or before the
     update (15 min tolerance); A without a date = latest occurrence at or before B. Missing zone ->
     other side's, else the update's (`zone_assumed`). Missing AM/PM taken from the other side, with
     the start in the morning if needed (`meridiem_inferred`).
  2. else `Beginning/Starting/Began/Started at A`: end = latest time written after it in that update
     (`end_is_latest_time_in_text`), else last notification (`text+notification`).
  3. else `resolved/recovered/mitigated/restored at|by B`, `As of B ... resolved`: start = first
     notification (`notification+text`).
  4. else first/last notification (`notification`, flag `no_time_in_text`).
  Never patched: text end < start falls back to notifications (`text_end_before_start`, 0 rows).
  `duration_gt_7d`: 0 rows (max 126.7 h, codedeploy 2017-06-30..07-06, as written).
- **Location.** Region code at the end of `service` (`ec2-us-east-1`; `s3-us-standard` = us-east-1,
  the old name of that S3 region) -> `location_source=service_id`, `scope=regional` (the entry is that
  region's dashboard row); `location_raw` = bracketed name in `service_name`. Services without a
  region (cloudfront, route53, iam, management-console, billingconsole, chime, marketplace, ...):
  region codes written in the text (URLs removed) -> `location_source=text`, `multi_region` if >= 2,
  else `unspecified`; "all regions"/"globally"/"worldwide" -> `global`; "multiple/several/many
  regions" -> `multi_region`; otherwise regions="" / `none` / `unspecified`.
- `title` = summary (HTML-unescaped, verbatim incl. `[RESOLVED]`), `description` = one line per
  update `"<stamp> <text>"`, `severity_raw` = status of the final entry ("0"-"3").

## Coverage (by start_time year)

| year | incidents | text | text+notification | notification+text | notification |
|---|---|---|---|---|---|
| 2016 (Nov-Dec) | 11 | 11 | 0 | 0 | 0 |
| 2017 | 182 | 167 | 1 | 1 | 13 |
| 2018 | 141 | 137 | 0 | 0 | 4 |
| 2019 | 122 | 117 | 0 | 0 | 5 |
| 2020 | 124 | 108 | 9 | 0 | 7 |
| 2021 | 118 | 110 | 0 | 1 | 7 |
| 2022 | 60 | 59 | 0 | 1 | 0 |
| 2023 (to Apr 16) | 19 | 18 | 0 | 0 | 1 |

Incidents before 2017-11-22 are known only from the archive of the first snapshots (rolling
window back to 2016-11); their text is the version of Nov 2017. Location: 672 service_id, 26 text,
79 none. Scope: 672 regional, 98 unspecified, 5 multi_region, 2 global.
Flags: end_is_latest_time_in_text 48, no_time_in_text 37, multiple_ranges 23,
merged_entries_with_different_date 14, end_from_last_notification 10, meridiem_inferred 5,
zone_assumed 5, final_version_has_fewer_updates 4, start_from_first_notification 3,
several_posts_in_description 1 (workdocs-us-west-2 2017-08: two posts in one description; times
are those of the second post).

## Checks
- Tokyo RDS 2019-08-23 (rds-ap-northeast-1|1566537770): 03:36 -> 13:05 UTC ("Between August 22
  8:36 PM and August 23 6:05 AM PDT"); old file had 2019-08-22 13:36.
- tests/known_incidents.csv (5 AWS incidents in range): start matches the official time exactly
  for all 5 (Seoul DNS 2018-11-21 23:19, Tokyo EC2 2019-08-23 03:36..09:30, Kinesis 2020-11-25
  13:15, Tokyo Direct Connect 2021-09-01 22:30..2021-09-02 04:42, us-east-1 2021-12-07 15:30);
  ends match for 3, the others are related service rows with their own end.
- Spot-checked ~35 incidents against their text (random + every flag type); all times as written.
- 0 overlapping incidents of the same service after merging; no duplicate incident_id.

## Comparison with the published files (AWS rows, 2018-2020)
- Counts by start year: published 140 / 122 / 118 (380), rebuilt 141 / 122 / 124 (387).
- All 380 published rows match a rebuilt incident (same service_id, first notification < 48 h apart).
- first_notification (rebuilt - published): +14 h 202, +16 h 79 (PDT/PST read as UTC+7/+8),
  -10 h 47, -8 h 48 (same bug plus the one-day date jump), 4 others (-16, +8, -4.2, -11 h: rows with
  the date jump in the opposite direction or matched to a neighbouring incident).
- start_time: 328 rows differ by exactly the same shift as first_notification. 50 differ further:
  mostly the old file took the start date from the notification but the text had an explicit date
  (+-24 h, e.g. Tokyo RDS, Kinesis 2020-11-25), times written in JST (cloudfront 2020-09-26), or
  ranges/Beginning-phrases that the old parser did not read (storagegateway 2020-09-13).
- Rebuilt incidents missing in the published files: 6 storagegateway regional posts of 2020-09-13
  (same text in each region, dropped by the old dedup on description), plus ecr-us-east-2 2018-10-05
  (seen in one snapshot only), management-console-us-gov-east-1 2019-04-25, route53 2019-10-24
  ("further information" post). The published files have duplicates (backup-eu-central-1 2019-10-08
  twice, rds-ap-northeast-1 2019-08-23 twice).

## Known limitations
- Times without a date are placed on the most recent day before the update; an undated range
  longer than 24 h would be cut short (AWS writes dates for such ranges in every case seen).
- "Beginning at" rule takes the latest time in the update as end, which can be a partial recovery
  ("By 12:30 PM the majority ... recovered"), flagged `end_is_latest_time_in_text`.
- Status in the feed is the status at the last snapshot, not the peak.
