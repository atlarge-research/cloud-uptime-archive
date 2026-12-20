# aws_events

One row per real-world AWS event (phase 3). Code: `cloud_rebuild/sources/aws_events.py`; tests
`tests/test_aws_events.py` (fixture `tests/fixtures/aws_status_feed/entries_events.jsonl`: every feed post of
2017-02-28, 2020-11-25, 2021-12-07, 2019-08-31, 2021-12-22 and 2020-10-09, plus the review fixtures and the
Health Dashboard fixtures).
Input: aws_status_feed (777 posts) + aws_health_dashboard (134 events) and their impacts.
Output: `output/aws_events.parquet` (**654 events**), `output/aws_events_impacts.parquet` (1859 rows).

## Rules
- **Health Dashboard events** (2022-05 .. 2025-05) are kept as they are (incident_id = HD key, `posts:1`);
  they already list their impacted services. Feed posts with the same `service|date` key (the 64 overlap
  posts, 1:1) are replaced by the HD event. **HD keys are not always one real event**: in the overlap AWS
  posted 2 events under 2 keys each with identical accounts (me-central-1 S3 / multipleservices 2022-10-06,
  Route 53 / Route 53 GovCloud 2022-10-11) and the Snowball ordering issue of 2023-02-26 under 3 keys (same
  onset and text, per-region recoveries 08:15 / 10:07 / 10:44 UTC). These stay separate rows; HD-era event
  counts slightly overcount events.
- **Feed posts** (2016-11 .. 2022-05) are joined by evidence edges (`pair_rule`):
  - `review_url`: both link the same post-event summary (any timing);
  - otherwise the posts must share a region, their windows must overlap, and one of
    - `same_onset`: stated starts <= 1 min apart;
    - `near_identical_window`: stated starts <= 5 min and ends <= 15 min apart;
    - `text_reference`: one post's text names the other's service (key or service name, ordinary-word
      keys such as events/config/connect excluded) and the stated starts -- or, when a start is a
      notification fallback, the first notifications -- are <= 30 min apart;
    - `same_az_cause`: both describe impact in a single Availability Zone, one names a physical cause
      (power, thermal, cooling, temperature), no two different AZ IDs, stated starts <= 3 h apart.
  - Two different stated onsets are never joined because the first notifications agree. A post without a
    region (CloudFront, IAM, ...) is not a wildcard: it joins only through `text_reference` or `review_url`.
- **No transitive chains.** Pairs form candidate components; each is accepted around an anchor (the member
  with most direct edges; ties: review link, earliest): members with a direct edge to the anchor, then
  members with an explicit edge (`review_url`, `text_reference`, `same_az_cause`) to a member already in;
  the rest is grouped again the same way. Every member but the anchor has its edge in time_flags:
  `grouped_by:<rule>(<member post> -> <peer post>)`.
- **Onset parsing addition**: "At 4:33 AM PDT one of 10 datacenters ... saw a failure of utility power" (`At T
  ... saw/experienced/suffered/had/lost a failure/loss/outage of`) is an onset (changes 1 feed post:
  ec2-us-east-1|1567257765 now starts 11:33Z instead of its first notification 13:22Z).
- **Event row**: `incident_id = aws-event:<earliest post id>`; title/description of the primary post (the
  only member with the review link, else the member whose service key the other members' texts name in at
  least half of them, else the earliest). service_id/service_name `;`-joined; start = min, end = max;
  first/last notification and first/last seen = min/max; regions = union; scope recomputed (global if a
  member is global, multi_region if > 1 region); severity/severity_raw = the highest member; time_source =
  the members' if all equal, else `mixed`; precision = max of the members' stated precisions, NA if the
  member giving the start (end) has none; time_flags = flags of the members giving start and end +
  `posts:<n>` + the evidence edges.
- **Reviews**: `has_review` = True when a PES exists for the event (linked in a member's text, or matched
  from the official list, see below); `review_url` = the canonical event-specific URL (all 8 resolve to
  their PES page).
- **Impacts**: the member posts' impact rows, unchanged (each post's own service, region, times, severity),
  `incident_id` = the event, `source_id` = the original post id (HD: the HD key, also for impacted services).

## Counts (by start year)

| year | events | posts | events with > 1 post | has_review |
|---|---|---|---|---|
| 2016 | 11 | 11 | 0 | 0 |
| 2017 | 107 | 183 | 16 | 1 |
| 2018 | 107 | 141 | 15 | 1 |
| 2019 | 93 | 122 | 16 | 1 |
| 2020 | 100 | 123 | 10 | 1 |
| 2021 | 88 | 118 | 17 | 2 |
| 2022 | 59 | 60 | 1 | 0 |
| 2023 | 48 | 48 | 0 | 1 |
| 2024 | 26 | 26 | 0 | 1 |
| 2025 | 15 | 15 | 0 | 0 |

