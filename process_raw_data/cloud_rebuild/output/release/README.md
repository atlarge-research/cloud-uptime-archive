# Public cloud incidents (AWS, Azure, GCP), rebuilt

These files replace `traces/{2018,2019,2020}_fixed_infra_cloud.parquet`. They were rebuilt from
hourly snapshots of the providers' public status pages (Nov 2017 - Apr 2025) plus a few later pulls of
the providers' own incident history. The code is in `process_raw_data/cloud_rebuild/`; detailed notes
per source are in `process_raw_data/cloud_rebuild/output/*.notes.md`.

## Files

| File | One row per |
|---|---|
| `aws_incidents.parquet` | AWS event (old Service Health Dashboard to Apr 2023, then the AWS Health Dashboard). The old dashboard posted once per service; those posts are grouped into events |
| `gcp_incidents.parquet` | Google Cloud event. Posts that Google itself links to one parent incident are joined |
| `azure_incidents.parquet` | Azure event: a post on Azure's public status history, or an outage seen only on the Azure status dashboard (flag `dashboard_only`) |
| `<provider>_impacts.parquet` | Event x original post x service x region, keyed by `incident_id`; `source_id` is the original post. Every incident has at least one row |

One incident row is one event for every provider. Count events from the incidents files, never from
the impacts files.

### Comparing providers

Each provider decides what it posts publicly and how it labels severity, and both changed over time
(GCP added low-severity posts in 2022; Azure posted far fewer incidents publicly after 2019). So:

- `severity` is the provider's own label, mapped to a common scale. It is not an assessment of
  impact, and the labels are not equivalent across providers (AWS labels most incidents
  informational, including real outages).
- Raw counts per provider or per year mostly reflect posting policy, not reliability.
- Events with a published post-incident review (`has_review`) are the best documented ones and the
  closest to a comparable set of major incidents, but they are not an equal threshold: AWS
  published a post-event summary for 8 events in 2017-2025, Google writes incident reports (including
  short "mini" reports, `mini_review`) for many more, and Azure wrote RCAs for many smaller incidents
  until about 2020. Compare such events by what happened (duration, regions, services), not by how
  many there are.
- Grouping posts into events is rule-based: AWS posts are joined when they share a post-event
  summary link or a region with overlapping windows and starts within 30 minutes (`grouped_by:`
  flags say why); GCP posts when Google links them or they are identical duplicates; Azure posts and
  dashboard outages by tracking ID, or by time, region and wording when exactly one post fits.

## Incident columns

| Column | Meaning |
|---|---|
| `provider`, `source` | `aws` / `azure` / `gcp`, and which input the row came from |
| `incident_id` | Stable key (AWS: `aws-event:<first post>` for the old dashboard, the Health Dashboard key after; GCP: the parent incident id; Azure posts: `azure:<tracking id>`) |
| `service_id`, `service_name`, `title`, `description` | As published by the provider (final version seen) |
| `has_review` | A post-incident review of the event was published (AWS post-event summary, Google incident report, Azure RCA/PIR). For Google and Azure the review text is in `description` |
| `review_url` | Event-specific link to that review, empty if none is known. Azure's live history keeps about five years, so older Azure links may no longer resolve |
| `severity` | `informational`, `degraded` or `outage`, mapped from the provider's own status level (`severity_raw`). It is the provider's label, not an assessment of impact: providers sometimes label real outages as informational or degraded. Empty when the provider gives none (Azure posts without a matched dashboard outage) |
| `start_time`, `end_time` | Impact window in UTC (see "Times") |
| `start_precision_min`, `end_precision_min` | Resolution of the time as recorded, in minutes: 1 when stated to the minute; for Azure dashboard rows the spacing of the polls that saw the status marker change (usually 60 or about 180). This is resolution, not accuracy: a stated time can still differ from the real impact, and the dashboard marker can appear well after impact began. Empty when the time is a fallback (e.g. the last update, because no end was stated) |
| `time_source` | `text`, `feed`, `notification` (first/last update used because the text states no time) or `snapshot` (dashboard polling) |
| `time_flags` | `;`-separated notes, e.g. `end_not_stated`, `zone_corrected`, `text_onset_earlier`, `poll_3h`, `removed_from_feed`, `possible_duplicate_of:<id>`, `dashboard_only` |
| `first_notification`, `last_notification` | First and last provider update (UTC). `last_notification` can be months later when a post-incident report was appended |
| `first_seen`, `last_seen` | First and last snapshot that showed the incident (empty for rows that only come from later pulls) |
| `regions` | Provider region codes, `;`-separated. **Empty means the source does not say**, not "global" |
| `location_raw`, `location_source` | The location text as found, and where `regions` came from |
| `scope` | `regional`, `multi_region` or `global` only when the source says so (or lists several regions); otherwise `unspecified` |

## Impact columns

