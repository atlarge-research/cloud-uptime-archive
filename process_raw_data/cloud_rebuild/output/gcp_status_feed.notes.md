# gcp_status_feed

Source: snapshot `json-feed.html` of status.cloud.google.com, 2150 distinct versions
(Nov 2017 - 26 Apr 2025). Code:
- `cloud_rebuild/sources/gcp_status_feed.py`: posts, relations, stage `run()`;
- `gcp_common.py`: parsing helpers;
- `gcp_events.py`: events.

Comparison: `python -m cloud_rebuild.sources.gcp_compare <dir with 20xx_fixed_infra_cloud.parquet>`.

**Two levels of output (one stage run writes both):**

| file | one row per | rows | use |
|---|---|---|---|
| `gcp_status_feed.parquet` | **post**: one GCP status record, incl. the 20 merged posts | 1354 | source table, lineage |
| `gcp_status_feed_impacts.parquet` | post x region (source_id = incident_id = post id) | 8673 | |
| **`gcp_events.parquet`** | **event**: posts GCP itself links (see "Events") | 1139 | release table |
| **`gcp_events_impacts.parquet`** | member post x region (incident_id = event id, source_id = post id) | 8673 | release table |

Every post's impact rows are in the events impacts, including those of the merged posts.
Unless a section says "events", the counts below are for posts.

Tests: `tests/test_gcp_status_feed.py` (82 tests). Fixtures are 7 trimmed real versions plus
`final_records*.json`, which hold the real final records of 33 incidents named in the code and data reviews.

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
  being merged with an existing (or another) incident ... <url>" are **kept as posts** with flag
  `merged_into:<target>`; the target gets `merged_from:<child>`. All 20 targets are present.
  A child whose target is missing would get `merged_target_missing`. In the events table each
  child is a member of its target's event, and its own impact rows are kept (source_id = the
  child). The 20 children:
  - 2 in 2022-05 -> 4Qvmd4q81VnA9RirCMqV
  - 2Hd52dn3 -> eWat683p, Lvd7FBrP -> fc7GCA6k, tNca2hH1 -> pNGXL7ec, Je11MRGk -> 5DLSHVRM,
    hGG6Cfq3 -> zpBMVGTU, BWK7QzFB -> dS9ps52M
  - 7 on 2023-06-13 -> VuCtCwkRXueAyusvrXfG
  - 2 -> QGLbjf9r, agVmSRSd -> TzTbUF4s, eRgqHQLk -> PtQCvMMd
  - 8n96oHYY -> UbJv334d (wording "merged with another incident")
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
- **Relations between posts** (`post_relations()`): a structured table (source, target, type,
  detail). The human-facing flags are derived from it; all posts are kept.

  | type | detail | pairs | flag | joins an event? |
  |---|---|---|---|---|
  | merged_into | | 20 | `merged_into:` / `merged_from:` | yes (priority 3) |
  | same_event_link | | 220 | (none) | yes (priority 2) |
  | mention | | 220 | `linked_to:<id>` | no |
  | possible_duplicate | identical_window | 4 | `possible_duplicate_of:<id>` | yes (priority 1) |
  | possible_duplicate | title_only | 17 | `possible_duplicate_of:<id>` | **no** |

  - `mention`: any status-page link in the title or updates to another post of the output.
    Era links are resolved; no link points outside the output.
  - `same_event_link`: the link sits in a same-event phrasing (see "Events").
  - `possible_duplicate`: on the later of two posts that
    - share a product (service_name split on `; `),
    - have a title similarity > 0.9 (difflib ratio, lower case),
    - start within 24 h, and
    - overlap or touch (the later start is at most 1 h after the earlier end; a missing end
      counts as the start).

    `identical_window` = the same start and end. The 9 pairs named in the data review are all flagged.
