# Public cloud incidents (AWS, Azure, GCP), rebuilt

These files replace `traces/{2018,2019,2020}_fixed_infra_cloud.parquet`. They were rebuilt from
hourly snapshots of the providers' public status pages (Nov 2017 - Apr 2025) plus a few later pulls of
the providers' own incident history. The code is in `process_raw_data/cloud_rebuild/`; detailed notes
per source are in `process_raw_data/cloud_rebuild/output/*.notes.md`.

## Files

| File | What one row is | Years | Use it for |
|---|---|---|---|
| `aws_incidents.parquet` | One post on the AWS status page (old Service Health Dashboard to Apr 2023, then the AWS Health Dashboard) | Nov 2016 - May 2025 | AWS incidents with stated impact times and regions |
| `gcp_incidents.parquet` | One incident on the Google Cloud status page | Nov 2016 - Apr 2025 | GCP incidents |
| `azure_status_posts.parquet` | One post on Azure's public status history | Nov 2017 - Apr 2020 and Nov 2019 - Apr 2025 (see below) | Azure incidents with stated impact times |
| `azure_dashboard.parquet` | One outage reconstructed from the status icons of the Azure status dashboard | Nov 2017 - Apr 2025 | Which services and regions Azure marked as affected, at polling precision |
| `azure_dashboard_cells.parquet` | One service's part of a dashboard outage | Nov 2017 - Apr 2025 | Detail behind `azure_dashboard` |

Sources that measure different things are in separate files. Do not add the Azure posts and the
Azure dashboard together: they describe many of the same events.

## Columns (same in every file)

| Column | Meaning |
|---|---|
| `provider`, `source` | `aws` / `azure` / `gcp`, and which input the row came from |
| `incident_id` | Stable key within the source (AWS: `service|post time`, GCP: incident id, Azure posts: `azure:<tracking id>`) |
| `service_id`, `service_name`, `title`, `description` | As published by the provider (final version seen) |
| `severity_raw` | The provider's own level, verbatim. Not comparable across providers |
| `start_time`, `end_time` | Impact window in UTC (see "Times") |
| `time_source` | `text` (stated in the incident text), `feed` (provider's structured begin/end), `notification` (first/last update, used when the text states no time), `snapshot` (dashboard polling bounds) |
| `time_flags` | `;`-separated notes on the row, e.g. `end_not_stated`, `zone_corrected`, `text_onset_earlier`, `poll_3h`, `removed_from_feed`, `possible_duplicate_of:<id>`. Listed per source in the notes |
| `first_notification`, `last_notification` | First and last provider update (UTC). `last_notification` can be months later when a post-incident report was appended |
| `first_seen`, `last_seen` | First and last snapshot that showed the row (empty for rows that only come from later pulls) |
| `regions` | Provider region codes, `;`-separated (`us-east-1`, `eastus`, `us-central1`; GCP also `us`/`eu`/`asia` multi-regions). **Empty means the source does not say**, not "global" |
| `location_raw` | The location text as found |
| `location_source` | Where `regions` came from: `service_id`, `title`, `text`, `feed_field`, `dashboard_cell`, or `none` |
| `scope` | `regional`, `multi_region` or `global` only when the source says so (or lists several regions); otherwise `unspecified` |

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
- **Azure**:
  - Status posts were captured from the snapshots for Nov 2017 - 21 Apr 2020 and Jul 2024 - Apr 2025,
    and from Azure's own history (pulled Nov 2024 and May 2025) for Nov 2019 - Apr 2025. Where both
    exist they are the same posts. But Azure posted far fewer incidents publicly after 2019 (about 90
    a year in 2018, 13-37 a year in 2020-2024; the rest went only to customers' Service Health), and
    posts removed before the pulls are lost. **Counts per year reflect Azure's posting policy, not
    reliability**, and Azure counts are not comparable with AWS or GCP.
  - The dashboard adds outages Azure marked on its status grid, including some with no post. It does
    not capture incidents shown only in Service Health.
  - For May 2020 - Nov 2024 you can list broadly communicated Azure incidents with stated windows and
    (for about half) regions, and use them as lower bounds ("at least N public incidents touching
    region R"). You cannot derive incident rates, trends or per-region frequencies, and an empty month
    does not mean nothing happened.

## Differences from the old files (2018-2020)

- AWS times are corrected (time-zone and date errors); 6 incidents lost by the old dedup are back.
- Location labels `Multi-region`, `Global`, `global`, `Unknown` and empty values meant "no region
  parsed"; they are now `regions=""`, `scope=unspecified`.
- Old files held several partial copies of the same incident (e.g. GCP 442 rows = 370 incidents);
  each incident is now one row.
- Azure 2020 now has data after April (posts from Azure's history pulls, and the dashboard).
