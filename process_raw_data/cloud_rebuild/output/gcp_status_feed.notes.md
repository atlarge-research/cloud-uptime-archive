# gcp_status_feed

Source: snapshot `json-feed.html` of status.cloud.google.com, 2150 distinct versions
(Nov 2017 - 26 Apr 2025). Code: `cloud_rebuild/sources/gcp_status_feed.py`, `gcp_common.py`.
Comparison: `python -m cloud_rebuild.sources.gcp_compare <dir with 20xx_fixed_infra_cloud.parquet>`.
Outputs:
- `output/gcp_status_feed.parquet` + `_impacts.parquet`: one row per post (one GCP record).
- **`output/gcp_events.parquet` + `output/gcp_events_impacts.parquet`: one row per event.**
  Posts that GCP itself links into one event are joined (see "Events" below). This is the release table.

Tests: `tests/test_gcp_status_feed.py` (75 tests). Fixtures are 7 trimmed real versions plus
`final_records*.json`, which hold the real final records of 26 incidents named in the code and data reviews.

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
- **Merged posts**: 20 records whose title or newest update is GCP's template "This incident is
  being merged with an existing (or another) incident ... <url>" are dropped. All 20 targets are present.
  The target gets `merged_from:<child id>` in time_flags; its times and text are not changed.
  If the target were missing, the child would be kept and flagged `merged_target_missing`.
  The 19 children: 2 in 2022-05 -> 4Qvmd4q81VnA9RirCMqV, 2Hd52dn3 -> eWat683p, Lvd7FBrP -> fc7GCA6k,
  tNca2hH1 -> pNGXL7ec, Je11MRGk -> 5DLSHVRM, hGG6Cfq3 -> zpBMVGTU, BWK7QzFB -> dS9ps52M,
  7 on 2023-06-13 -> VuCtCwkRXueAyusvrXfG, 2 -> QGLbjf9r, agVmSRSd -> TzTbUF4s, eRgqHQLk -> PtQCvMMd,
  8n96oHYY -> UbJv334d ("merged with another incident").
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
     Multi-region names in the same kind of clause are mapped: "US multi-region", "EU
     multi-regions", "Asia multi-region", "Multi-region/US", "multi-region: eu" -> `us` / `eu` /
     `asia` (`Europe` -> `europe`). Any multi-region gives scope multi_region (17 rows). Not mapped:
     "us-central" (old App Engine name, ambiguous) and "the US region" (not stated as a multi-region).
     Otherwise 1 region -> regional, >1 -> multi_region.
  4. Else regions="", location_source=`none`, scope=`unspecified`.
  5. **Global scope** is decided separately and overrides 1-4 (regions are kept):
     - a title starting `Global:` (flag `global_from_title`, 61 rows), or
     - an explicit statement in a clause (flag `global_from_text`, 28 rows): "<impacted|failing|
       requests|operations|...> globally", "globally <impacted|affected|...>", "global outage".
       Not when the clause is negated or partial ("some", "a few", "certain", "subset").
       The bare word "global" is never used (it is often a product name: "Global Load Balancer",
       the Cloud Logging "global region").
- Impact window and onset stated in the text: diagnostic only; feed start/end are kept. See below.
- **Relations between rows** (all rows are kept):
  - `linked_to:<id>`: the title or an update names another incident of this output by its
    status-page URL, e.g. old-format child posts "linked to a single Google incident ... please
    visit .../incident/zall/20003". 201 flags on 198 rows, mostly 2019-2021. Era links are
    resolved, and no link points outside the output.
  - `possible_duplicate_of:<id>`: on the later of two rows that
    - share a product (service_name split on `; `),
    - have a title similarity > 0.9 (difflib ratio, lower case),
    - start within 24 h, and
    - overlap or touch (the later start is at most 1 h after the earlier end; a missing end
      counts as the start).

    20 rows. They include all 9 pairs named in the data review, e.g. wkgW3cQ2/VFJvYvv8
    (gap 36 min) and LdVmYRCy/k8vzThdsK (product lists differ).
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
  | `text_onset_earlier` / `text_onset_later` | 253 / 40 | see below |
  | `linked_to:<id>` / `possible_duplicate_of:<id>` | 198 / 20 rows | see relations above |