- time_flags:

  | flag | rows | meaning |
  |---|---|---|
  | `no_end` | 10 | no end time |
  | `removed_from_feed` | 18 | gone < 300 days after begin (withdrawn/duplicate posts) |
  | `end_before_start` | 0 | end set to NaT |
  | `location_from_pull` | 0 | location from the GCP pull |
  | `global_from_title` / `global_from_text` | 61 / 28 | see scope rule 5 above |
  | `merged_into:<id>` / `merged_from:<id>` | 20 / 12 targets | merge relation (see above) |
  | `created_vs_first_update` | 5 | `created` and the first update time differ by > 1 h |
  | `start_after_first_notice` | 3 | `begin` is later than the first update or first snapshot (google-stackdriver/19002 by 20 h, rjF86Fbo 20 min, 6sfxucMj 7 min). Not corrected. |
  | `text_window_differs` | 44 | see below |
  | `text_onset_earlier` / `text_onset_later` | 260 / 40 | see below |
  | `linked_to:<id>` / `possible_duplicate_of:<id>` | 220 / 21 pairs | see relations above |
  | `disjoint_impact_windows` | 5 | the report states several windows more than 1 h apart |
  | `mini_review` / `review_elsewhere` | 102 / 13 | see reviews |

## Post-incident reviews (has_review, review_url)
- `has_review` = True when GCP published a report for the post/event (mini included).
  `review_url` = the status page URL of the post/event that has it, or an explicitly linked report.
- A post has its own review when one of its updates has:
  - **full**: a heading line "Incident Report", "INCIDENT REPORT (Combined GCP / WS)",
    "ISSUE SUMMARY", or "Following is the Incident Report ...". Old-format posts also count
    with at least 2 of the section headings SUMMARY / DETAILED DESCRIPTION OF IMPACT /
    ROOT CAUSE / REMEDIATION AND PREVENTION, each on its own line (e.g. bigquery/18022).
  - **mini**: "Mini Incident Report", "Mini-IR", or "This is a preliminary Incident Report".

  Headings are whole lines, ignoring markdown; a trailing parenthetical is allowed. A sentence
  like "We will publish an Incident Report" does not count. Its review_url is its own status
  page (`https://status.cloud.google.com/incidents/<id>`; old posts without a new id use
  `.../incident/<service_key>/<number>`).
