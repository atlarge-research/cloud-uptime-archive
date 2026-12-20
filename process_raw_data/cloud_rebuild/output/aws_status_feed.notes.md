# aws_status_feed

Old AWS Service Health Dashboard JSON feed (`json-feed.html`), 1446 distinct document
versions, snapshots 2017-11-22 .. 2023-04-26. 2166 distinct entries -> **777 incidents**
(+1 follow-up post attached to its incident, see below).
Code: `cloud_rebuild/sources/aws_status_feed.py`, `aws_common.py`; tests `tests/test_aws_status_feed.py`
(fixtures `entries.jsonl` = all versions of a few incidents, `entries_review.jsonl` = cases from the code review).

## Rules
- **Entries.** `archive` and `current` lists of every version are read; identical entries are
  parsed once. `first_seen`/`last_seen` = first/last snapshot that contained any entry of the incident.
- **Posts.** An entry normally holds one post. If its description has several `<h4>` headings, each
  with its own updates, every heading is a separate post (1 entry: workdocs-us-west-2|1502691286,
  Aug 2017) with its own title, updates and times; `incident_id = service|date#p<k>` (k = order in
  the entry), flag `split_from_multi_post_entry`.
- **Zones.** Abbreviations keep their fixed meaning. A PST/PDT written in the text that is not in
  force on that date (America/Los_Angeles, e.g. "3:53 PM PST Between 9:37 AM and 2:55 PM PDT" on
  2017-02-28) is replaced by the update stamp's zone when that one is in force (`zone_corrected`,
  4 rows: lightsail-us-east-1|1488312216, workmail-us-west-2|1481674681,
  autoscaling-us-gov-west-1|1518121810, rds-ap-southeast-2|1579742960); otherwise it is kept and
  flagged `zone_mismatch` (0 rows). Update stamps are kept as written; `stamp_zone_mismatch` (0 rows).
- **Update times.** Each `<span class="yellowfg">` stamp (`2:04 PM PST`, `Jan 23, 6:08 PM PST`) is
  read with its own zone (PST=UTC-8, PDT=UTC-7, as written). First update of a post = the
  occurrence of that clock time nearest to `date` (`date` is within 1 min of the first stamp for 1444
  of 1561 entry versions). Later updates: same local day, +1 day when the clock goes backwards; a
  written date wins (year nearest to the previous update). first/last_notification = first/last update.
- **Incidents.** Posts of one service are one incident when they share `date` (and post number), or
  the same first-update time, or have first updates <= 30 min apart with the same first-update text
  (AWS re-dated entries moved from `current` to `archive`, edited first stamps, and kept two copies
  of some entries). 14 incidents merge entries with different `date` (`merged_entries_with_different_date`).
  Text, title, status come from the post in the latest snapshot. `incident_id = service|date`.
- **Follow-up posts.** A post with a single update that only points to more information ("We'd like
  to share more information about the Kinesis event on Wednesday November 25th", with a link to an
  aws.amazon.com/message/ post-event summary) is not an incident. It is appended to the description
  of the latest incident of the same service that started at most 14 days before it (flag
  `has_follow_up_post`; times, title and status unchanged). 1 attached
  (kinesis-us-east-1|1606310100 -> kinesis-us-east-1|1606314960), 0 dropped.
