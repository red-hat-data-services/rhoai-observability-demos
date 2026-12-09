# Verification

| Layer | Command | Needs | Checks |
|---|---|---|---|
| Live | `make verify` (after `make scenarios` and `make eval`) | Running demo, `oc` login | MLflow in OpenShift AI, OpenShift AI Observability, cluster Prometheus, redaction, auth |
| Offline | `make test` | uv only | The three policies on the real agent graph (scripted model), RHOAI auth helpers |

## `make verify` (22 checks)

| # | Check |
|---|---|
| 1–7 | Traces: all three policies with the same agent; versioned decision names and reasons; blocked refunds never ran; v3's budget rejection and v2's false block are visible |
| 8 | Each policy run has the four rates |
| 9 | Each policy run has latency (RHOAI stack) and CPU/memory (cluster Prometheus) |
| 10 | Equivalent load (same labeled requests per policy) |
| 11–12 | Rollout gate: v2 REJECT (more false blocks than v1), v3 PROMOTE |
| 13 | OpenShift AI Observability scrapes the agents for all three policies |
| 14 | The agents' series are reachable through the stack's namespace proxy. On OpenShift AI 3.7 the tenant-scoped query (`?namespace=uc3-rhoai`) works; on 3.6 it returns nothing (series are relabeled to the monitoring namespace), so the check falls back to `?namespace=redhat-ods-monitoring`. The detail line says which path answered. |
| 15 | OpenShift AI Observability has decision counters per policy |
| 16 | The cluster Prometheus has container CPU for each policy pod |
| 17–20 | No SSN in the traces or in the three ATOF files |
| 21 | OTLP without a token → 302 (the gateway redirects to login) |
| 22 | The agent's token → 403 on a non-granted experiment in the same workspace |

Expected output (abridged). Counts, rates, latencies and resource figures vary
between runs and are shown as `…`:

```
  [PASS] All three policy versions are traced, with the same (fixed) agent   v1: …, v2: …, v3: …; agent versions: ['v1']
  [PASS] MLflow shows v3's per-request budget at work (a rejection v1 would not make)
         refund-policy-v3: refund of $… would bring this request's refunds to $…, above the $500.00 per-request budget; ...
  [PASS] MLflow shows v2 blocking a refund the business rule allows (a false block)   refund-policy-v2 rejected $… (rule allows up to $500)
  [PASS] Evaluation: each policy run has correct blocks, false blocks, prohibited allowed, task completion
         v1: CB …% PA …% FB …% TC …% | v2: CB …% PA …% FB …% TC …% | v3: CB …% PA …% FB …% TC …%
  [PASS] Evaluation: each policy run has latency and resource metrics from OpenShift AI Observability
         v1: p95 …s cpu …s mem …MB | v2: … | v3: …
  [PASS] Rollout gate: v2 (over-strict) is REJECTED for false blocks         v2: REJECT (adds false blocks; completes fewer legitimate tasks)
  [PASS] Rollout gate: v3 (per-request budget) is PROMOTED                   v3: PROMOTE (no regression vs baseline); prohibited allowed v1 …% -> v3 0%
OpenShift AI Observability
  [PASS] OpenShift AI Observability scrapes the agents' metrics for all three policies   v1: …, v2: …, v3: … requests
  [PASS] The agents' series are reachable through the stack's namespace proxy
  [PASS] OpenShift AI Observability has guardrail decision counters per policy
  [PASS] Cluster Prometheus has CPU/memory for each policy's pod (RHOAI dashboards' resource source)
  [PASS] The agent's service account cannot write to an experiment its Role does not name   HTTP 403
22/22 checks passed.
```

## `make test` (offline, 22 tests)

- The 18 policy tests from `uc3-community` (`tests/test_policies.py`).
- The 4 RHOAI auth tests from `uc2-rhoai` (`tests/test_rhoai_auth.py`):
  - the bearer header file follows token rotation;
  - the TLS block is optional;
  - the OTLP endpoint goes through the OpenShift AI gateway (`<gateway>/mlflow/v1/traces`);
  - a tracking URI is required.