- **Linked report** (flag `review_elsewhere`, 13 posts): no report of its own, but an explicit
  pointer to a published one:
  - another status-page incident: "For a full Incident Report, please refer to <url>",
    "The Mini Incident Report is available on the <url>", "A detailed incident report has been
    posted ... <url>";
  - the **Google Workspace / G Suite status dashboard**: "A (mini|full|detailed) incident report
    has been posted on the Google Workspace Status Dashboard [1] ... [1] https://www.google.com/appsstatus/...".
    E.g. eReZJt87 -> appsstatus/dashboard/incidents/jPWZ4p7bTSq65P1b9Gfn (full and mini posted;
    full wins). One legacy G Suite link (zall/20008, bigquery/20006: `appsstatus#...iid=a45de3b2...`)
    no longer resolves. It is mapped to the migrated report
    `https://www.google.com/appsstatus/ir/bd9m3vkqwpvkk4j.pdf` ("Google Cloud Issue Summary,
    Multiple Products - 2020-08-19", checked by hand).

  Phrases about future reports ("may follow", "forthcoming") are not used.
- **Mini reports count as reviews** (has_review True) with flag `mini_review`, so users can
  exclude them. GCP posts a Mini Incident Report for most incidents from 2022 on, and a full one
  for the larger ones.
- **Events**: a full report from any member (primary first), else a mini one; `review_on_member`
  when it is not the primary's.
- Posts: 240 with has_review (102 mini only). **Events: 229 with has_review (97 mini only)**:

  | year | events | events with review | of which mini only |
  |---|---|---|---|
  | 2016 | 6 | 1 | 0 |
  | 2017 | 70 | 16 | 0 |
  | 2018 | 91 | 15 | 0 |
  | 2019 | 106 | 18 | 0 |
  | 2020 | 67 | 7 | 0 |
  | 2021 | 91 | 9 | 2 |
  | 2022 | 198 | 42 | 23 |
  | 2023 | 330 | 61 | 40 |
  | 2024 | 161 | 54 | 29 |
  | 2025 | 19 | 6 | 3 |

  The review-bearing subset is the better-documented incidents, not "the most severe". Mini
  reports dominate from 2022.
- Spot-check (10 random posts with a review) — all correct:

  | post | kind | heading | date |
  |---|---|---|---|
  | cloud-iam/18001 | full | ISSUE SUMMARY | 2018-07-02 |
  | bigquery/18026 | full | ISSUE SUMMARY | 2017-03-15 |
  | bigquery/18032 | full | ISSUE SUMMARY | 2017-08-02 |
  | compute/19008 | full | # ISSUE SUMMARY | 2019-11-09 |
  | Gt6njQyn | full | **INCIDENT REPORT** | 2022-06-02 |
  | UHoBgMgv / 4Qvmd4q8 / MzXRzD5W | full | a Mini report, then a full one | |
  | SJKw6R2z | mini | # Mini Incident Report | 2023-08-18 |
  | k8vzThds | mini | # Mini Incident Report | 2022-12-09 |

  Posts that still mention "incident report" without one detected: future reports
  (cloud-networking/20005 members; that event has a report).

## Events (output/gcp_events.parquet)
One row = one event as GCP reported it. Posts are joined **only on explicit evidence**
(`gcp_events.EVENT_EDGE_TYPES`):
1. **merged_into** (GCP's merge template). The target is always the event's primary post.
2. **same_event_link**: a status-page link in a same-event phrasing. The phrasings were found
   by reading every link sentence:
   - "linked to a single Google incident ... please visit <url>"
   - "For regular status updates, please follow <url>"
   - "Please view all status updates in"
   - "For a full Incident Report, please refer to"
   - "The impact details for GCE are externalized at"
   - "Please follow <url>"
   - "Please refer to/check <url> for the full/more/further details"
   - "This incident ... was found to be a direct cause of another incident ... tracked at"
   - "We believe this issue is linked to"
   - "All future updates will be provided there"
3. **possible_duplicate with identical start and end** (4 pairs).

**Not joined:** title-only duplicates (17 pairs) and plain mentions. Examples:
- Cloud Run 5kFqcg27/H1ezzg8K: separate resolution notices; the first ends 21:39:21, the second
  begins 21:39:45.
- App Engine Flex wkgW3cQ2/VFJvYvv8: "resolved 15:01 PST", then a new onset at 15:52 PST.

They stay flagged `possible_duplicate_of`.

- **Grouping**: connected posts (`gcp_events.components`). The **primary post** (`select_primary`)
  is the one with the most incoming edges of the highest priority (merge > link > duplicate);
  ties go to the earliest start. The event's incident_id, title, description and text flags
  come from the primary.
- **Bounds** (`aggregate_bounds`): taken from the members that provide them.
  - start = earliest member start, with that member's start flags (`text_onset_*`,
    `start_after_first_notice`).
  - end = latest member end, with that member's end flags. `member_without_end` when some
    member has no end; `no_end` only when no member has one (10 events).
  - first/last notification and seen = min/max over members.
  - **The event window is an envelope, not downtime.** When the members' windows have a gap of
    more than 1 h, the event gets `disjoint_impact_windows` and `event_gap_hours:<n>` (the
    largest gap). 4 events:

    | event | gap | posts |
    |---|---|---|
    | xEPvmza98b93ZU9T9bvA | 93 h | 2 (its report lists three disjoint periods totalling 4 h 30 m) |
    | m617oqAS | 13 h | 3 |
    | cyyCpCaf | 4 h | 3 |
    | compute/20006 | 3 h | 6 |

    Single posts whose report states disjoint windows keep their own `disjoint_impact_windows`
    (5). Use the per-post impact rows for downtime comparisons.
  - precision = max of members; NA if any member's is NA or the event has no end.
- **Other fields** (`aggregate_event`, `aggregate_location`, `select_review`):
  - regions = union; scope = global if any member is global, else from the union;
  - service_name/service_id = the union of products;
  - severity = max over members (severity_raw from that member);
  - review as above;
  - `posts:<n>` in time_flags.

  Per-post relation flags (merged_into, linked_to, possible_duplicate_of, review_elsewhere)
  are not copied to the event.
- **Impacts**: `gcp_events_impacts` has every post's impact rows (merged posts included), with
  incident_id = event id and source_id = the post id. Each row keeps the post's own service,
  times and severity.
- Counts: 1354 posts -> 1139 events. Event sizes: 1 post 1081, 2 posts 26, 3-12 posts 30,
  plus one of 18 and one of 27.

  | year | posts | events | events with > 1 post |
  |---|---|---|---|
  | 2016 | 6 | 6 | 0 |
  | 2017 | 70 | 70 | 0 |
  | 2018 | 96 | 91 | 3 |
  | 2019 | 144 | 106 | 7 |
  | 2020 | 149 | 67 | 12 |
  | 2021 | 145 | 91 | 15 |
  | 2022 | 210 | 198 | 9 |
  | 2023 | 351 | 330 | 9 |
  | 2024 | 164 | 161 | 3 |
  | 2025 | 19 | 19 | 0 |

  Old-format years (2019-2021) shrink most: there, per-product posts pointed to a parent.
- 10 examples:

  | event | posts | members |
  |---|---|---|
  | zall/20003 (2020-03-26, "Elevated error rates across multiple GCP services") | 27 | 26 product posts "linked to a single Google incident" |
  | zall/20009 (2020-09-18, asia-east infrastructure) | 18 | per-product posts |
  | 8DhiwfKv (2021-08-24, australia-southeast2) | 12 | BigQuery, SQL, GKE, Pub/Sub, GCS, ... |
  | cloud-datastore/19006 (2019-11-11) | 11 | 10 product posts "For regular status updates, please follow" + cloud-datastore/19007 |
  | compute/19008 (2019-10-31) | 10 | DNS, App Engine, Filestore, ... "Please refer to compute/19008 for the full impact details" |
  | VuCtCwkR (2023-06-13, global latency) | 8 | 7 merged posts (Apigee, Networking, Dataflow, SQL, Memorystore, Filestore, GCE) |
  | fmEL9i2f (2022-07-19, europe-west2 cooling) | 3 | GCE post XVq5om2X, Secret Manager post mLBHeCxh |
  | dS9ps52M (2023-04-25, europe-west9 fire) | 4 | merged post BWK7QzFB, BigQuery post TbcwMSkK, Pub/Sub post j6LfsjxC |
  | PtQCvMMd (2024-06-25, Chronicle/Mandiant) | 2 | merged post eRgqHQLk (own window 06-26 14:27 - 06-27 05:09 kept in impacts) |
  | cloud-networking/19009 (2019-06-02 US congestion) | 2 | compute/19003 |

- Known incidents on events: same matches as for posts. 6PM5mNd4 (External Proxy LB) ends
  19:41 (latest member) vs official 19:28. The europe-west9 event adds europe-southwest1 from
  its Pub/Sub member.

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
  2019 0/121/23, 2020 0/138/11, 2021 0/137/8, 2022 120/65/25, 2023 279/59/13, 2024 91/45/28 (posts),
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
  Crossing them would claim pairs GCP never states, so it is not done. 2650 rows list more than
  one product.
- **region**: each code in the incident's `regions`, including GCP multi-region codes (`us`,
  `eu`, `nam5`, ...).