- **start/end** (`aws_common.times_from_updates`). Each update is split into sentences and its time
  expressions get a role:
  - *range* `Between A and B` / `From A to B` (dates such as "August 22 8:36 PM", "June 30th", "on
    December 7"; zones PST/PDT/EST/EDT/UTC/GMT/JST/KST/CET/CEST/UTC+8). Ranges in a sentence calling
    them "unrelated"/"separate issue" are not this incident (`unrelated_range_ignored`); "once
    again" ranges are part of it (`recurrence_envelope`). B without date = latest occurrence at or
    before the update (15 min tolerance); A without date = latest at or before B. Missing zone ->
    other side's, else the update's (`zone_assumed`); missing AM/PM from the other side (`meridiem_inferred`).
  - *onset* "Beginning/Starting/began at A", "logs from A are not being delivered" (not "Recovery
    began at", "began notifying at", ...).
  - *cessation* "resolved/mitigated/restored/ended/ending impact/recovery ... occurred at B", or
    "By/At/As of B, ... fully recovered / returned to normal (levels) / were resolved / operating
    normally". Not a cessation when the sentence speaks of partial recovery (majority, most, some,
    still, remaining, continued, began, initial, subset, %) or of expectations (expect, ETA, will).
  The latest update with a range or onset gives start = earliest of its ranges and onsets (a
  labelled main onset is not overridden by a later range: `onset_before_range`) and end = latest of
  its ranges and cessations and of cessations in later updates. No range/onset: the latest cessation
  gives the end, start = first notification (`notification+text`). Onset but no stated end:
  end = last notification (`text+notification`, `end_not_stated`). No evidence: first/last
  notification (`notification`, `no_time_in_text`). Text end < start is never patched (falls back
  to notifications; 0 rows). `start_after_first_notification`, `end_after_last_notification`,
  `duration_gt_7d`: 0 rows (max 126.7 h, codedeploy 2017-06-30..07-06, as written).
- **Location.** Region code of `service` (`ec2-us-east-1`; `s3-us-standard` = us-east-1, old name of
  that S3 region) -> `service_id`, `regional`; `location_raw` = bracketed name in `service_name`.
  Region codes and scope statements come from the *final account* (last update that is not only a
  pointer to more information); region codes fall back to the latest earlier update that names
  regions. Only impact sentences count: URLs/hostnames removed, causal clauses cut ("due to / caused
  by / related to / affected by the ACM issue in US-EAST-1"), sentences with workaround words
  (workaround, alternate, alternative, instead, try, such as, other regions) or tentative words
  (potential, possibly, might, could, may be/experience/see, expect) dropped. Regions named there are
  added to the posting region (`location_source=text` when they add a region). Scope: "all
  (AWS) regions"/"globally"/"worldwide" -> `global` ("all affected regions" and recovery sentences
  are not scope evidence); "multiple/several/many regions" or >= 2 regions -> `multi_region`;
  posting region only -> `regional`; else `unspecified` (a single region named in the text of a
  global service does not say the impact was limited to it).
- **Withdrawn and informational posts** (flags only, rows kept). `removed_from_feed`: the incident
  left the feed more than 7 days before it normally would. Normal = first update + 365 days (all 316
  incidents that left before the cuts stayed 370-400 days), or the 2022-04-26 archive cut (381
  incidents left in that snapshot), or the end of the snapshots 2023-04-26. 2 rows:
  ecr-us-east-2|1538769188 (one snapshot), elasticcontainerservice-us-west-2|1512607291 (18 h, one
  "investigating" update). `informational_post`: single update, no impact window of its own, and
  describes an event of an earlier day ("On October 22, 2019, we detected ...") or only offers more
  information. 1 row: route53|1571877848 (stored as a 0-min incident at its post time).
- `title` = summary (or the `<h4>` heading of a split post), `description` = one line per update
  `"<stamp> <text>"`.
- **Severity.** `severity_raw` = the peak `status` over all versions of the incident ("0"-"3"):
  `current` entries drop to "0" when resolved, while archived entries keep the post's level
  (archive = max of the current values in every case checked). Mapping, from the dashboard's own
  legend (snapshot `20190112T030001/global-status.html`, images status0..3.gif; the live page
  http://status.aws.amazon.com/ is gone): 0 "Service is operating normally" -> "", 1 "Informational
  message" -> informational, 2 "Service degradation" -> degraded, 3 "Service disruption" -> outage.
  Counts: informational 657, degraded 95, outage 20, "" 5 (posts only ever shown with status 0).
- **Precision.** `start_precision_min`/`end_precision_min` = 1 for times written to the minute
  (all text times found; "9 AM" would give 60, 0 rows), NA where the time is a notification fallback:
  text 704 rows (1/1), text+notification 34 (1/NA), notification+text 4 (NA/1), notification 35 (NA/NA).
- **Impacts** (`output/aws_status_feed_impacts.parquet`, 805 rows): one row per incident x service x
  region. Service = the posting key without its region (`ec2-us-east-1` -> `ec2`, `s3-us-standard` ->
  `s3`). The posting key gives (service, its region) with evidence `service_id` (region "" for keys
  without a region: 105 rows); each extra region named in the final account gives a row of the same
  service with evidence `text` (28 rows). Times, precision and severity are the incident's (the feed
  has no per-service or per-region times). metro/subdivision/country are left empty.

## Coverage (by start_time year)

| year | incidents | text | text+notification | notification+text | notification |
|---|---|---|---|---|---|
| 2016 (Nov-Dec) | 11 | 11 | 0 | 0 | 0 |
| 2017 | 183 | 168 | 1 | 1 | 13 |
| 2018 | 141 | 135 | 2 | 0 | 4 |
| 2019 | 122 | 111 | 6 | 1 | 4 |
| 2020 | 123 | 106 | 11 | 0 | 6 |
| 2021 | 118 | 100 | 10 | 1 | 7 |
| 2022 | 60 | 55 | 4 | 1 | 0 |
| 2023 (to Apr 16) | 19 | 18 | 0 | 0 | 1 |

Incidents before 2017-11-22 are known only from the archive of the first snapshots (back to
2016-11); their text is the Nov 2017 version. Location: 672 service_id, 25 text, 80 none.
Scope: 669 regional, 101 unspecified, 4 global, 3 multi_region.
Flags: no_time_in_text 35, end_not_stated 34, multiple_ranges 23, merged_entries_with_different_date 14,
zone_assumed 13, meridiem_inferred 5, zone_corrected 4, start_from_first_notification 4,
final_version_has_fewer_updates 4, onset_before_range 3, split_from_multi_post_entry 2,
removed_from_feed 2, informational_post 1, has_follow_up_post 1, recurrence_envelope 1.

## Checks
- Tokyo RDS 2019-08-23 (rds-ap-northeast-1|1566537770): 03:36 -> 13:05 UTC; old file 2019-08-22 13:36.
- tests/known_incidents.csv (5 AWS incidents in range): start = official for all 5. End = official
  for Seoul DNS and Tokyo Direct Connect. Tokyo EC2 2019-08-23 ends at the last notification
  (11:18 UTC, `end_not_stated`): the text only says "By 2:30 AM PDT, the vast majority ... had
  recovered ... We continue to work to recover", which the official 09:30 is based on. Kinesis
  2020-11-25 and us-east-1 2021-12-07 are matched to related service rows with their own ends
  (kinesis-us-east-1 itself: 13:15 -> 07:10 UTC, as the status text states).
- Code-review cases (all in tests): WorkDocs split into two posts (17:54-20:35 and 03:33-09:24 UTC);
  SSO 2022-07-18 19:35-23:38; WorkSpaces/RDS 2019-08-31 end not stated; management console
  2021-12-07 only us-east-1; CloudFront 2021-06-29 no region; IAM 2020-06-12 unspecified; ACM
  2020-02-03 global; Elastic Beanstalk 2021-12-22 multi_region.
- Spot-checked ~50 incidents against their text (random + every flag type).
- No two incidents of the same service overlap; incident_id unique.

## Comparison with the published files (AWS rows, 2018-2020)
- Counts by start year: published 140 / 122 / 118 (380), rebuilt 141 / 122 / 123 (386).
- 379 of 380 published rows match a rebuilt incident (same service_id, first notification < 48 h
  apart). The unmatched row is the Kinesis "Additional Information" follow-up of 2020-11-28, which
  is no longer an incident.
- first_notification (rebuilt - published): +14 h 202, +16 h 78 (PDT/PST read as UTC+7/+8),
  -10 h 47, -8 h 48 (same plus the one-day date jump), 4 others (-16, +8, -4.2, -11 h: date jump
  the other way, or matched to a neighbouring incident).
- start_time: 327 rows differ by exactly the shift of first_notification; 50 differ further (old file
  took the date from the notification while the text had an explicit date, +-24 h, e.g. Tokyo RDS,
  Kinesis 2020-11-25; times written in JST, cloudfront 2020-09-26; onset/range phrases the old parser
  did not read, storagegateway 2020-09-13).
- Rebuilt but not published: 6 storagegateway regional posts of 2020-09-13 (same text in each
  region, dropped by the old dedup on description), ecr-us-east-2 2018-10-05 (one snapshot only),
  management-console-us-gov-east-1 2019-04-25, route53 2019-10-24. Published duplicates:
  backup-eu-central-1 2019-10-08, rds-ap-northeast-1 2019-08-23.

## Known limitations
- **Posting gap:** the feed's last incident starts 2023-04-16 and the snapshots end 2023-04-26; the
  Health Dashboard has no new event until 2023-05-26, so 2023-04-16..2023-05-26 has no AWS events.
- **Root cause vs dependent rows:** s3-us-standard|1488310593 (the cause of the 2017-02-28 event)
  starts at its first notification 19:37Z (`start_from_first_notification`: its text gives no
  onset), while the ~47 dependent-service rows of that event state 9:37 AM PST = 17:37Z. Do not
  rank root causes by start_time.
- **last_notification is not a resolution time:** a post-event-summary update appended later moves
  it (directconnect-ap-northeast-1|1630543140: end 2021-09-02 04:42, last_notification 2021-09-07).
- Undated times are placed on the most recent day before the update; an undated range longer than
  24 h would be cut short (AWS writes dates for such ranges in every case seen).
- Several ranges are stored as their envelope (start of first, end of last), not as separate intervals.
- End of impact is only taken from explicit full-recovery statements; incidents that end with
  "the vast majority ... recovered" get the last notification as end (`end_not_stated`).
  Backlog statements ("the backlog ... was successfully delivered by 9:28 PM") are not ends.
- Severity is the peak status the feed showed; AWS gives one level per post, not per service or period.

## Phase 3: review_url and source_id
- `review_url` = https://aws.amazon.com/message/<id>/ when any version of the post (or its attached
  follow-up) links a post-event summary; flag `several_review_links` if more than one (0 rows). The legacy
  id 74876 is normalised to the canonical 74876-2 (`review_url_alias_normalised`). `has_review` = review_url
  found. 16 posts: 2017: 1 (41926), 2018: 1 (74876-2), 2019: 2 (56489), 2020: 1 (11201, via the follow-up),
  2021: 10 (17908, and 12721 on 9 posts). Validation against the official list: see output/aws_events.notes.md.
- Impacts: `source_id` = the post's incident_id (the original post).
- Events (one row per real-world event, grouping the per-service posts): output/aws_events.parquet.
