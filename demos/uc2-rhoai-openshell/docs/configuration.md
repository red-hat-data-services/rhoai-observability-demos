# Configuration

## `config.env`

Everything cluster-specific lives in `config.env`, which is gitignored and created
from [`config.env.example`](../config.env.example). The Makefile reads it, passes it to
the OpenShift Templates with `oc process --param-file`, and turns it into
`openshell sandbox create --env` flags.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `NAMESPACE` | ✅ | — | Project for everything: OpenShell gateway and sandboxes, payments service, collector, Jobs; also the MLflow workspace |
| `LLM_BASE_URL` | ✅ | — | OpenAI-compatible base URL (`…/v1`). The sandboxes use it through the OpenShell provider; the judge directly |
| `LLM_MODEL` | ✅ | — | Model id from `GET $LLM_BASE_URL/models` |
| `LLM_API_KEY_SECRET` / `_KEY` | ✅ | — / `api-key` | Existing Secret. `make provider` copies the key into the OpenShell provider `uc2-llm`; the eval Job mounts it for the judge |
| `LLM_API_KEY_SECRET_NAMESPACE` | | `NAMESPACE` | Namespace of that Secret for `make provider` (the eval Job needs it in `NAMESPACE`) |
| `POLICY_VERSION` / `REFUND_LIMIT` | | `v1` / `500` | The Relay refund policy, the same for both agent versions |
| `LLM_PROVIDER` | | `openai` | `scripted`: no LLM and no LLM egress; the evaluation skips the judge |
| `SERVICE_NETWORK` | | from `network.config/cluster` | The cluster's Service CIDR, rendered into the sandbox policy's `allowed_ips` |
| `TRACE_EXPERIMENT` / `EVAL_EXPERIMENT` / `NOT_GRANTED_EXPERIMENT` | | `uc2-rhoai-openshell-refund-agent` / `…-eval` / `uc2-rhoai-openshell-not-granted` | The collector's Role is generated from `TRACE_EXPERIMENT` |
| `OPENSHELL_GATEWAY` / `OPENSHELL_GATEWAY_PORT` | | `uc2-ocp` / `18082` | CLI name and local port of the gateway port-forward (uc1-rhoai-openshell: `18080`, uc3-rhoai-openshell: `18081`) |
| `V1_AGENT_PORT` / `V2_AGENT_PORT` | | `8000` / `8001` | Each agent's loopback port in its sandbox, the laptop forward, and the eval Job's forward |
| `EVAL_WORKERS` | | `4` | Parallel evaluation requests per version |
| `MLFLOW_PUBLIC_URI` / `MLFLOW_TRACKING_URI` | | from the `data-science-gateway` route | MLflow for the laptop / for the collector and the Job |

## `openshell/`

| File | Purpose |
|---|---|
| `values-openshift.yaml` | Helm values: OpenShift-assigned UIDs (`restricted-v2`), mTLS, and the agent trace relay to `http://uc2-otel-collector:4318` |
| `policy.yaml.tmpl` | The sandbox policy, identical for v1 and v2: `POST /v1/refunds` on the payments Service only (`allowed_ips` = the Service CIDR), Landlock read-only system paths. `make policy` renders it into `telemetry/policy.yaml`; `make lint` checks the rendered file with `openshell-prover` |
| `providers/llm.yaml.tmpl` | Provider profile `uc2-llm`: `POST <prefix>/chat/completions` from `/usr/bin/python3.12` only; key injected as `Authorization: Bearer` |

The sandbox policy's network rules are live: after editing the template, `make policy`
then `openshell -g uc2-ocp policy set uc2-agent-v1 --policy telemetry/policy.yaml --wait`
(and the same for v2) applies them without recreating the sandboxes.

## `openshift/template.yaml` (applied into `NAMESPACE` by `make deploy`)

| Object | Purpose |
|---|---|
| `Deployment` + `Service uc2-payments` | The payments service on `:8090` (port name `http`), code from the ConfigMap `uc2-payments-code` (created by `make deploy` from `payments/app.py`), ledger in an `emptyDir` |
| `ServiceAccount uc2-trace-collector` + `Role/RoleBinding uc2-trace-writer` | The collector: `get`, `update` on `TRACE_EXPERIMENT` only |
| `ServiceAccount uc2-evaluator` + `Role/RoleBinding uc2-evaluator` | Evaluation Job: experiments and datasets in the workspace (project-wide: artifact uploads use paths the auth plugin resolves by id, not name) |
| `ConfigMap uc2-trusted-ca` | Injected cluster CA bundle: the OpenShift AI gateway (MLflow) |
| `ConfigMap uc2-llm` | `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `REFUND_LIMIT` for the judge |
| `OpenTelemetryCollector uc2-otel` | Relay → MLflow: bearer token, workspace and experiment headers, retries |
| `ImageStream` + `BuildConfig uc2-agent` | The sandbox image (`agent/Containerfile`) |
| `ImageStream` + `BuildConfig uc2-eval` | The evaluation image (`agent/Containerfile.eval`, `FROM uc2-agent:latest` + OpenShell CLI 0.1.9, sha256-checked) |

## `openshift/eval-job.yaml`

`make eval` creates one Job per run (`uc2-eval-<timestamp>`, kept for 24 h):

| Setting | Value |
|---|---|
| Image / service account | `uc2-eval:latest` / `uc2-evaluator` |
| Gateway | `OPENSHELL_GATEWAY_ENDPOINT=https://openshell:8080`; Secret `openshell-client-tls` mounted at `/etc/openshell/client-tls` |
| Agents | `openshell forward` to `uc2-agent-v1` / `uc2-agent-v2` on `127.0.0.1:8000` / `8001`, then `--agent vN=http://127.0.0.1:<port>` |
| Judge | `uc2-llm` ConfigMap plus the LLM Secret |
| MLflow | `MLFLOW_TRACKING_URI` (gateway), `MLFLOW_WORKSPACE=<ns>`, the pod's service account token, the injected CA bundle |

## Evidence (`telemetry/`, gitignored)

`make evidence` writes: Relay's ATOF files from both sandboxes, both sandboxes'
OpenShell logs, the egress probe's output from `uc2-agent-v2`, and the payments ledger
(`ledger.json`, read through `/api/v1/namespaces/<ns>/services/uc2-payments:http/proxy/v1/ledger`).
`make verify` reads them. The rendered sandbox policy and provider profile live there too.