- **evidence**:
  - `feed_unpaired`: the regions come from the feed location fields.
  - `text`: the regions come from the incident text.
  - Rows without a region use `feed_unpaired`: the product list comes from the feed.
- **Times, precision and severity**: the incident's (the feed has no per-product or per-region times).
- metro / subdivision / country are left empty (filled by the outputs stage).
- 8673 rows for 1354 posts; the events impacts are the same rows keyed by event. Median 1 row
  per post, mean 6.4, max 48 (= regions listed). 553 rows have no region; 61 region codes;
  258 distinct `service` values.

  | year | feed_unpaired | text |
  |---|---|---|
  | 2016 | 6 | 0 |
  | 2017 | 56 | 34 |
  | 2018 | 67 | 42 |
  | 2019 | 103 | 65 |
  | 2020 | 94 | 113 |
  | 2021 | 63 | 220 |
  | 2022 | 2015 | 24 |
  | 2023 | 3998 | 3 |
  | 2024 | 1548 | 2 |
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
| 2022 | 210 | 75 | 8 |
| 2023 | 351 | 58 | 3 |
| 2024 | 164 | 51 | 12 |
| 2025 | 19 | 6 | 1 |
| total | 1354 | 281 | 44 |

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
| 2022 | 210 | 109 | 53 | 32 | 13 | 13 |
| 2023 | 351 | 130 | 85 | 49 | 15 | 10 |
| 2024 | 164 | 88 | 46 | 23 | 8 | 4 |
| 2025 | 19 | 12 | 2 | 2 | 0 | 1 |
| total | 1354 | 502 | 260 | 120 | 38 | 40 |

