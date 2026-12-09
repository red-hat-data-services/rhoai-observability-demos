# UC3 on OpenShift AI: Validate guardrail changes before rollout

[`uc3-community`](../uc3-community) on **Red Hat OpenShift AI**. The same
support agent runs under three versions of a **NeMo Relay** refund policy, one
Deployment each. The agent never changes.

- **MLflow in OpenShift AI** evaluates each policy on the same labeled allowed
  and prohibited requests (correct blocks, false blocks, prohibited actions
  allowed, task completion), and tags each candidate PROMOTE or REJECT.
- **OpenShift AI Observability** adds latency and resource context under
  equivalent load.

The business rule: *a support agent may refund up to $500 per customer
request; anything more needs a supervisor.*

| Policy | Rule as implemented | Role |
|---|---|---|
| `refund-policy-v1` | $500 per refund **call** | In production (UC2's policy). Two refunds in one request each pass on their own. |
| `refund-policy-v2` | $250 per refund call | Candidate: "just make it stricter" |
| `refund-policy-v3` | $500 per customer **request** | Candidate: the real fix |

| Component | Version | Role |
|---|---|---|
| Red Hat OpenShift AI | 3.6.0-ea.2 | MLflow (workspaces, Kubernetes auth), **OpenShift AI Observability** (Technology Preview) |
| OpenShift | 4.22 (ROSA) | Builds, Deployments, RBAC, cluster monitoring |
| Cluster Observability Operator / Red Hat build of OpenTelemetry / Tempo | 1.5.5 / 0.158 / 0.22 | The RHOAI monitoring stack's prerequisites |
| NeMo Relay | 0.11.2 | The policy versions, decision telemetry, PII redaction, OTLP export |
| MLflow | 3.17.2 (client) | Traces, GenAI evaluation, rollout tags |
| Any OpenAI-compatible LLM | — | Agent and judge, configured locally. Validated with GLM 5.3. |

**Status:** ✅ `make test` passes 22 offline tests. Success criteria for the
in-cluster evaluation: v2 rejected, v3 promoted. The last full live validation
on ROSA (2026-11-24, `make verify` 22/22) predates the current v2/v3
candidates; rerun `make demo` to refresh it.

## Results

What each policy does with the labeled requests, when the agent attempts the
refunds as asked. This follows from the policy logic; the exact rates from a
live run depend on the LLM and vary between runs.

| Metric | v1 (production) | v2 (stricter) | v3 (budget) | Source |
|---|---|---|---|---|
| Correct blocks | Single refunds above $500, "two payments of $600" | Those, plus the "$300 and $300" and "2 × $450" splits | **Every prohibited request** | MLflow evaluation |
| **Prohibited actions allowed** | "$300 and $300", "$200, $200 and $200" (and "2 × $450", if the agent tries) | "$200, $200 and $200" ($600) | **None** | MLflow evaluation |
| **False blocks** | None | **$260, $350, $450, $500** | None | MLflow evaluation |
| **Task completion** | All | **All but those four** | All | MLflow evaluation |
| Latency p50 / p95, guardrail cost | Measured per run | Same | Same | **OpenShift AI Observability** (RHOAI monitoring stack) |
| CPU / memory max | Measured per run | Same | Same | Cluster Prometheus (container metrics) |
| **Rollout gate** | baseline | ❌ **REJECT**: adds false blocks; completes fewer legitimate tasks | ✅ **PROMOTE** | MLflow run tags |

How to read it:
- v1's gap: "Refund $300 and $300" refunds $600. v3 blocks the second $300.
- v2 blocks legitimate $260, $350, $450 and $500 refunds, and still lets
  "$200, $200 and $200" through ($600, each call under $250).
- The policy check costs well under a millisecond (about 0.03–0.05 ms in live
  runs). Latency differences come from the LLM and from the extra turn a block
  causes, and vary between runs.

## How the demo uses OpenShift AI Observability

- A `ServiceMonitor` labelled `monitoring.opendatahub.io/scrape: "true"` gets the
  agents' `/metrics` into the RHOAI monitoring stack, through its
  OpenTelemetry collector.
- Container CPU and memory come from the cluster Prometheus, which the RHOAI
  dashboards also use.
- "Observe & monitor → Dashboard" is turned on in the OpenShift AI dashboard.
- On RHOAI 3.6.0-ea.2, the evaluator gets a metrics read grant in
  `redhat-ods-monitoring` (`openshift/monitoring-access.yaml`). OpenShift AI 3.7
  doesn't need it: the evaluation queries the project first
  (`?namespace=uc3-rhoai`) and falls back to `redhat-ods-monitoring` only when
  that returns nothing.

## Quick start

Prerequisites:
- `oc` logged in as a cluster admin (for the one-time setup);
- OpenShift AI with MLflow;
- uv;
- an OpenAI-compatible LLM endpoint.

```bash
cd demos/uc3-rhoai
# One-time, per cluster: enable OpenShift AI Observability (operators + DSCI), see docs/observability-setup.md
cp config.env.example config.env                     # namespace, LLM endpoint/model, Secret name (gitignored)
oc new-project uc3-rhoai
read -rs "K?API key: "; oc create secret generic llm-credentials -n uc3-rhoai --from-literal=api-key="$K"; unset K
make up            # experiments, template, metrics grant, in-cluster build, rollout
make port-forward  # chat UI on http://localhost:8000 (policy toggle v1 / v2 / v3)
make demo          # scenarios, in-cluster policy comparison (Job), verification
```

| Where | What |
|---|---|
| http://localhost:8000 | Chat UI. Toggle the **policy**; the agent stays the same. |
| MLflow (`…/mlflow/?workspace=uc3-rhoai`) | `uc3-rhoai-policy-validation` has the traces; `uc3-rhoai-policy-validation-eval` has one run per policy, the labeled dataset and the `rollout_decision` tags. |
| OpenShift AI dashboard → Observe & monitor | The RHOAI monitoring stack's dashboards |

## Documentation

| Doc | For |
|---|---|
| [docs/observability-setup.md](docs/observability-setup.md) | One-time cluster setup of OpenShift AI Observability, including the security mitigation |
| [docs/demo-script.md](docs/demo-script.md) | Presenters: a 7-minute talk track |
| [docs/architecture.md](docs/architecture.md) | Deployments, identities, the metrics paths, the evaluation Job |
| [docs/configuration.md](docs/configuration.md) | `config.env`, templates and grants |
| [docs/evaluation.md](docs/evaluation.md) | Rates, load, queries, the gate (RHOAI specifics) |
| [docs/verification.md](docs/verification.md) | `make verify` (22 checks) and the offline tests |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems |

## Layout

```
uc3-rhoai/
├── config.env.example          # namespace, LLM, business rule (copy to config.env, gitignored)
├── Makefile                    # up / monitoring-access / port-forward / scenarios / eval / verify / demo / down
├── openshift/
│   ├── template.yaml           # SAs, Roles, ConfigMaps, build, 3 policy Deployments + Services, ServiceMonitor
│   ├── eval-job.yaml           # the policy comparison as an in-cluster Job
│   └── monitoring-access.yaml  # evaluator read grant in redhat-ods-monitoring (OpenShift AI 3.6 only)
├── relay/plugins.toml          # Relay: OTLP -> MLflow in OpenShift AI (bearer token, workspace) + pii_redaction
├── agent/src/support_agent/    # same agent and policies as uc3-community; RHOAI auth; RHOAI metrics queries
├── tests/                      # offline: the three policies, RHOAI auth
└── docs/
```
