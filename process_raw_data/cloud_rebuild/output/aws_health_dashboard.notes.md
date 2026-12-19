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
- start/end: same text rules as aws_status_feed (`aws_common.times_from_updates`, see that notes
  file), each message anchored on its own timestamp; a time without zone is read in
  America/Los_Angeles time at that timestamp (`zone_assumed`, 0 rows).
- `title` = event `summary`, else the last log entry's summary. `description` = one line per update
  `"YYYY-MM-DD HH:MM UTC <message>"` plus `Impacted services: ...`. `severity_raw` = event `status`.
- Location: region of the service id (or overview `region_id`) plus the regions of the impacted
  services -> `service_id`, `regional` (or `multi_region` if the impacted services are in other
  regions; 0 rows in practice). Global services: same text rules as the feed (regions written in the
  text -> `text`; "all regions"/"globally" -> `global`). The arn region (often `global` or
  `us-east-1` for global services) is not used as a location.
- `first_seen`/`last_seen` are empty: pull times of day are unknown and the pulls are not snapshots.

## Coverage (by start_time year)

| year | incidents | text | text+notification | notification+text | notification |
|---|---|---|---|---|---|
| 2022 (from May 16) | 45 | 44 | 0 | 1 | 0 |
| 2023 | 48 | 46 | 0 | 0 | 2 |
| 2024 | 26 | 24 | 1 | 0 | 1 |
| 2025 (to May 12) | 15 | 15 | 0 | 0 | 0 |

Pull windows: 2022-05-16..2023-04-16, 2023-04-06..2024-03-26, 2024-06-04..2025-05-12 (first/last
event). **Gap: no pull covers 2024-04-11..2024-05-27** (no events 2024-03-26..2024-06-04).
Location: 101 service_id, 10 text, 23 none. Scope: 101 regional, 28 unspecified, 3 multi_region, 2 global.
Flags: end_is_latest_time_in_text 14, multiple_ranges 4, no_time_in_text 3, others 1 each.

## Checks
- known_incidents.csv: Lambda us-east-1 2023-06-13 (posted under connect-us-east-1|1686686723 and
  others) start 18:49 = official; Kinesis us-east-1 2024-07-30 (multipleservices-us-east-1|1722379253)
  start 21:45 = official, end = last update 04:55 (text gives no end time; official 04:37).
  DynamoDB 2025-10-20 is after the last pull.
- Spot-checked ~15 incidents against their messages; times as written.

## Comparison with aws_status_feed (overlap 2022-05-16 .. 2023-04-26)
- Same incidents: all 64 HD events in the overlap have the same `service|date` key in the feed
  (63 inside the feed's window + apigateway-eu-west-1|1652721211, also in the feed); 0 feed
  incidents in the window are missing from HD.
- Same times: start, end, first and last notification equal within 1 min for all 63 (feed stamps
  have minute resolution, HD seconds). Same regions and time_source for all 63. 4 titles differ only
  by the `[RESOLVED]` prefix.
- Monthly counts are identical from 2022-06 to 2023-04 (2, 6, 3, 8, 9, 3, 9, 1, 8, 3, 7).
- Rate: feed 118-124 incidents/year 2018-2021, 60 in 2022; HD ~37/year in 2023-24 and 2024-25. The
  drop starts in the feed in 2022, i.e. it is AWS posting fewer public events, not a source difference.
- **Verdict: comparable; can be combined** by taking aws_status_feed up to 2022-05-15 and
  aws_health_dashboard from 2022-05-16 (or union on incident_id, which is identical in the overlap).
  Differences to keep in mind: HD has no first_seen/last_seen, HD `severity_raw` is the event level
  (feed: status at the last snapshot, can be "0"), HD may add regions of impacted services, and
  the 2024-04-11..2024-05-27 gap.
