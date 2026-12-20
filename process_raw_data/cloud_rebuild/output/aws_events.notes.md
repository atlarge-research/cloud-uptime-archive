# aws_events

One row per real-world AWS event (phase 3). Code: `cloud_rebuild/sources/aws_events.py`; tests
`tests/test_aws_events.py` (fixture `tests/fixtures/aws_status_feed/entries_events.jsonl`: every feed post of
2017-02-28, 2020-11-25, 2021-12-07, 2019-08-31, plus the review fixtures and the Health Dashboard fixtures).
Input: aws_status_feed (777 posts) + aws_health_dashboard (134 events) and their impacts.
Output: `output/aws_events.parquet` (**625 events**), `output/aws_events_impacts.parquet` (1859 rows).

## Rules
- **Health Dashboard events** (2022-05 .. 2025-05) are kept as they are (incident_id = HD key, `posts:1`);
  they already list their impacted services. Feed posts with the same `service|date` key (the 64 overlap
  posts, 1:1) are replaced by the HD event.
- **Feed posts** (2016-11 .. 2022-05) are joined (union of pairs) when
  - `review_url`: they link the same post-event summary, or
  - `same_region_time` / `global_service_time`: they share a region -- or one of them has no region (global
    service) -- AND their impact windows overlap AND either their stated starts are <= 30 min apart or their
    first notifications are <= 30 min apart. A start that is a notification fallback is only compared
    through first notifications. Overlap in a busy region alone never joins posts.
- **Event row**: `incident_id = aws-event:<earliest post id>`; title/description of the primary post (the
  only member with the review link, else the member whose service key the other members' texts name in
  at least half of them, else the earliest). service_id/service_name `;`-joined; start = min, end = max;
  first/last notification and first/last seen = min/max; regions = union; scope recomputed (global if a
  member is global, multi_region if > 1 region); severity/severity_raw = the highest member; review_url =
  primary's, else any member's; time_source = the members' if all equal, else `mixed`; precision = max of
  the members' stated precisions, NA if the member that gives the start (end) has none; time_flags = flags
  of the members giving start and end + `posts:<n>` + `grouped_by:<rules>`.
- **Impacts**: the member posts' impact rows, unchanged (each post's own service, region, times, severity),
  `incident_id` = the event, `source_id` = the original post id (HD: the HD key; for HD impacted
  services also the HD key).

## Counts (by start year)

| year | events | posts | events with > 1 post | with review_url |
|---|---|---|---|---|
| 2016 | 11 | 11 | 0 | 0 |
| 2017 | 101 | 183 | 20 | 1 |
| 2018 | 101 | 141 | 16 | 1 |
| 2019 | 86 | 122 | 20 | 1 |
| 2020 | 94 | 123 | 12 | 1 |
| 2021 | 84 | 118 | 18 | 2 |
| 2022 | 59 | 60 | 1 | 0 |
| 2023 | 48 | 48 | 0 | 1 |
| 2024 | 26 | 26 | 0 | 0 |
| 2025 | 15 | 15 | 0 | 0 |

Event sizes: 1 post 538, 2: 48, 3: 19, 4: 11, 5: 2, 6/7/9/11/49: 1 each, 10: 2.
Note: rows are now comparable in meaning (one event), but the feed era is still "one event, many
posts -> one row" while the HD era was one row per event already; the drop 2021 -> 2022 in events
(84 -> 59) is smaller than in posts (118 -> 60).

## Evaluation
- **Overlap with the Health Dashboard (2022-05-16 .. 2023-04-26):** the 64 feed posts are 1:1 with HD events,
  so the reference has 0 same-event pairs and recall is undefined. Grouping the feed posts with the rules
  gives 5 pairs that HD keeps as separate events (precision 0/5 against HD): `multipleservices-me-central-1`
  + `s3-me-central-1` 2022-10-06, `route53` + `route53-us-gov-west-1` 2022-10-11, and three
  `import-export*` posts of 2023-02-26 (3 pairs). All have identical titles and impact windows: AWS posted
  the same incident under several keys. In aws_events these stay separate because HD events are kept as
  they are.
- **Known events** (pairwise recall 0.998 over 1306 pairs): S3 us-east-1 2017-02-28 49 posts -> 1 event;
  Kinesis 2020-11-25 10 us-east-1 posts (+ CloudFront, global) -> 1 event; us-east-1 2021-12-07 9 posts ->
  1 event (same PES link 12721); Seoul 2018-11-21 10 posts -> 1; Tokyo 2019-08-23 EC2 + RDS -> 1 (PES 56489);
  us-east-1 power loss 2019-08-31 (EC2, RDS, WorkSpaces) -> 2 events: EC2's start is a fallback (its onset
  "At 4:33 AM PDT one of ten data centers ... saw a failure" is not a recognised onset) and its first
  notification is 66 min after RDS's.
