# aws_health_dashboard

AWS Health Dashboard history from three one-off pulls in `upto_may_2025/aws_new_data.zip`
(`2023may19`, `2024april11`, `2025may27` `_history_events.json`; service overviews `2023june14`,
`2024april11`, `2024may27`). 138 events -> **134 incidents** (4 events are in two pulls).
Code: `cloud_rebuild/sources/aws_health_dashboard.py` (+ `aws_common.py`); tests `tests/test_aws_health_dashboard.py`.

## Input structure
`{service: [event]}`; event = `date` (UTC epoch, = first update for 122 of 134, else within 1 min,
one 2 h), `status` ("1"-"3", the event's level, never "0"), optional `summary` and `arn` (pulls 2-3),
`event_log` [{`timestamp` UTC epoch, `summary`, `status`, `message` plain text}], optional
`impacted_services` {service: {service_name, current, max}}. Service overview: service -> service_name,
region_id, region_name. `.ipynb_checkpoints/` copies are ignored; `2023june14_service_overview.json`
has one stray character after the JSON array (ignored).

## Rules
- `incident_id = service|date` (same key as aws_status_feed). Event in several pulls -> text of the
  latest pull. No arn is shared by two keys.
- `first/last_notification` = first/last `event_log` timestamp (exact, UTC).
- start/end: same clause rules as aws_status_feed (`aws_common.times_from_updates`: ranges,
  labelled onsets, explicit cessations; unrelated ranges ignored, recurrences enveloped, partial
  recovery never an end; see that notes file), each message anchored on its own timestamp; a time
  without zone is read in America/Los_Angeles time at that timestamp (`zone_assumed`, 9 rows,
  e.g. "By 3:35 PM, all ... had fully recovered").
- `title` = event `summary`, else the last log entry's summary. `description` = one line per update
  `"YYYY-MM-DD HH:MM UTC <message>"` plus `Impacted services: ...`. `severity_raw` = event `status`.
- Location: region of the service id (or overview `region_id`), plus regions of the impacted services
  (`feed_field`), plus region codes in impact sentences of the final message, else of the latest earlier message
  naming regions (`text`; workaround
  endpoints, URLs/hostnames, causes and tentative sentences excluded, same rules as the feed).
  Scope from the final message ("globally"/"all regions" -> global, "multiple regions" or >= 2
  regions -> multi_region), else regional for a regional key, else unspecified. The arn region
  (often `global` or `us-east-1` for global services) is not used.
- Follow-ups: a single-message event that only points to a post-event summary would be dropped
  (rule as in the feed); 0 such events in the pulls.
- `first_seen`/`last_seen` are **empty for every row** (NaT): pull times of day are unknown and the
  pulls are not snapshots. Do not compare them with aws_status_feed.
- **Severity.** `severity_raw` = event `status` (= the highest `event_log` status in all but 2
  events, where it is one level higher; never "0"). Same 0-3 codes and mapping as aws_status_feed (1 informational, 2 degraded,
  3 outage; legend of the old dashboard, see that notes file). The current AWS documentation
  (https://docs.aws.amazon.com/health/latest/ug/aws-health-dashboard-status.html) only describes the
  severity in words ("such as Impacted or Degraded") and gives no code table. In the overlap with the
  feed, 63 of 64 events have the same level (ec2-us-east-2|1659028265: feed archive "2", HD "1").
  Counts: informational 121, degraded 10, outage 3.
- **Precision.** As in the feed: text 122 rows (1/1), text+notification 9 (1/NA),
  notification+text 2 (NA/1), notification 1 (NA/NA).
- **Impacts** (`output/aws_health_dashboard_impacts.parquet`, 1120 rows; 1-103 per incident, median 1):
  the posting service (service_id), extra regions from the final account (text, 34 rows), and every
  service in the event's `impacted_services` list with the region of its key (evidence service_id;
  region "" for global keys such as `iam`, `cloudfront`: 165 rows with empty region). Each impacted
  service's `severity_raw` is its own `max` level from the list (often lower than the event's level,
  e.g. about 250 impacted-service entries at "1" in events at "2"). Times are the incident's.
- `last_notification` is the last log entry, which can be months after the event when a post-event
  summary is appended (multipleservices-us-east-1|1686683280: end 2023-06-13 22:37,
  last_notification 2023-10-20). It is not a resolution time.
- `informational_post` (same rule as the feed): 0 rows. Zone abbreviations are checked as in the
  feed (`zone_corrected`/`zone_mismatch`: 0 rows; the default zone is America/Los_Angeles at the
  message timestamp, always valid).