Event sizes (posts): {1: 579, 2: 44, 3: 17, 4: 7, 5: 1, 7: 1, 9: 1, 10: 2, 11: 1, 49: 1}. Evidence edges: {'same_onset': 157, 'text_reference': 13, 'near_identical_window': 11, 'review_url': 9, 'same_az_cause': 3}.
The feed era is "one event, several per-service posts -> one row"; the HD era was one row per event (with
the double-posting above).

## Evaluation
- **Known events (event level):** S3 us-east-1 2017-02-28: 49 posts -> 1 event (anchor + 47 by same onset 17:37Z;
  S3 itself, whose start is a fallback, by a text reference: the Redshift post names S3); Kinesis 2020-11-25: 10 us-east-1 posts + CloudFront (its text: "expect full
  recovery once the on-going Kinesis issue is resolved") -> 1; us-east-1 2021-12-07: 9 posts -> 1 (PES link
  12721); Seoul 2018-11-21: 10 -> 1; Tokyo 2019-08-23 EC2 + RDS -> 1 (PES 56489); us-east-1 2019-08-31
  single-AZ power loss EC2 + RDS + WorkSpaces -> 1 (`same_az_cause`; EC2 states the 4:33 AM PDT utility-power
  failure, WorkSpaces the loss of power, RDS the single-AZ connectivity loss from 5:40 AM PDT). Before the
  onset fix EC2's start was its first notification 13:22Z, 54 min *before* RDS's (14:16Z) and 33 min before
  WorkSpaces' (13:55Z); the earlier note saying "66 min after" was wrong.
- **Negative same-region cases (tests):** us-east-1 2021-12-22: the EC2 single-data-center power loss
  (12:11Z) stays separate from SSO + Directory Service (12:09Z; SSO hands over to the Directory Service post,
  neither mentions power), and from Elastic Beanstalk; us-east-1 2020-10-09: the EC2 VPC single-cell issue
  and the Lambda invoke errors 58 min later stay separate.
- **Overlap with the Health Dashboard (2022-05-16 .. 2023-04-26):** HD IDs are not one-event ground truth
  (see above), so I hand-labelled every candidate pair (feed posts sharing a region, or one without region,
  with overlapping windows): 4 pairs, all the same real event (me-central-1 S3 pair, Route 53 pair, and the
  global Snowball post with each GovCloud Snowball post; the two GovCloud posts are not candidates because
  their regions differ, though they describe the same issue too). The rules join 2 of them (precision 2/2,
  recall 2/4): the Snowball posts are not joined (one has no region and no text reference; the windows end
  2 h apart). Candidate selection only sees same-region or regionless pairs with overlapping windows; pairs
  in different regions are never candidates. Against raw HD IDs the score is 0/2 with 0 positive pairs, which
  says nothing about precision.
- **Audit sample of the earlier version (phase-3 review):** 40 of 87 groups read, 1 likely wrong (2021-12-22,
  now split) and some weak joins (2020-10-09 EC2/Lambda now split; others re-checked through the new edges).
- Sensitivity: the old timing-only rule (30 min, notifications) gave 625 events; the evidence rules give 654.

