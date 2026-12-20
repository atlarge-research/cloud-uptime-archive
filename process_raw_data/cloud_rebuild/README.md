# Cloud rebuild

Rebuilds the public-cloud (AWS, Azure, GCP) incident data of the Cloud Uptime Archive
from the raw status-page snapshots, replacing the `*_fixed_infra_cloud.parquet` files.

## Running

The raw archive lives on node4. `scripts/node4.sh` syncs this folder to node4 and runs a
command there in a uv environment (Python 3.12), then copies `output/` back:

```sh
scripts/node4.sh python -m cloud_rebuild inventory      # stage 1
scripts/node4.sh python -m cloud_rebuild <stage> ...
scripts/node4.sh pytest -q
scripts/publish.sh                                       # copy the release into ../../traces/
```

## Inputs

| Input | Where (node4) | Contents |
|---|---|---|
| Snapshot archive | `/mnt/sdc/stalluri/16may25_cfa_archive/<provider>/<year>/<year><month>.zip` | Hourly snapshots, Nov 2017 - Apr 2025. Month zip -> day zip -> `<YYYYMMDDTHHMMSS>/<file>` |
| One-off pulls | `/home/stalluri/CUA/new_cua_parsing_scripts/` | Azure status-history API (Nov 2024, May 2025), AWS Health Dashboard history (2023-2025), GCP incidents (2024) |

## Stages

1. **inventory** (`inventory.py`): reads every snapshot once, stores each distinct
   document under `$CUA_WORK/docs` and writes `$CUA_WORK/manifest.parquet`
   (provider, snapshot, file, sha1). `inventory.versions(provider, file)` gives each
   distinct version with its first/last snapshot time. Parse distinct versions only.
2. **sources**: one module per source turns documents into incidents in the common
   schema (`schema.py`).
3. **checks** (`checks.py`): schema validation, coverage and quality per year, known incidents
   with official times (`tests/known_incidents.csv`), comparison with the published files ->
   `output/checks_report.md`.
4. **outputs** (`outputs.py`): the release files in `output/release/` (not committed):
   `cloud_incidents.parquet` and `cloud_impacts.parquet` for all providers (see `RELEASE_README.md`), with locations from `cloud_rebuild/data/regions.csv`.

Full run (about 20 min on node4):

```sh
scripts/node4.sh python -m cloud_rebuild inventory aws_status_feed aws_health_dashboard aws_events \
  gcp_status_feed azure_status_history azure_pir_history azure_dashboard azure_incidents checks outputs
```

## Sources and output files

Each source writes `output/<source>.parquet` and `output/<source>.notes.md` (rules, coverage,
limitations). The release combines them per provider, one row per event: AWS feed + Health Dashboard ->
`aws_events` (stage `aws_events`) -> `aws_incidents`; GCP posts -> `gcp_events` (written by the
`gcp_status_feed` stage) -> `gcp_incidents`; Azure history snapshots + history pulls + dashboard ->
`azure_incidents` (stage `azure_incidents`). Impact rows keep the original post in `source_id`, which
is an `incident_id` in the per-source file (`aws_status_feed`, `aws_health_dashboard`,
`gcp_status_feed`, `azure_status_history`, `azure_pir_history`, `azure_dashboard`,
`azure_dashboard_cells`). All
incident files share one schema, all impacts files another (`schema.py`).

| `source` | Provider | Input | Notes |
|---|---|---|---|
| `aws_status_feed` | AWS | snapshot `json-feed.html` | Old Service Health Dashboard, 2017 - 2022 |
| `aws_health_dashboard` | AWS | AWS pulls | New dashboard, 2022 - 2025 |
| `azure_status_history` | Azure | snapshot `history.html` | All incidents posted on the public history page |
| `azure_pir_history` | Azure | Azure status-history API pulls (Nov 2024, May 2025) | Same posts as the history page, minus posts Azure removed before the pulls |
| `azure_dashboard` | Azure | snapshot `status-dashboard.html` | Outages reconstructed from status icons (1 h polling until Nov 2020, 3 h after); `azure_dashboard_cells` = per service |
| `gcp_status_feed` | GCP | snapshot `json-feed.html` (+ GCP pull for locations) | |

## Schema rules

- All times are UTC.
- `time_source` says how start/end were derived, e.g. `feed` (timestamps in the
  provider feed), `text` (parsed from the incident text), `notification` (first/last
  update time used because the text had none), `snapshot` (first/last snapshot that
  showed the incident). `time_flags` lists anything suspicious.
- `regions` holds canonical provider region codes (`us-east-1`, `eastus`, `us-central1`),
  `;`-separated. Empty means the region is not specified.
- `scope` is `regional`, `multi_region` or `global` only when the source says so
  explicitly (or lists several regions); otherwise `unspecified`.
- `location_source` says where the region came from.
