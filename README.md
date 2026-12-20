# Cloud Uptime Archive (CUA)

The cloud uptime archive is a collection of failure traces from different cloud services. The cleaned and extracted traces are located in the `traces` folder. For some services, the traces have been collected from both the service operator and user reports to failure reporting websites such as Outage Report.

The traces folder contains a different csv file for each service-source pair. Each trace is in the following format:

| Start time  | End time | Severity |
| ----------- | -------- | -------- |
| timestamp   | timestamp| value between 0-1      |
| ...         | ...      | ...      |

Start time corresponds to the start time of the failure, and end time corresponds to the end time. Severity is a synthetic metric we generate based on the number of services and users affected. It can be interpreted as the probability that a task or a user request will fail in the time period represented by the start time and end time.

### Public cloud incidents (AWS, Azure, GCP)

Incidents of the three public clouds are in two files with a different format:

| File | One row per |
| ---- | ----------- |
| `traces/cloud_incidents.parquet` | Incident (event) as the provider reported it on its public status page: UTC start and end, services, regions, the provider's severity label, and whether a post-incident review was published |
| `traces/cloud_impacts.parquet` | Incident x service x region, with each region's location (metro, state, country), linked to the incidents by `incident_id` |

They cover Nov 2016 - May 2025 and were rebuilt from hourly snapshots of the providers' status pages. They replace the earlier `{2018,2019,2020}_fixed_infra_cloud.parquet` files, which had AWS times 14-16 hours off and location labels such as "Multi-region" that only meant "no region found". `traces/cloud_README.md` describes every column, the precision of the times, the coverage per provider, and what can and cannot be compared across providers.

### Analysis scripts

The scripts to analyze the data to produce the figures in the paper are in the `analysis_scripts` folder.

### Simulation configuration

The CUA uses the [OpenDC](https://github.com/atlarge-research/opendc) simulator for experiments. The experiment configurations we use are in the `simulation_config` folder.

### Raw data processing

The code to clean and extract failure traces from the data is also included in the repository, in the `process_raw_data` folder. However, the raw data itself is not included as it is large. The raw dataset is available on Zenodo.

The public cloud incidents are built by `process_raw_data/cloud_rebuild` (see its README); the older extraction code for them is kept in `process_raw_data/infra_cloud_raw_failure_extraction` for reference.