Example: cloud-networking/20011 has begin 2020-12-15 10:01Z, while its text says "beginning at
Monday, 2020-12-14 12:00 US/Pacific" (20:00Z, 14 h earlier).

## Coverage (posts by start year; events: see "Events")
| year | rows | feed_field | text | none | scope global / multi / regional / unspecified |
|---|---|---|---|---|---|
| 2016 | 6 (Nov-Dec only) | 0 | 0 | 6 | 0 / 0 / 0 / 6 |
| 2017 | 70 | 0 | 15 | 55 | 1 / 7 / 7 / 55 |
| 2018 | 96 | 0 | 29 | 67 | 0 / 6 / 23 / 67 |
| 2019 | 144 | 0 | 43 | 101 | 3 / 13 / 27 / 101 |
| 2020 | 149 | 0 | 63 | 86 | 9 / 7 / 47 / 86 |
| 2021 | 145 | 0 | 97 | 48 | 19 / 34 / 44 / 48 |
| 2022 | 210 | 163 | 25 | 22 | 65 / 69 / 54 / 22 |
| 2023 | 351 | 326 | 8 | 17 | 79 / 179 / 76 / 17 |
| 2024 | 164 | 156 | 2 | 6 | 54 / 81 / 23 / 6 |
| 2025 | 19 (Jan-Mar) | 19 | 0 | 0 | 7 / 10 / 2 / 0 |

Total 1354 posts (incl. 20 merged posts) = 1139 events.

How to read the counts:
- **2025**: the archive runs to 2025-04-30, and snapshots continue at ~4/day to the end. The last
  snapshot holds 12 / 5 / 2 / 0 incidents for Jan / Feb / Mar / Apr 2025. The last new incident
  was created on 2025-03-30. GCP posted far fewer public incidents from 2025 on; the live feed in
  Dec 2026 holds 8 in 365 days. This is not missing data.
- **2023 peak (351 posts, 330 events)** comes from `severity=low` posts. GCP used `low` in 2016-2017 (15 rows), not
  at all in 2018-2021, and again from 2022-05-06 (2022 Q2).

  | | 2022 | 2023 | 2024 |
  |---|---|---|---|
  | medium+high (posts) | 90 | 72 | 73 |
  | low (posts) | 120 | 279 | 91 |

  For trends, filter `severity_raw in (medium, high)` or state that low posts start in 2022 Q2.
  Same-event re-posts explain only ~13 rows of 2023.
- **Months with no incident** (2020-05, 2021-04) are real gaps in posting, not pipeline losses.
  No raw version holds a record beginning in those months. 2021-04 is the month of the
  dashboard format switch (19/20 Apr).
- **Scope jumps in 2022** (unspecified 70% in 2019 -> 10% in 2022 -> 4% in 2023) because the
  feed location fields exist only from 2022-03-25. This is a change in the source, not in outages.
- **Posts are not outages**: old-format multi-product outages are several posts (one per
  product), new-format ones one post. Use `gcp_events` for event counts.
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
- In the posts table, removed, duplicate, merged and linked child posts are all kept. Use
  `gcp_events` for one row per event, or filter on `removed_from_feed`, `merged_into:`,
  `possible_duplicate_of:` and `linked_to:`. Title-only duplicates remain separate events.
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