## Grouped events (20 random multi-post events, seed 1)
- aws-event:ec2-us-west-1|1486690069 posts=2 2017-02-10 00:52-02-10 04:01 us-west-1 | [RESOLVED] Network Connectivity | ec2-us-west-1;lambda-us-west-1 | same_onset
- aws-event:lambda-eu-west-1|1503513333 posts=3 2017-08-23 17:35-08-23 19:15 eu-west-1 | [RESOLVED] Increased API Error Rates | apigateway-eu-west-1;batch-eu-west-1;lambda-eu-west-1 | same_onset
- aws-event:cloudformation-us-east-1|1513632646 posts=2 2017-12-18 20:35-12-19 02:30 us-east-1 | [RESOLVED] Increased Error Rates and Latencie | cloudformation-us-east-1;emr-us-east-1 | near_identical_window
- aws-event:cloudwatch-us-west-2|1522893741 posts=2 2018-04-05 00:56-04-05 05:15 us-west-2 | [RESOLVED] Increased API Error Rates | cloudwatch-us-west-2;kinesis-us-west-2 | same_onset
- aws-event:elb-us-west-2|1538428470 posts=2 2018-10-01 20:00-10-01 23:48 us-west-2 | [RESOLVED] Increased Provisioning Latencies | elb-us-west-2;workspaces-us-west-2 | same_onset
- aws-event:s3-us-east-2|1538766090 posts=7 2018-10-05 18:47-10-05 19:38 us-east-2 | [RESOLVED] Increased Error Rates | codecommit-us-east-2;ec2-us-east-2;ecr-us-east-2;ecs-us-east-2;firehose-us-east-2;glacier- | same_onset
- aws-event:ram-us-west-2|1553757596 posts=5 2019-03-28 06:15-03-28 09:35 us-west-2 | [RESOLVED] API Latencies and Error Rate | ram-us-west-2;apigateway-us-west-2;appsync-us-west-2;lambda-us-west-2;batch-us-west-2 | near_identical_window+same_onset
- aws-event:management-console|1556210754 posts=2 2019-04-25 16:11-04-25 19:13 us-east-1 | [RESOLVED] Increased Console Error Rates | management-console;sso-us-east-1 | same_onset
- aws-event:sqs-us-east-2|1556905071 posts=4 2019-05-03 17:14-05-03 19:25 us-east-2 | [RESOLVED] Increased Error Rates | awsiot-us-east-2;cloudwatch-us-east-2;lambda-us-east-2;sqs-us-east-2 | same_onset
- aws-event:ec2-ap-northeast-1|1566533746 posts=2 2019-08-23 03:36-08-23 13:05 ap-northeast-1 | インスタンスの接続性について | Instance Availability | ec2-ap-northeast-1;rds-ap-northeast-1 | review_url
- aws-event:ec2-us-east-1|1567257765 posts=3 2019-08-31 11:33-08-31 21:15 us-east-1 | [RESOLVED] Instances Unavailable | ec2-us-east-1;rds-us-east-1;workspaces-us-east-1 | same_az_cause
- aws-event:cloudwatch-ap-east-1|1573150195 posts=3 2019-11-07 17:15-11-07 18:52 ap-east-1 | [RESOLVED] Increased Error Rates | cloudwatch-ap-east-1;firehose-ap-east-1;kinesis-ap-east-1 | near_identical_window
- aws-event:ec2-eu-central-1|1573546089 posts=3 2019-11-12 07:38-11-12 13:00 eu-central-1 | [RESOLVED] Network Connectivity | ec2-eu-central-1;rds-eu-central-1;autoscaling-eu-central-1 | same_onset+text_reference
- aws-event:internetconnectivity-eu-west-3|1579717555 posts=2 2020-01-22 18:00-01-22 19:28 eu-west-3 | [RESOLVED] Network Connectivity | ec2-eu-west-3;internetconnectivity-eu-west-3 | same_onset
- aws-event:ec2-eu-west-2|1598350861 posts=2 2020-08-25 09:05-08-25 19:45 eu-west-2 | [RESOLVED] Instance Connectivity | ec2-eu-west-2;rds-eu-west-2 | same_onset
- aws-event:kinesis-us-east-1|1606314960 posts=11 2020-11-25 13:15-11-26 11:49 us-east-1 | [RESOLVED] Increased API Error Rates | awsiot-us-east-1;cloudwatch-us-east-1;cognito-us-east-1;ecs-us-east-1;eks-us-east-1;events | same_onset+text_reference
- aws-event:elb-ap-northeast-2|1608306650 posts=2 2020-12-18 08:30-12-18 15:56 ap-northeast-2 | [RESOLVED] NLB의 네트워크 연결 관련 | Network connecti | elb-ap-northeast-2;natgateway-ap-northeast-2 | same_onset
- aws-event:signin-us-east-1|1623264111 posts=2 2021-06-09 14:46-06-09 18:37 us-east-1 | [RESOLVED] Increased Latencies for SAML Sign- | management-console;signin-us-east-1 | text_reference
- aws-event:internetconnectivity-us-gov-west-1|1635874351 posts=2 2021-11-02 17:32-11-02 20:10 us-gov-west-1 | [RESOLVED] Network Connectivity in US-GOV-WES | internetconnectivity-us-gov-west-1;ec2-us-gov-west-1 | text_reference
- aws-event:cloudwatch-af-south-1|1637641175 posts=2 2021-11-23 03:30-11-23 09:32 af-south-1 | [RESOLVED] Metric Stream Delivery Delays | cloudwatch-af-south-1;events-af-south-1 | same_onset

## review_url / has_review
Links to aws.amazon.com/message/<id>/ found in the raw post HTML (feed: every version of the post and its
attached follow-up; HD: raw event_log messages, which keep the `<a href>`). The legacy id `74876` posted for
Seoul 2018-11-21 redirects to the AWS homepage; it is normalised to the canonical `74876-2` (explicit alias
table `aws_common.PES_ALIASES`, flag `review_url_alias_normalised`); coverage is checked on exact ids only (no
prefix matching). Official list https://aws.amazon.com/premiumsupport/technology/pes/ : 8 PES in the archive
period. 7 are linked in the text: 41926 (S3 2017-02-28), 74876-2 (Seoul 2018-11-21), 56489 (Tokyo
2019-08-23), 11201 (Kinesis 2020-11-25, via the "Additional Information" follow-up), 17908 (Tokyo Direct
Connect 2021-09-01), 12721 (us-east-1 2021-12-07), 061323 (Lambda 2023-06-13, HD). The 8th, 073024 (Kinesis
2024-07-30), has no link in the 2025may27 pull; it is filled from the list: an official PES that no event links
goes to the one event that starts within 1 day of the PES date, has the PES region and the PES service (incl.
impacted services) -> multipleservices-us-east-1|1722379253 (the only candidate), flag
`review_url_from_pes_list`. With 0 or several candidates nothing is filled. All 8 events have
has_review=True and a working review_url; all 8 checked by hand (date, region, service match the PES title).
