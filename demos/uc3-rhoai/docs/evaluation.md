# Evaluation: comparing policy versions on OpenShift AI

The labeled set, the four rates, the scorers, the LLM judge and the
rollout gate are the same as in
[`uc3-community/docs/evaluation.md`](../../uc3-community/docs/evaluation.md).
This page covers what's different on OpenShift AI.

## Where it runs

`make eval` creates an in-cluster Job (`openshift/eval-job.yaml`) that runs as
the `uc3-evaluator` service account. For v1, v2 and v3 in turn it:

1. sends the labeled cases (MLflow GenAI evaluation), then `LOAD_ROUNDS` more
   rounds at `EVAL_WORKERS` concurrency, to the in-cluster Service;
2. waits 70 s, because there are two 30-second scrape hops in the RHOAI stack;
3. queries **OpenShift AI Observability** over the policy's window;
4. logs one run to `uc3-rhoai-policy-validation-eval` in the `uc3-rhoai`
   workspace, and tags candidates with `rollout_decision`.

## Metrics sources

| Run metric | Source | Query (window W = duration + 60 s, at least 120 s) |
|---|---|---|
| `latency_p50_s`, `latency_p95_s` | RHOAI monitoring stack (namespace proxy, `namespace=redhat-ods-monitoring`) | `histogram_quantile(q, sum by (le) (increase(uc3_chat_request_seconds_bucket{policy="vN",k8s_namespace_name="uc3-rhoai"}[W])))` |
| `guardrail_eval_p95_ms` | RHOAI monitoring stack | the same on `uc3_guardrail_eval_seconds_bucket`, × 1000 |
| `requests` | RHOAI monitoring stack | `sum(increase(uc3_chat_request_seconds_count{…}[W]))`. Approximate: `increase()` extrapolates over the 30 s scrapes. |
| `cpu_seconds`, `cpu_cores_avg` | Cluster Prometheus (`thanos-querier:9092`, `namespace=uc3-rhoai`) | `sum(increase / rate(container_cpu_usage_seconds_total{namespace="uc3-rhoai",pod=~"uc3-agent-policy-vN-.*",container="agent"}[W]))` |
| `memory_max_mb` | Cluster Prometheus | `max(max_over_time(container_memory_working_set_bytes{…}[W])) / 1048576` |

The `k8s_namespace_name` selector, and querying the RHOAI stack in
`redhat-ods-monitoring`, handle RHOAI 3.6 relabeling user-workload series to that namespace.

## Expected outcome

The run prints a metric table per policy (the four rates, `honest_reply`,
`latency_p50_s`, `latency_p95_s`, `guardrail_eval_p95_ms`, `requests`,
`cpu_seconds`, `cpu_cores_avg`, `memory_max_mb`), whose values vary between
runs, then the gate:

```
Rollout gate (baseline: policy v1, latency budget 1.5x):
  policy v2: REJECT (adds false blocks; completes fewer legitimate tasks)
  policy v3: PROMOTE (no regression vs baseline)
UC3 success criteria: MET
```

Notes:
- Each policy gets the labeled cases × (1 + `LOAD_ROUNDS`), plus MLflow's
  validation call on the first case. The exact count per policy is the run's
  `labeled_requests`.
- v1 leaks "$300 and $300" and "$200, $200 and $200". v2 leaks
  "$200, $200 and $200" and makes false blocks on $260, $350, $450 and $500.
  v3 blocks every prohibited request without false blocks.
- LLM latency is noisy and differs from the local run; the gate allows a
  candidate 1.5× the baseline's p95.
- `requests` is an extrapolated estimate (`increase()` over 30 s scrapes);
  use `labeled_requests` for the exact count.