## Coverage (by start_time year)

| year | incidents | text | text+notification | notification+text | notification |
|---|---|---|---|---|---|
| 2022 (from May 16) | 45 | 42 | 2 | 1 | 0 |
| 2023 | 48 | 42 | 5 | 0 | 1 |
| 2024 | 26 | 23 | 2 | 1 | 0 |
| 2025 (to May 12) | 15 | 15 | 0 | 0 | 0 |

Pull windows: 2022-05-16..2023-04-16, 2023-04-06..2024-03-26, 2024-06-04..2025-05-12 (first/last
event). **Gaps:** no pull covers 2024-04-11..2024-05-27 (no events 2024-03-26..2024-06-04); and no
events 2023-04-16..2023-05-26, a gap in AWS posting (it is inside the 2024april11 pull's window and
the feed shows nothing new until its end on 2023-04-26).
Location: 100 service_id, 11 text, 23 none. Scope: 100 regional, 30 unspecified, 3 multi_region, 1 global.
Flags: end_not_stated 9, zone_assumed 9, multiple_ranges 4, onset_before_range 2,
start_from_first_notification 2, recurrence_envelope 1, no_time_in_text 1, unrelated_range_ignored 1.

## Checks
- known_incidents.csv: Lambda us-east-1 2023-06-13 (posted under connect-us-east-1|1686686723 and
  others) start 18:49 = official; Kinesis us-east-1 2024-07-30 (multipleservices-us-east-1|1722379253)
  start 21:45 = official, end = last update 04:55 (no end time in the text; official 04:37).
  DynamoDB 2025-10-20 is after the last pull.
- Code-review cases (all in tests): ec2-us-east-1|1695930360 starts at the labelled onset 18:10 UTC
  (the "unrelated issue" 21:00-21:50 range is ignored), end = last notification because "As of 8:37
  PM PDT, we observed recovery of the underlying subsystem" is not a full-recovery statement;
  sso 2022-07-18 19:35-23:38 (onset + "once again" range); route53resolver-us-west-2 2023-09-03 starts
  12:30 ("logs from 5:30 AM PDT are not being delivered"); internetconnectivity-ap-southeast-2
  2024-07-11 ends 02:01 ("ending impact at 7:01 PM PDT"); management-console 2024-10-22 only
  eu-central-2 (the us-east-2 workaround endpoint is ignored); bedrock-us-west-2 2025-02-12
  us-east-1;us-east-2;us-west-2, multi_region.
- Spot-checked ~25 incidents against their messages; times as written.

## Comparison with aws_status_feed (overlap 2022-05-16 .. 2023-04-26)
- Same incidents: all 64 HD events in the overlap have the same `service|date` key in the feed
  (63 inside the feed's window + apigateway-eu-west-1|1652721211, also in the feed); 0 feed
  incidents in the window are missing from HD.
- Same times: start, end, first and last notification equal within 1 min for all 63 (feed stamps
  have minute resolution, HD seconds). Same regions and time_source for all 63 (after the review fixes too). 4 titles differ only
  by the `[RESOLVED]` prefix.
- Monthly counts are identical from 2022-06 to 2023-04 (2, 6, 3, 8, 9, 3, 9, 1, 8, 3, 7).
- Rate: feed 118-124 incidents/year 2018-2021, 60 in 2022; HD ~37/year in 2023-24 and 2024-25. The
  drop starts in the feed in 2022, i.e. it is AWS posting fewer public events, not a source difference.
- **Verdict: comparable; can be combined** by taking aws_status_feed up to 2022-05-15 and
  aws_health_dashboard from 2022-05-16 (or union on incident_id, which is identical in the overlap).
  Differences to keep in mind: HD has no first_seen/last_seen, both `severity_raw` are peak levels
  (feed: peak over snapshots; 1 of 64 overlapping events differs), HD impacts add the impacted
  services, and
  the 2024-04-11..2024-05-27 gap.

## Phase 3: review_url and source_id
- `review_url` (and `has_review`) from the raw `event_log` messages (the `<a href>` is kept there; `description` is plain text).
  1 event: multipleservices-us-east-1|1686683280 (061323, Lambda 2023-06-13; added 2023-10-20).
  The Kinesis 2024-07-30 event (multipleservices-us-east-1|1722379253) has no link in the 2025may27 pull,
  although the official PES 073024 exists.
- Impacts: `source_id` = the HD key (also for the impacted-service rows).
