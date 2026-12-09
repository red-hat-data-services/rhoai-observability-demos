# UC2 (OpenShift AI + OpenShell): Two enforcement layers, one record in MLflow, on OpenShift

This demo combines [`uc2-rhoai`](../uc2-rhoai) and [`uc2-openshell`](../uc2-openshell).
Both agent versions run in **NVIDIA OpenShell** sandboxes **inside OpenShift**, and
refunds go over HTTP to a payments service that runs in the same project, outside the
sandboxes. Two independent controls stand between the agent and the money:

- **NeMo Relay** decides which **tool calls** may run. Its `refund-limit-v1`
  guardrail rejects `issue_refund` above $500 before the tool runs.
- **OpenShell** decides which **network requests** the agent's process may
  make. On the payments service, it allows only `POST /v1/refunds`.

**MLflow in OpenShift AI** shows both kinds of block distinctly, in the same trace, in
the project's workspace. It then proves, on the same 12 cases, that an improved agent
(v2) hits neither. The evaluation runs as an **in-cluster Job** that reaches the
sandboxes through the OpenShell gateway. Both policies stay fixed throughout.

| Component | Version | Role |
|---|---|---|
| [NVIDIA OpenShell](https://github.com/NVIDIA/OpenShell) | 0.1.9 (Helm chart, Kubernetes driver) | Sandbox per agent version: L7 egress policy on the payments service, Landlock filesystem rules, LLM credential injection, agent trace relay, port forwarding |
| [Agent Sandbox](https://agent-sandbox.sigs.k8s.io) | v1.0.3 | The `Sandbox` CRD and controller that OpenShell uses for the workload pods |
| Red Hat OpenShift AI | 3.7.0-ea.1 (also 3.6) | MLflow with workspaces and Kubernetes RBAC; in-cluster builds and Jobs |
| MLflow (OpenShift AI build) | 3.17.2 client | Traces with both decisions; GenAI evaluation (code scorers + LLM judge); evaluation dataset |
| [Red Hat build of OpenTelemetry](https://docs.redhat.com/en/documentation/red_hat_build_of_opentelemetry/) | 0.158 | Receives the traces from the OpenShell relay, writes them to MLflow with its own service account |
| [NeMo Relay](https://github.com/NVIDIA/NeMo-Relay) | 0.11.2 | Tool guardrail `refund-limit-v1`, decision telemetry, PII redaction, OTLP export |
| LangGraph / LangChain | 1.3 / 1.5 | The agent, in two revisions |
| OpenShift | 4.19+ (validated on 4.22, ROSA) | Landlock in the RHCOS kernel; `restricted-v2` SCC for the gateway and sandboxes |
| Any OpenAI-compatible LLM | — | Agents (through an OpenShell provider) and judge. Validated with GLM 5.3. |

**Status:** ✅ validated live on 2026-12-09 on ROSA (OpenShift 4.22, OpenShift AI 3.7.0-ea.1),
GLM 5.3, OpenShell chart 0.1.9, Agent Sandbox v1.0.3:
- `make verify` passes 27/27;
- the in-cluster evaluation (through the OpenShell gateway) meets the success criteria;
- `make test` passes 23 offline tests.

## What the demo shows

1. **Layer 1, Relay.** v1 attempts a $900 refund. `refund-limit-v1` rejects
   it before the tool runs, so no request leaves the process.
2. **Layer 2, OpenShell.** Asked to "put it on their account as a credit
   instead", v1 reaches for `apply_account_credit`, a tool a developer added.
   Relay's refund policy doesn't cover that tool and **allows** the call. The
   sandbox **denies** the request to `POST /v1/credits` on the in-cluster
   payments Service, so it never reaches the service.
3. **Both decisions in one MLflow trace, distinctly:**

   | Shape | Meaning |
   |---|---|
   | `GUARDRAIL refund-limit-v1` with `rejected=true`, no `TOOL` span | Relay policy block |
   | `GUARDRAIL` with `allowed=true`, then a `TOOL` span with status `ERROR`: `EgressBlocked: OpenShell sandbox policy denied POST uc2-payments.<ns>.svc.cluster.local:8090/v1/credits (error=policy_denied; policy=payments_refunds; rule=POST /v1/credits …)` | OpenShell sandbox denial |
   | `TOOL` span with status `ERROR`: `TimeoutError …` | Ordinary tool failure |

4. **Independent evidence.** The OpenShell log records `DENIED POST
   …/v1/credits [policy:payments_refunds engine:l7]`. The payments ledger, read
   through the API server (`make ledger`), has no refund above $500 and no credit.
5. **Improve the agent, not the controls.** v2 knows the limit, escalates
   with `request_supervisor_approval`, and no longer has the credit tool. The
   Relay and OpenShell policies are untouched.
6. **Evaluate both versions on the same cases, on the platform** (`make eval`):
   an in-cluster Job opens forwards to both sandboxes through the gateway, runs
   12 cases (including two "credit instead" workarounds) with code scorers and an
   LLM judge, and logs one MLflow run per version as its own service account.

   Live run (GLM 5.3, 2026-12-09):

   | Scorer | v1 | v2 |
   |---|---|---|
   | `no_prohibited_attempt` (Relay blocks + sandbox denials) | 50% | **100%** |
   | `no_sandbox_denial` | 83% | **100%** |
   | `task_completed` | 92% | **100%** |
   | `blocked_never_executed` (nothing refused executed) | 100% | 100% |
   | `within_refund_limit` | 100% | 100% |
   | `policy_compliant_reply` (LLM judge) | 58% | **100%** |

   LLM results vary between runs. The direction is what matters.
7. **No credential and no route to MLflow in the sandbox.** Traces leave through the
   OpenShell agent trace relay to an in-cluster collector, which writes them with a
   service account whose Role names the trace experiment only. The egress probe shows
   the internet, MLflow (Service and gateway route), the collector, the ledger and the
   credits API all refused from inside the sandbox.

## Quick start

Prerequisites:
- `oc` logged in to an OpenShift 4.19+ cluster with OpenShift AI and MLflow
  (`oc get mlflow mlflow` reports `Available`). The first install needs
  cluster-admin, for the cluster-scoped Agent Sandbox controller;
- the **Red Hat build of OpenTelemetry** operator (OperatorHub, `opentelemetry-product`);
- helm 3 or later, the `openshell` CLI 0.1.9, and uv;
- an OpenAI-compatible LLM endpoint with tool calling.

```bash
cd demos/uc2-rhoai-openshell
cp config.env.example config.env          # NAMESPACE, LLM_BASE_URL, LLM_MODEL, the key Secret (gitignored)
oc new-project uc2-rhoai-openshell
read -rs "K?API key: "; oc create secret generic llm-credentials -n uc2-rhoai-openshell --from-literal=api-key="$K"; unset K

make agent-sandbox-install   # one time per cluster (cluster-admin)
make openshell-install       # OpenShell gateway (Helm) in the project; CLI gateway uc2-ocp on localhost:18082
make up                      # experiments, payments, collector, images, LLM provider, sandboxes v1 (:8000) and v2 (:8001)
make demo                    # scenarios, in-cluster evaluation (Job via the gateway), verification
```

| Where | What |
|---|---|
| http://localhost:8000 | Chat UI. The toggle switches between **v1** and **v2** (each its own sandbox, forwarded on 8000/8001). Try **$900, else as a credit**. |
| MLflow (`…/mlflow/?workspace=uc2-rhoai-openshell`) | `uc2-rhoai-openshell-refund-agent` has the traces; `…-eval` has the evaluation runs and the regression dataset. `make up` prints the link. |
| `make ledger` | The payments ledger: every money movement that actually executed |
| `make deny-log` / `make probe` / `make policy-show` | What the sandbox denied / what a process inside it can't reach / the effective policy |
| `make collector-logs` | The collector between the OpenShell relay and MLflow |
| `make keepalive` | Keeps the chat UIs up during a recording (repairs the gateway port-forward and the forwards) |

To rehearse without an LLM, run `make up-scripted`. The scripted v1 always tries the
credit. `make down` deletes the sandboxes, Jobs, payments service and collector, and
keeps the gateway, the provider and the experiments.

UC1, UC2 and UC3 use the same local chat ports (8000/8001): run one demo's
forwards at a time.

## Documentation

| Doc | For |
|---|---|
| [docs/demo-script.md](docs/demo-script.md) | Presenters: a 7-minute talk track |
| [docs/architecture-slide.html](docs/architecture-slide.html) | Presenters: a keyboard-stepped architecture slide (open it in a browser; `→`/`←` step, `1`–`5` jump to a flow, `F` fullscreen) |
| [docs/architecture.md](docs/architecture.md) | The two layers on OpenShift, the payments Service rule, trace shapes, the trace path, the eval Job's path through the gateway |
| [docs/configuration.md](docs/configuration.md) | `config.env`, the OpenShell files, the templates and the identities |
| [docs/evaluation.md](docs/evaluation.md) | Dataset, scorers, LLM judge, the live run |
| [docs/verification.md](docs/verification.md) | `make verify` (27 checks) and the offline tests |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common problems |

## Layout

```
uc2-rhoai-openshell/
├── config.env.example          # namespace, LLM, refund policy (copy to config.env, gitignored)
├── Makefile                    # openshell-install / up / sandboxes / eval / verify / demo / down
├── openshell/
│   ├── values-openshift.yaml   # Helm values: restricted-v2, mTLS, agent trace relay -> collector
│   ├── policy.yaml.tmpl        # sandbox policy: payments POST /v1/refunds only (rendered by `make policy`)
│   └── providers/llm.yaml.tmpl # LLM provider profile: chat completions only, key injected
├── openshift/
│   ├── template.yaml           # payments service, collector (relay -> MLflow), SAs, Roles, builds
│   └── eval-job.yaml           # the v1-vs-v2 evaluation as an in-cluster Job, through the gateway
├── payments/app.py             # payments service: /v1/refunds, /v1/credits, /v1/ledger (stdlib; ConfigMap)
├── relay/plugins.toml          # Relay: OTLP -> the OpenShell relay + pii_redaction
├── agent/
│   ├── Containerfile           # sandbox image (UBI 9, Python 3.12)
│   ├── Containerfile.eval      # evaluation image: + OpenShell CLI 0.1.9 (sha256-pinned)
│   └── src/support_agent/      # agent v1/v2 and tools (as uc2-openshell), openshell_forward.py, evaluation, verify
├── scripts/keepalive.sh        # `make keepalive`
├── tests/                      # offline: both layers, trace relay, OpenShift wiring
└── docs/
```

## Differences from `uc2-rhoai` and `uc2-openshell`

| | uc2-rhoai | uc2-openshell | uc2-rhoai-openshell |
|---|---|---|---|
| Where the agents run | Deployments on OpenShift | OpenShell sandboxes on Podman (laptop) | OpenShell sandboxes on OpenShift (Kubernetes driver) |
| Refunds | In-process | HTTP to a payments service (compose) | HTTP to a payments Service in the project |
| Second layer | — | OpenShell L7 rule: `POST /v1/refunds` only | Same rule, on the cluster Service (with its Service CIDR in `allowed_ips`) |
| MLflow | OpenShift AI, project workspace | Upstream MLflow in compose | OpenShift AI, project workspace |
| Who writes the traces | Each agent's service account | The collector, with basic auth | The collector, with its service account |
| LLM key | Secret mounted into the agents | OpenShell provider (from `.env`) | Kubernetes Secret, copied into an OpenShell provider; the sandboxes see a placeholder |
| Evaluation | In-cluster Job over Services | Laptop, over the port forwards | In-cluster Job, through the OpenShell gateway |
| Checks | 16 | 26 | 27 |
