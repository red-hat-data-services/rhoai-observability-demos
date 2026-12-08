"""Clear the demo's MLflow data before a fresh run, keeping the experiments.

Run from the laptop by `make reset-data`, as the cluster user. It deletes every
trace, every run and the labeled evaluation dataset in the given experiments.
The experiments themselves stay, so their ids (which the trace collector and the
sandboxes were configured with) remain valid.

    MLFLOW_TRACKING_URI=... MLFLOW_TRACKING_TOKEN=... MLFLOW_WORKSPACE=<ns> \\
      python -m support_agent.reset_data uc3-rhoai-openshell-policy-validation \\
          uc3-rhoai-openshell-policy-validation-eval

Runs are deleted the way the MLflow UI deletes them (lifecycle stage
``deleted``): they no longer show up in the UI, in searches or in `make verify`.
"""

from __future__ import annotations

import sys
import time

from mlflow import MlflowClient


def clear(client: MlflowClient, name: str) -> None:
    experiment = client.get_experiment_by_name(name)
    if experiment is None or experiment.lifecycle_stage == "deleted":
        print(f"experiment {name!r}: not found, nothing to clear")
        return
    eid = experiment.experiment_id

    traces = 0
    cutoff = int(time.time() * 1000) + 60_000
    while n := client.delete_traces(eid, max_timestamp_millis=cutoff, max_traces=1000):
        traces += n

    runs = 0
    while page := client.search_runs([eid], max_results=500):
        for run in page:
            client.delete_run(run.info.run_id)
            runs += 1

    datasets = 0
    try:
        from mlflow.genai.datasets import delete_dataset, search_datasets

        for dataset in search_datasets(experiment_ids=[eid]):
            delete_dataset(dataset_id=dataset.dataset_id)
            datasets += 1
    except Exception as exc:  # servers without evaluation dataset support
        print(f"  (evaluation datasets not cleared: {exc})")

    print(f"experiment {name!r} (id={eid}): deleted {traces} traces, {runs} runs, {datasets} datasets")


def main(names: list[str]) -> None:
    client = MlflowClient()
    for name in names:
        clear(client, name)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