## Post-incident reviews (review_url)
- A post has a review when one of its updates has a review heading line (the whole line,
  ignoring markdown, optionally followed by a parenthetical):
  - **full**: "Incident Report", "INCIDENT REPORT (Combined GCP / WS)", "ISSUE SUMMARY",
    "Following is the Incident Report ..." (old format: ISSUE SUMMARY, 2017-2020).
  - **mini**: "Mini Incident Report", "Mini-IR", "This is a preliminary Incident Report".

  A sentence such as "We will publish an Incident Report" does not count.
- review_url = the post's own status page URL (`https://status.cloud.google.com/incidents/<id>`;
  `.../incident/<service_key>/<number>` for old posts without a new id).
- If the post has no report but says where it is ("For a full Incident Report, please refer to
  <url>", "The Mini Incident Report is available on the <url>"), review_url is that incident's
  URL and the flag is `review_elsewhere` (10 posts). Links to the G Suite/Workspace dashboard and
  "reports that may follow" are not used.
- **Mini reports count as reviews**, with the flag `mini_review` so users can exclude them.
  GCP posts a Mini Incident Report (a short preliminary report) for most incidents from 2022 on,
  and a full one for the larger ones.
- Posts: 236 with a review (102 mini only). Events: 226 with a review (97 mini only).
  An event takes a full report from any member (primary first), else a mini report.
  1 event has its review only on a member post (flag `review_on_member`).

  | year | events | events with review | of which mini only |
  |---|---|---|---|
  | 2016 | 6 | 0 | 0 |
  | 2017 | 70 | 16 | 0 |
  | 2018 | 90 | 15 | 0 |
  | 2019 | 104 | 18 | 0 |
  | 2020 | 67 | 6 | 0 |
  | 2021 | 91 | 9 | 2 |
  | 2022 | 197 | 42 | 23 |
  | 2023 | 329 | 60 | 40 |
  | 2024 | 160 | 54 | 29 |
  | 2025 | 18 | 6 | 3 |

- Spot-check (10 random posts with a review), each with the heading found:

  | post | kind | heading | date |
  |---|---|---|---|
  | cloud-iam/18001 | full | ISSUE SUMMARY | 2018-07-02 |
  | bigquery/18026 | full | ISSUE SUMMARY | 2017-03-15 |
  | bigquery/18032 | full | ISSUE SUMMARY | 2017-08-02 |
  | compute/19008 | full | # ISSUE SUMMARY | 2019-11-09 |
  | Gt6njQyn | full | **INCIDENT REPORT** | 2022-06-02 |
  | UHoBgMgv | full | Mini, then full | |
  | 4Qvmd4q8 | full | Mini, then full | |
  | MzXRzD5W | full | Mini, then full | |
  | SJKw6R2z | mini | # Mini Incident Report | 2023-08-18 |
  | k8vzThds | mini | # Mini Incident Report | 2022-12-09 |

  All 10 are correct. Posts without a detected review that still mention "incident report" (6)
  are: future reports, reports on the G Suite dashboard, and bigquery/18022 ("Small correction
  to the incident report", where no report or link is in the feed).

## Events (output/gcp_events.parquet)
One row = one event as GCP reported it. Posts are joined only on explicit evidence:
- **Explicit links.** A status-page link in a post counts only in a same-event phrasing. The
  phrasings are the ones found when every one of the 217 link sentences was read; none of the
  217 refers to an unrelated incident:
  - "linked to a single Google incident ... please visit <url>"
  - "For regular status updates, please follow <url>"
  - "Please view all status updates in"
  - "For a full Incident Report, please refer to"
  - "The impact details for GCE are externalized at"
  - "Please follow <url>"
  - "Please refer to/check <url> for the full/more/further details"
  - "This incident ... was found to be a direct cause of another incident ... tracked at"
  - "We believe this issue is linked to"

  This gives 200 link edges inside the output.
- **Strong duplicates.** A `possible_duplicate_of` pair is joined only if the title similarity
  is >= 0.95 with starts <= 3 h apart, or the start and end are identical. This gives 14 of the
  19 pairs. Not joined, e.g. compute/20003/20002 (similarity 0.94, 1 h 48 m apart).
- **Grouping.** Connected posts form one event. The **primary post** (incident_id, title,
  description, text flags) is the one most members point to (e.g. the zall/... parent); ties go
  to the earliest start.
- **Event fields**:
  - start = min, end = max, first/last notification and seen = min/max over members;
  - regions = union; scope = global if any member is global, else from the union;
  - service_name/service_id = the union of products;
  - severity = max over members (severity_raw from that member);
  - precision = max of members (NA if any member's is NA);
  - review as above; `posts:<n>` in time_flags.
- **Impacts**: `gcp_events_impacts` has every post's impact rows, with incident_id = event id and
  `source_id` = the post id. Each row keeps the post's own service, times and severity.
- Counts: 1334 posts -> 1132 events. Event sizes: 1 post 1076, 2 posts 26, 3-12 posts 28,
  plus one of 18 and one of 27.

  | year | posts | events | events with > 1 post |
  |---|---|---|---|
  | 2016 | 6 | 6 | 0 |
  | 2017 | 70 | 70 | 0 |
  | 2018 | 96 | 90 | 4 |
  | 2019 | 144 | 104 | 9 |
  | 2020 | 149 | 67 | 12 |
  | 2021 | 145 | 91 | 15 |
  | 2022 | 204 | 197 | 6 |
  | 2023 | 339 | 329 | 7 |
  | 2024 | 162 | 160 | 2 |
  | 2025 | 19 | 18 | 1 |

  Old-format years (2019-2021) shrink most: per-product posts pointed to a parent.
- 10 examples:

  | event | posts | members |
  |---|---|---|
  | zall/20003 (2020-03-26, "Elevated error rates across multiple GCP services") | 27 | 26 product posts "linked to a single Google incident" |
  | zall/20009 (2020-09-18, asia-east infrastructure) | 18 | per-product posts |
  | 8DhiwfKv (2021-08-24, australia-southeast2) | 12 | BigQuery, SQL, GKE, Pub/Sub, GCS, ... "connectivity issue affecting ..." |
  | cloud-datastore/19006 (2019-11-11) | 11 | 10 product posts "For regular status updates, please follow", plus the duplicate cloud-datastore/19007 |
  | compute/19008 (2019-10-31) | 10 | DNS, App Engine, Filestore, ... "Please refer to compute/19008 for the full impact details" |
  | cloud-networking/21002 (2021-02-12) | 10 | 7 identical "linked to a single Google incident" posts + others |
  | 1xkAB1Km (2021-11-12, networking) | 10 | 10 posts with the same begin, joined by links and identical-time duplicates |
  | fmEL9i2f (2022-07-19, europe-west2 cooling) | 3 | GCE post XVq5om2X, Secret Manager post mLBHeCxh |
  | dS9ps52M (2023-04-25, europe-west9 fire) | 3 | BigQuery post TbcwMSkK, Pub/Sub post j6LfsjxC |
  | cloud-networking/19009 (2019-06-02 US congestion) | 2 | compute/19003 |

- Known incidents on events: same matches as for posts. 6PM5mNd4 (External Proxy LB) now ends
  19:41 (latest member) vs official 19:28, and the europe-west9 event adds europe-southwest1 from its
  Pub/Sub member. Rows are still per-post in the impacts, so per-product times are preserved.

## Severity and time precision
- `severity` from the feed `severity`:

  | feed severity | dashboard label | severity |
  |---|---|---|
  | `low` | Service information | informational |
  | `medium` | Service disruption | degraded |
  | `high` | Service outage | outage |

  Checks:
  - In all 980 new-format records (2020-06 on), `severity` and `status_impact` agree 1:1:
    low = SERVICE_INFORMATION (502), medium = SERVICE_DISRUPTION (395), high = SERVICE_OUTAGE (83).
  - The status-dashboard legend (Google's dashboard help,
    https://docs.cloud.google.com/looker/docs/status-dashboard-help) defines the labels:
    "Service information: the product has a service information update"; "Service disruption:
    major features in the product are unavailable or affected by a known issue"; "Service outage:
    the product is inaccessible to all users".
  - Google does not publish a schema for the JSON `severity` field itself. Old-format records
    (2016-2021) have no `status_impact`, so the same mapping is applied to them unchecked.

  Note: updates carry their own status. 2 low and 3 medium incidents have an update with
  SERVICE_OUTAGE; the incident-level value is kept.
- Counts by year (informational / degraded / outage): 2016 3/1/2, 2017 12/34/24, 2018 0/66/30,
  2019 0/121/23, 2020 0/138/11, 2021 0/137/8, 2022 118/63/23, 2023 268/59/12, 2024 91/43/28,
  2025 12/4/3. `informational` exists only in 2016-2017 and from 2022-05 (see the 2023 note below).
- `start_precision_min` / `end_precision_min` = 1. Feed `begin`/`end` are timestamps to the
  second. End precision is NA when there is no end (10 rows). This is the resolution of GCP's
  own timestamp, not its accuracy: `begin` is often later than the onset in the text (see
  `text_onset_earlier`).

## Impacts table (output/gcp_status_feed_impacts.parquet)
One row per incident x region. An incident with no region gets one row with region ''.
Every incident has at least one row.
- **service**: the incident's products, sorted and `;`-joined. These are the `affected_products`
  titles in the new format; in the old format, the one service_name. **For GCP, `service` can list
  several products**, because the feed does not pair products with locations: it lists the
  affected products and the affected locations separately, never "product X in region Y".
  Crossing them would claim pairs GCP never states, so it is not done. 2516 rows list more than
  one product.
- **region**: each code in the incident's `regions`, including GCP multi-region codes (`us`,
  `eu`, `nam5`, ...).
- **evidence**:
  - `feed_unpaired`: the regions come from the feed location fields.
  - `text`: the regions come from the incident text.
  - Rows without a region use `feed_unpaired`: the product list comes from the feed.
- **Times, precision and severity**: the incident's (the feed has no per-product or per-region times).
- metro / subdivision / country are left empty (filled by the outputs stage).
- 8420 rows for 1334 posts (events table: the same rows, keyed by event; see below). Median 1 row per incident, mean 6.3, max 48 (= regions listed).
  547 rows have no region; 61 region codes; 253 distinct `service` values.

  | year | feed_unpaired | text |
  |---|---|---|
  | 2016 | 6 | 0 |
  | 2017 | 56 | 34 |
  | 2018 | 67 | 42 |
  | 2019 | 103 | 65 |
  | 2020 | 94 | 113 |
  | 2021 | 63 | 220 |
  | 2022 | 1982 | 23 |
  | 2023 | 3781 | 3 |
  | 2024 | 1547 | 2 |
  | 2025 | 220 | 0 |

  Region lists are still product-wide (see limitations), so many rows mean "the product is
  offered there", not "this region was hit". Use `scope`, or weight per incident, for breadth.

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
| 2024 | 162 | 51 | 12 |
| 2025 | 19 | 6 | 1 |
| total | 1334 | 281 | 44 |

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

## Onset stated in the text (flag only)
GCP often sets `begin` to about the time it opened the incident, which is later than the onset
it states in the updates. AWS start_time is the stated onset, so **GCP durations are often
shorter and not directly comparable**.
- Parsed: `beginning|starting [at|on|from] [weekday,] <date> [at] HH:MM <zone>`, taken from the
  newest update that has one (the first such phrase in that update). A date and a zone are
  required. Zones are handled as for windows.
- `text_onset_earlier`: onset more than 30 min before begin.
- `text_onset_later`: onset more than 30 min after begin. Some of these are typos (cloud-sql/17016
  says 2016; bigquery/18025 says Jan 21 18:15 in a post made at Jan 21 00:06 PST), and some are
  onsets of a later phase.

| year | rows | onset stated | earlier > 30 min | earlier > 3 h | earlier > 24 h | later > 30 min |
|---|---|---|---|---|---|---|
| 2016 | 6 | 1 | 0 | 0 | 0 | 0 |
| 2017 | 70 | 14 | 1 | 1 | 1 | 2 |
| 2018 | 96 | 15 | 5 | 2 | 0 | 1 |
| 2019 | 144 | 17 | 8 | 2 | 0 | 1 |
| 2020 | 149 | 50 | 30 | 3 | 0 | 3 |
| 2021 | 145 | 66 | 30 | 6 | 1 | 5 |
| 2022 | 204 | 105 | 49 | 30 | 13 | 13 |
| 2023 | 339 | 128 | 83 | 48 | 15 | 10 |
| 2024 | 162 | 87 | 45 | 23 | 8 | 4 |
| 2025 | 19 | 12 | 2 | 2 | 0 | 1 |
| total | 1334 | 495 | 253 | 117 | 38 | 40 |

Example: cloud-networking/20011 has begin 2020-12-15 10:01Z, while its text says "beginning at
Monday, 2020-12-14 12:00 US/Pacific" (20:00Z, 14 h earlier).

## Coverage (posts by start year, after dropping 20 merged posts)
| year | rows | feed_field | text | none | scope global / multi / regional / unspecified |
|---|---|---|---|---|---|
| 2016 | 6 (Nov-Dec only) | 0 | 0 | 6 | 0 / 0 / 0 / 6 |
| 2017 | 70 | 0 | 15 | 55 | 1 / 7 / 7 / 55 |
| 2018 | 96 | 0 | 29 | 67 | 0 / 6 / 23 / 67 |
| 2019 | 144 | 0 | 43 | 101 | 3 / 13 / 27 / 101 |
| 2020 | 149 | 0 | 63 | 86 | 9 / 7 / 47 / 86 |
| 2021 | 145 | 0 | 97 | 48 | 19 / 34 / 44 / 48 |
| 2022 | 204 | 159 | 24 | 21 | 64 / 68 / 51 / 21 |
| 2023 | 339 | 318 | 8 | 13 | 79 / 173 / 74 / 13 |
| 2024 | 162 | 154 | 2 | 6 | 52 / 81 / 23 / 6 |
| 2025 | 19 (Jan-Mar) | 19 | 0 | 0 | 7 / 10 / 2 / 0 |

Total 1334 posts (1354 feed incidents minus 20 merged posts) = 1132 events (see below).

How to read the counts:
- **2025**: the archive runs to 2025-04-30, and snapshots continue at ~4/day to the end. The last
  snapshot holds 12 / 5 / 2 / 0 incidents for Jan / Feb / Mar / Apr 2025. The last new incident
  was created on 2025-03-30. GCP posted far fewer public incidents from 2025 on; the live feed in
  Dec 2026 holds 8 in 365 days. This is not missing data.
- **2023 peak (339)** comes from `severity=low` posts. GCP used `low` in 2016-2017 (15 rows), not
  at all in 2018-2021, and again from 2022-05-06 (2022 Q2).

  | | 2022 | 2023 | 2024 |
  |---|---|---|---|
  | medium+high | 86 | 71 | 72 |
  | low | 118 | 268 | 91 |

  For trends, filter `severity_raw in (medium, high)` or state that low posts start in 2022 Q2.
  Same-event re-posts explain only ~13 rows of 2023.
- **Months with no incident** (2020-05, 2021-04) are real gaps in posting, not pipeline losses.
  No raw version holds a record beginning in those months. 2021-04 is the month of the
  dashboard format switch (19/20 Apr).
- **Scope jumps in 2022** (unspecified 70% in 2019 -> 10% in 2022 -> 4% in 2023) because the
  feed location fields exist only from 2022-03-25. This is a change in the source, not in outages.
- **Rows are not outages**: old-format multi-product outages are several rows (one per product,
  often flagged `linked_to`), while new-format ones are one row.
- **Precision**: first_seen/last_seen are accurate to about 1 h until 2020-11. After that,
  snapshots dropped from hourly to ~4/day, so they are accurate to about 6 h.
Text-region changes from the review fix (9 incidents), for example:
- google-stackdriver/21002 loses us-central1 ("should not be impacted").
- appengine/18003 and 3 sibling posts lose europe-west1;us-central1 ("outside").
- compute/17003 loses europe-west1 ("all GCE regions except europe-west1").

## Known limitations
- Times are GCP's own `begin`/`end`; the window stated in the report is only flagged.
- Text regions are conservative. A region is dropped when its clause contains exclusion wording
  even if it was impacted (e.g. "resolved everywhere except europe-west1"). Status lists
  ("us-central1: In progress") and command examples are not used. "us-central" and "the US
  region" are not mapped.
- **Region lists are product-wide.** GCP's feed often lists every region of the product: 189 rows
  have >= 20 regions (130 multi_region, 59 global). Examples: the Apigee SAML portal lists 39
  regions + Global, and Storage Transfer lists 35. This is GCP's own data, but it inflates
  "regions affected together".
- `regions` mixes region codes (`us-central1`) and GCP multi-region codes (`us`, `eu`,
  `europe`, `asia`, `nam5`, ...). Multi-region codes come from the feed or from the text mapping above.
- Global scope from text is conservative and **under-counts global**. For example "delays in
  mirroring for Bitbucket globally" (UwUpRmYL..., multi_region with 25 feed regions) and
  "Unable to connect to Cloud Shell globally" (zall/21004) are not global, because the
  statement shapes are not in the list.
- Feed fields often list every region (+Global) for global products. dS9ps52MUnxQfyDGPfkY
  (europe-west9 fire) is scope global: the feed lists `Global` and an update says
  "Cloud Console: Experienced a global outage".
- Removed, duplicate and linked child posts are kept. Use the `removed_from_feed`,
  `possible_duplicate_of:` and `linked_to:` flags to filter or group them.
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