- **Kept separate:** 12 pairs of feed events share a region and overlap in time but start (and first
  notifications) > 30 min apart (e.g. rds/ec2 us-east-1 2017-10-13, iam/cloudformation 2018-05-03,
  sagemaker/deepracer/batch us-east-1 2020-08-31, the 2019-08-31 power loss). Some are probably
  one event; the rule prefers not to merge.
- Sensitivity (window 15/30/45/60 min): 559/551/548/542 events; known events unchanged except the
  2019-08-31 power loss (1/2/3/3 of 3 posts joined). 30 min is used.

## Grouped events (20 random, seed 1, plus the largest)
- aws-event:ec2-us-west-1|1486690069 posts=2 2017-02-10 00:52-02-10 04:01 regions=us-west-1 | [RESOLVED] Network Connectivity | ec2-us-west-1;lambda-us-west-1 | same_region_time
- aws-event:ec2-us-east-1|1501716971 posts=3 2017-08-02 23:24-08-03 00:31 regions=us-east-1 | [RESOLVED] Network Connectivity | ec2-us-east-1;rds-us-east-1;redshift-us-east-1 | same_region_time
- aws-event:ec2-us-east-2|1527752189 posts=2 2018-05-31 07:11-05-31 07:45 regions=us-east-2 | [RESOLVED] Internet Connectivity | ec2-us-east-2;internetconnectivity-us-east-2 | same_region_time
- aws-event:workspaces-ap-northeast-2|1542848776 posts=10 2018-11-21 23:15-11-22 01:58 regions=ap-northeast-2 | [RESOLVED] DNS Resolution Issues | workspaces-ap-northeast-2;apigateway-ap-northeast-2;awsiot-ap-northeast-2;ec2-ap-northeast-2;elasticbeanstalk- | 
- aws-event:ec2-eu-west-2|1547258341 posts=3 2019-01-12 01:33-01-12 03:12 regions=eu-west-2 | [RESOLVED] Network Connectivity | ec2-eu-west-2;lambda-eu-west-2;rds-eu-west-2 | same_region_time
- aws-event:cloudwatch-us-west-2|1553710396 posts=3 2019-03-27 17:40-03-27 19:44 regions=us-west-2 | [RESOLVED] Delayed Metrics | autoscaling-us-west-2;certificatemanager-us-west-2;cloudwatch-us-west-2 | same_region_time
- aws-event:certificatemanager-us-east-1|1553876764 posts=2 2019-03-29 15:41-03-29 19:59 regions=us-east-1 | [RESOLVED] Increased API Error Rates | certificatemanager-us-east-1;cloudfront | global_service_time
- aws-event:glue-us-east-1|1561655416 posts=4 2019-06-27 16:21-06-27 21:36 regions=us-east-1 | [RESOLVED] Increased Error Rates | athena-us-east-1;glue-us-east-1;iotanalytics-us-east-1;redshift-us-east-1 | same_region_time
- aws-event:ec2-eu-west-2|1561864621 posts=3 2019-06-30 02:40-06-30 05:15 regions=eu-west-2 | [RESOLVED] Increased API Error Rates | ec2-eu-west-2;elb-eu-west-2;cloudwatch-eu-west-2 | same_region_time
- aws-event:rds-us-east-1|1567260966 posts=2 2019-08-31 12:40-08-31 21:15 regions=us-east-1 | [RESOLVED] Connectivity Issues | rds-us-east-1;workspaces-us-east-1 | same_region_time
- aws-event:cloudformation-eu-central-1|1573552926 posts=4 2019-11-12 07:35-11-12 13:00 regions=eu-central-1 | [RESOLVED] Increased Stack Create, Delete and Upda | cloudformation-eu-central-1;ec2-eu-central-1;rds-eu-central-1;autoscaling-eu-central-1 | same_re
- aws-event:internetconnectivity-eu-west-3|1579717555 posts=2 2020-01-22 18:00-01-22 19:28 regions=eu-west-3 | [RESOLVED] Network Connectivity | ec2-eu-west-3;internetconnectivity-eu-west-3 | same_region_time
- aws-event:sqs-ap-northeast-1|1587379347 posts=4 2020-04-20 09:56-04-20 13:50 regions=ap-northeast-1 | [RESOLVED] Elevated Error Rates | sqs-ap-northeast-1;cloudformation-ap-northeast-1;cloudwatch-ap-northeast-1;lambda-ap-northeast-1 | same_region_time
- aws-event:ec2-us-east-1|1602233331 posts=2 2020-10-09 04:37-10-09 18:10 regions=us-east-1 | [RESOLVED] Network connectivity issues | ec2-us-east-1;lambda-us-east-1 | same_region_time
- aws-event:elb-ap-northeast-2|1608306650 posts=2 2020-12-18 08:30-12-18 15:56 regions=ap-northeast-2 | [RESOLVED] NLB의 네트워크 연결 관련 | Network connectivity  | elb-ap-northeast-2;natgateway-ap-northeast-2 | same_region_time
- aws-event:ec2-us-east-1|1608329580 posts=3 2020-12-18 19:30-12-18 21:45 regions=us-east-1 | [RESOLVED] Traffic Impacted for NAT Gateways | ec2-us-east-1;elb-us-east-1;privatelink-us-east-1 | same_region_time
- aws-event:kinesis-us-west-2|1610053270 posts=3 2021-01-07 20:40-01-07 21:07 regions=us-west-2 | [RESOLVED] Increase Error Rate | events-us-west-2;kinesis-us-west-2;cloudwatch-us-west-2 | same_region_time
- aws-event:connect-us-east-1|1617678631 posts=3 2021-04-06 01:57-04-06 04:25 regions=us-east-1 | [RESOLVED] Degraded Amazon Connect login performan | connect-us-east-1;workmail-us-east-1;elb-us-east-1 | same_region_time
- aws-event:cloudwatch-af-south-1|1637641175 posts=2 2021-11-23 03:30-11-23 09:32 regions=af-south-1 | [RESOLVED] Metric Stream Delivery Delays | cloudwatch-af-south-1;events-af-south-1 | same_region_time
- aws-event:pinpoint-us-east-1|1642185596 posts=2 2022-01-14 13:14-01-14 19:38 regions=us-east-1 | [RESOLVED] Pinpoint Sending/Receiving Delays | pinpoint-us-east-1;sns-us-east-1 | same_region_time
Largest:
- aws-event:ec2-us-east-1|1488310666 posts=49 2017-02-28 17:37-03-01 04:10 regions=us-east-1 | [RESOLVED] Increased Error Rates | same_region_time
- aws-event:kinesis-us-east-1|1606314960 posts=11 2020-11-25 13:15-11-26 11:49 regions=us-east-1 | [RESOLVED] Increased API Error Rates | global_service_time+same_region_time
- aws-event:lambda-us-east-1|1498180054 posts=10 2017-06-23 00:31-06-23 09:45 regions=us-east-1 | [RESOLVED] Increased API Error Rates and Latencies | same_region_time
- aws-event:workspaces-ap-northeast-2|1542848776 posts=10 2018-11-21 23:15-11-22 01:58 regions=ap-northeast-2 | [RESOLVED] DNS Resolution Issues | same_region_time
- aws-event:connect-us-east-1|1638896019 posts=9 2021-12-07 15:25-12-08 10:20 regions=us-east-1 | [RESOLVED] Degraded Contact Handling | review_url
- aws-event:s3-us-east-2|1538766090 posts=7 2018-10-05 18:47-10-05 19:38 regions=us-east-2 | [RESOLVED] Increased Error Rates | same_region_time
- aws-event:workspaces-ap-southeast-2|1579750287 posts=6 2020-01-23 00:04-01-23 07:44 regions=ap-southeast-2 | [RESOLVED] Increased API Error Rates | same_region_time
- aws-event:ram-us-west-2|1553757596 posts=5 2019-03-28 06:15-03-28 09:35 regions=us-west-2 | [RESOLVED] API Latencies and Error Rate | same_region_time
- aws-event:autoscaling-us-west-2|1538428181 posts=5 2018-10-01 19:32-10-01 23:55 regions=us-west-2 | [RESOLVED] Increased Launch Latencies | same_region_time
- aws-event:ec2-us-east-1|1527804823 posts=4 2018-05-31 21:52-06-01 00:42 regions=us-east-1 | [RESOLVED] Instance Connectivity Issues | same_region_time

## review_url
Links to aws.amazon.com/message/<id>/ found in the raw post HTML (feed: every version of the post and
its attached follow-up; HD: raw event_log messages, which keep the `<a href>`). 8 events have one (7 from links, 1 from the list):
41926 (S3 2017-02-28), 74876 (Seoul 2018-11-21; the official list has 74876-2), 56489 (Tokyo 2019-08-23),
11201 (Kinesis 2020-11-25, via the "Additional Information" follow-up), 17908 (Tokyo Direct Connect
2021-09-01), 12721 (us-east-1 2021-12-07), 061323 (Lambda 2023-06-13, HD). Checked against the official list
https://aws.amazon.com/premiumsupport/technology/pes/ : of its 8 PES in the archive period, 7 are linked in
the text. The 8th, 073024 (Kinesis 2024-07-30), has no link in the 2025may27 pull; it is filled from the list:
an official PES that no event links goes to the one event that starts within 1 day of the PES date, has
the PES region and the PES service (incl. impacted services) -> multipleservices-us-east-1|1722379253 (the only
candidate), flag `review_url_from_pes_list`. With 0 or several candidates nothing is filled. All 8 found now. No linked id is outside the official list. All 7 checked by hand: date, region and
service match the PES title.
