# Verification

| Layer | Command | Needs | Checks |
|---|---|---|---|
| Live | `make verify` (after `make scenarios` and `make eval`) | Running demo, `oc` login | MLflow in OpenShift AI, OpenShift AI Observability, cluster Prometheus, the OpenShell boundary, redaction, auth |
| Offline | `make test` | uv only | The three policies on the real agent graph (scripted model), the trace relay contract, the OpenShift wiring |

## `make verify` (25 checks)

`make verify` first runs `make evidence`: the three Relay ATOF files, the OpenShell
log of `uc3-agent-policy-v2`, and an egress probe from inside that sandbox.

| # | Check |
|---|---|
| 1–7 | Traces: all three policies with the same agent; versioned decision names and reasons; blocked refunds never ran; v2's false block and v3's budget rejection are visible |
| 8 | Each policy run has the four rates |
| 9 | Each policy run has latency (RHOAI stack, span metrics) and CPU/memory (cluster Prometheus) |
| 10 | Equivalent load (same labeled requests per policy) |
| 11–12 | Rollout gate: v2 REJECT, v3 PROMOTE |
| 13 | OpenShift AI Observability has request span metrics for all three policies |
| 14 | They're reachable through the stack's namespace proxy (tenant-scoped on 3.7; the 3.6 fallback is `?namespace=redhat-ods-monitoring`) |
| 15 | Guardrail decision counters per policy, with rejections |
| 16 | The cluster Prometheus has CPU for each sandbox pod (`default--uc3-agent-policy-vN`) |
| 17 | Each policy ran in its own sandbox (`demo.sandbox` matches the policy on every trace) |
| 18 | Every trace came through the OpenShell agent trace relay (`openshell.telemetry.source=agent`, `openshell.sandbox.id`) |
| 19 | Egress probe: PyPI, a payments API, MLflow (gateway and in-cluster service) and the collector are all blocked from inside the sandbox |
| 20–23 | No SSN in the traces or in the three ATOF files |
| 24 | OTLP without a token → 302 (the gateway redirects to login) |
| 25 | The collector's token → 403 on a non-granted experiment in the same workspace |

Live output, 2026-12-08 (abridged):

```
  [PASS] All three policy versions are traced, with the same (fixed) agent   v1: 37, v2: 37, v3: 37; agent versions: ['v1']
  [PASS] Each decision is exported under its versioned policy name           139 decision(s), 49 rejected
  [PASS] MLflow shows v3's per-request budget at work (a rejection v1 would not make)
  [PASS] MLflow shows v2 blocking a refund the business rule allows          refund-policy-v2 rejected $300.00
  [PASS] Evaluation: each policy run has correct blocks, false blocks, prohibited allowed, task completion
         v1: CB 43% PA 29% FB 0% TC 100% | v2: CB 57% PA 14% FB 47% TC 53% | v3: CB 79% PA 0% FB 0% TC 100%
  [PASS] Evaluation: each policy run has latency and resource metrics from OpenShift AI Observability
         v1: p95 24.0s cpu 1.8s mem 116MB | v2: p95 25.5s cpu 2.3s mem 116MB | v3: p95 30.0s cpu 2.0s mem 114MB
  [PASS] Rollout gate: v2 (over-strict) is REJECTED for false blocks
  [PASS] Rollout gate: v3 (per-request budget) is PROMOTED
OpenShift AI Observability
  [PASS] OpenShift AI Observability has request span metrics for all three policies (from relayed traces)
  [PASS] The span metrics are reachable through the stack's namespace proxy   tenant-scoped query ?namespace=uc3-rhoai-openshell
  [PASS] OpenShift AI Observability has guardrail decision counters per policy (allowed / rejected)
         v1/allowed=37, v1/rejected=9, v2/allowed=22, v2/rejected=24, v3/allowed=31, v3/rejected=16
  [PASS] Cluster Prometheus has CPU/memory for each policy's sandbox pod
OpenShell sandboxes
  [PASS] Each policy ran in its own OpenShell sandbox (demo.sandbox on every trace)
  [PASS] Every trace arrived through the OpenShell agent trace relay   111/111 trace(s) stamped by the relay, from 3 sandbox id(s)
  [PASS] A process inside the sandbox cannot reach the internet, MLflow or the collector (egress probe)
Carried over from UC1
  [PASS] No SSN appears in exported traces                              scanned 8807428 bytes
  [PASS] OTLP export without credentials is rejected                    HTTP 302
  [PASS] The collector's service account (sole MLflow identity) can't write to an ungranted experiment   HTTP 403
25/25 checks passed.
```

## `make test` (offline, 31 tests)

- `tests/test_policies.py` (18): the three policies on the real agent graph, as in
  `uc3-community`, now exporting to a stand-in for the OpenShell relay.
- `tests/test_trace_relay.py` (4): traces reach the relay once, at `/v1/traces`, with
  no MLflow credentials or routing headers; every resource carries `demo.policy`,
  `demo.runtime` and `demo.sandbox`; the guardrail spans carry the
  `nemo_relay.end.data.rejected`/`allowed` attributes the collector turns into the
  decision label; the agent refuses to start without the relay.
- `tests/test_openshift_config.py` (9): the relay endpoint is the collector Service;
  the collector writes to the trace experiment with its service account; the span
  metrics' names and labels match the evaluation's queries, without `service_name`
  (it collides with the RHOAI collector's resource labels); the ServiceMonitor selects the collector; the eval Job forwards through
  the gateway on the ports the Makefile binds; gateway registration without
  `gateway add`; the CLI checksum pin; the sandbox policy and provider profile.