| Column | Meaning |
|---|---|
| `incident_id` | Key into the incidents file |
| `source_id` | The original post or record the row comes from (e.g. one AWS per-service post, or one Azure dashboard cell). The per-source files in `process_raw_data/cloud_rebuild/output/` have one row per such post |
| `service` | Service affected. For GCP this can list several products (`;`-joined), because Google does not say which product was affected in which location |
| `region`, `metro`, `subdivision`, `country` | Region code and its location from the provider's documentation. `metro` is as specific as the provider states (a city, or only a state); use `subdivision` (ISO 3166-2, e.g. `US-VA`) to match co-located regions across providers. Empty when not documented |
| `start_time`, `end_time`, precision, `severity` | The values of the original post (`source_id`): for AWS each per-service post's own window and level; for Azure dashboard rows each service's own polling interval and level. So an impact row can differ from its event |
| `evidence` | How the service-region pair is known: `service_id` (AWS service key), `text`, `feed_unpaired` (GCP products and locations listed separately), `dashboard_cell` (Azure status grid), `post` (Azure post without dashboard detail) |

Example (pandas): incidents touching Virginia in 2021:

```python
import pandas as pd

inc = pd.concat(pd.read_parquet(f"{p}_incidents.parquet") for p in ("aws", "gcp", "azure"))
imp = pd.concat(pd.read_parquet(f"{p}_impacts.parquet") for p in ("aws", "gcp", "azure"))
va = imp[(imp.subdivision == "US-VA") & (imp.start_time.dt.year == 2021)].incident_id.unique()
inc[inc.incident_id.isin(va)]
```

## Times

- All times are UTC. The time-zone error of the old files (AWS times 14-16 h early) is fixed.
- AWS: the impact window stated in the text. When the text gives no end (or only a partial recovery),
  the end is the last update, flagged `end_not_stated`.
- GCP: the feed's `begin`/`end`, as revised by Google. Google often sets `begin` to when it opened
  the incident; when the text states an earlier onset the row is flagged `text_onset_earlier`. So GCP
  starts are often later than AWS-style stated onsets.
- Azure posts: the window stated in the text (minute precision).
- Azure dashboard: polling bounds. The true start is between the previous snapshot and `first_seen`;
  polling was hourly until 2020-11-16 and every 3 h after (`poll_1h` / `poll_3h`). Dashboard starts
  lag the stated impact start by about 1-7 h.

## Coverage and what you can conclude

- **AWS** is complete for Nov 2016 - May 2025, except around 26 Mar - 4 Jun 2024 (no pull covers it).
- **GCP** is complete for Nov 2016 - Apr 2025. Two things change the counts: GCP started using
  `severity=low` in Q2 2022 (the 2023 peak is low-severity posts; medium and high are flat), and GCP
  posted far fewer public incidents from 2025 on. Region fields exist only from Mar 2022; before that,
  regions come from the text and are often empty.
- **Azure** (`azure_incidents`):
  - Status posts were captured from the snapshots for Nov 2017 - 21 Apr 2020 and Jul 2024 - Apr 2025,
    and from Azure's own history (pulled Nov 2024 and May 2025) for Nov 2019 - Apr 2025. Where both
    exist they are the same posts. But Azure posted far fewer incidents publicly after 2019 (about 90
    a year in 2018, 13-37 a year in 2020-2024; the rest went only to customers' Service Health), and
    posts removed before the pulls are lost. **Counts per year reflect Azure's posting policy, not
    reliability**, and Azure counts are not comparable with AWS or GCP.
  - Posts are matched to the outages Azure marked on its status dashboard: by tracking ID, or by time,
    region and shared wording when exactly one post fits. Time matches are a rule, not a certainty
    (flag `matched_by_time`); uncertain candidates are not merged and are flagged `possible_match`. Matched posts keep their stated times and get the
    dashboard's services and regions in the impacts file; outages with no post are added as
    `dashboard_only` rows with polling precision. Incidents shown only in customers' Service Health
    are not captured.
  - For May 2020 - Nov 2024 you can list broadly communicated Azure incidents with stated windows and
    (for about half) regions, and use them as lower bounds ("at least N public incidents touching
    region R"). You cannot derive incident rates, trends or per-region frequencies, and an empty month
    does not mean nothing happened.

## Differences from the old files (2018-2020)

- AWS times are corrected (time-zone and date errors); 6 posts lost by the old dedup are back, and
  the per-service posts of one event are now one event row (e.g. the 28 Feb 2017 S3 outage: 49 posts).
- Location labels `Multi-region`, `Global`, `global`, `Unknown` and empty values meant "no region
  parsed"; they are now `regions=""`, `scope=unspecified`.
- Old files held several partial copies of the same incident (e.g. GCP 442 rows = 370 incidents);
  each incident is now one row.
- Azure 2020 now has data after April (posts from Azure's history pulls, and the dashboard).
