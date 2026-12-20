"""Run a pipeline stage: python -m cloud_rebuild <stage> [stage ...]"""

import importlib
import sys

STAGES = {
    "inventory": "cloud_rebuild.inventory",
    "aws_status_feed": "cloud_rebuild.sources.aws_status_feed",
    "aws_health_dashboard": "cloud_rebuild.sources.aws_health_dashboard",
    "azure_status_history": "cloud_rebuild.sources.azure_status_history",
    "azure_pir_history": "cloud_rebuild.sources.azure_pir_history",
    "azure_dashboard": "cloud_rebuild.sources.azure_dashboard",
    "gcp_status_feed": "cloud_rebuild.sources.gcp_status_feed",
    "azure_incidents": "cloud_rebuild.sources.azure_incidents",
    "aws_events": "cloud_rebuild.sources.aws_events",
    "checks": "cloud_rebuild.checks",
    "outputs": "cloud_rebuild.outputs",
}


def main(argv: list[str]) -> None:
    if not argv or any(a not in STAGES for a in argv):
        sys.exit(f"usage: python -m cloud_rebuild {{{'|'.join(STAGES)}}} ...")
    for stage in argv:
        print(f"== {stage}", flush=True)
        importlib.import_module(STAGES[stage]).run()


if __name__ == "__main__":
    main(sys.argv[1:])
