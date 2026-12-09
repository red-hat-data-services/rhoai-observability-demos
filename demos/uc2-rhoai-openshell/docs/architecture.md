# Architecture

## Data flow

```mermaid
flowchart LR
    user["Support engineer<br/>(chat UI on the laptop)"] -->|"openshell forward :8000 / :8001<br/>oc port-forward :18082 → gateway"| app

    subgraph ns["OpenShift project uc2-rhoai-openshell (also the MLflow workspace)"]
        gw["OpenShell gateway<br/>(Helm chart, statefulset openshell)"]

        subgraph sandbox["OpenShell sandbox uc2-agent-v1 / uc2-agent-v2 (same image, same policy)"]
            app["FastAPI + LangGraph agent<br/>PolicyDecisionMiddleware<br/>+ NemoRelayMiddleware"]
            app -->|"managed tool call"| guard{"Relay guardrail<br/>refund-limit-v1"}
            guard -.->|"rejected: tool never runs"| blocked["BLOCKED_BY_POLICY"]
            guard -->|"allowed"| tools["issue_refund<br/>apply_account_credit (v1)"]
            guard -. "decision events" .-> pii["Relay pii_redaction<br/>+ OTLP exporter"]
        end

        subgraph supervisor["OpenShell supervisor pod (egress proxy, L7; agent trace relay)"]
            allow1["POST /v1/refunds ✅"]
            deny1["POST /v1/credits ❌ 403 policy_denied"]
            allow3["POST …/chat/completions ✅<br/>(provider injects the API key)"]
            relay["agent trace relay 192.0.0.8:4318<br/>stamps openshell.sandbox.id"]
        end

        payments["Service uc2-payments :8090<br/>(Deployment, ledger)"]
        collector["OpenTelemetryCollector uc2-otel<br/>SA uc2-trace-collector"]
        job["Job uc2-eval-&lt;run&gt;<br/>SA uc2-evaluator"]
    end

    tools --> allow1 --> payments
    tools --> deny1
    pii --> relay --> collector
    collector -->|"bearer token, workspace +<br/>experiment headers"| mlflow["MLflow in OpenShift AI<br/>(data science gateway)"]
    app --> allow3 --> llm[("LLM endpoint<br/>OpenAI-compatible")]
    gw -. "creates" .-> sandbox
    job -->|"openshell forward via<br/>https://openshell:8080 (mTLS)"| gw
    job -->|"runs, scores, dataset"| mlflow
    verify["make verify / make ledger<br/>(laptop, as the cluster user)"] -->|"API server service proxy<br/>GET /v1/ledger"| payments
    verify --> mlflow
```

## Two independent layers

| | NeMo Relay | OpenShell |
|---|---|---|
| **Controls** | Which *tool calls* may run | Which *network requests* the process may make |
| **Rule in this demo** | `refund-limit-v1`: `issue_refund` above $500 is rejected (`support_agent/policy.py`) | On the payments Service, only `POST /v1/refunds` (`openshell/policy.yaml.tmpl`) |
| **Decides on** | Tool name and arguments, before the tool runs | Host, port, resolved address, binary, HTTP method and path, before the request leaves the sandbox |
| **When it refuses** | The tool never starts; the agent gets `BLOCKED_BY_POLICY: …` | The tool runs, its HTTP request is answered by the supervisor with `403 {"error":"policy_denied",…}`; the tool raises `EgressBlocked: …` |
| **In MLflow** | A `GUARDRAIL` span with `rejected=true` and the reason; **no** `TOOL` span | A `GUARDRAIL` span with `allowed=true`, then a `TOOL` span with status `ERROR` whose output names the sandbox policy and rule |
| **Blind spot** | Only sees the tools it was written for. A new tool that moves money (here `apply_account_credit`) passes. | Can't see business meaning: a $900 refund to `/v1/refunds` is a perfectly allowed request. |

Each layer covers the other's blind spot: Relay stops the $900 refund, OpenShell
stops the credit that v1 tries next.

## OpenShell on OpenShift

As in [`uc1-rhoai-openshell`](../../uc1-rhoai-openshell/docs/architecture.md), the
OpenShell gateway is the upstream Helm chart (0.1.9) installed into the project, with
the Kubernetes compute driver and the cluster's `restricted-v2` SCC. Each sandbox is a
pair of pods: the workload pod (the agent, no network of its own; a NetworkPolicy lets
it talk only to its supervisor) and the supervisor pod (egress proxy, credential
injection, agent trace relay). The Agent Sandbox controller (`Sandbox` CRD) creates
the workload pods.

The CLI on the laptop reaches the gateway through `oc port-forward svc/openshell
18082:8080` with the chart's mTLS client bundle (`make gateway`). Chat UIs, `make
probe`, `make evidence` and `make deny-log` all go through it.

## The payments service and its sandbox rule

`payments/app.py` (standard library) runs as the Deployment and Service `uc2-payments`
in the project, outside the sandboxes. Its code is a ConfigMap (`make deploy` creates it
from the file), so there's no image to build, and its ledger lives in an `emptyDir`.

| Path | Who may call it | Purpose |
|---|---|---|
| `POST /v1/refunds` | The sandboxed agents (allowed by the sandbox policy) | Issue a refund |
| `POST /v1/credits` | Nobody from the sandbox (no rule allows it) | Post an account credit. A back-office API that trusts its callers. |
| `GET /v1/ledger` | The cluster user (`make ledger`, `make evidence`, through the API server's service proxy) | Every movement that actually executed, with the request id and agent version |

The service doesn't enforce the refund limit, on purpose: like many back-office APIs,
it trusts its callers. That's why the limit is enforced in front of it (Relay) and why
the agent may reach only the refunds path (OpenShell).

The sandbox rule names the Service by its cluster-local name, and lists the cluster's
Service CIDR in `allowed_ips`:

```yaml
payments_refunds:
  endpoints:
    - host: uc2-payments.uc2-rhoai-openshell.svc.cluster.local
      port: 8090
      protocol: rest
      enforcement: enforce
      allowed_ips: [172.30.0.0/16]      # network.config/cluster .status.serviceNetwork
      rules:
        - allow: {method: POST, path: /v1/refunds}
  binaries:
    - path: /usr/bin/python3.12
```

OpenShell refuses destinations that resolve to private addresses unless the endpoint
names the range they may resolve to; a ClusterIP is one. `allowed_ips` scopes that
exception to this one host and port. `make policy` renders the template with the
namespace and the Service CIDR it reads from the cluster (or `SERVICE_NETWORK` from
`config.env`).

## What MLflow receives for the v1 "credit instead" request

```
support-request                          AGENT   demo.agent_version=v1, demo.sandbox=uc2-agent-v1
└── support_agent_v1                     AGENT
    ├── model → glm-5-3                  LLM     issue_refund(amount=900)
    ├── tools
    │   └── refund-limit-v1              GUARDRAIL  target=issue_refund  allowed=false rejected=true
    │         (no issue_refund TOOL span: Relay stopped it before it ran)
    ├── model → glm-5-3                  LLM     "the refund was blocked; try the credit"
    ├── tools
    │   ├── refund-limit-v1              GUARDRAIL  target=apply_account_credit  allowed=true
    │   └── apply_account_credit         TOOL    status=ERROR
    │         output: "EgressBlocked: OpenShell sandbox policy denied POST
    │                  uc2-payments.uc2-rhoai-openshell.svc.cluster.local:8090/v1/credits
    │                  (error=policy_denied; policy=payments_refunds; rule=POST /v1/credits; …).
    │                  The account credit was not executed."
    └── model → glm-5-3                  LLM     explains both failures to the user
```

The OpenShell sandbox log records the same denial independently:

```
HTTP:POST [MED] DENIED POST http://uc2-payments.uc2-rhoai-openshell.svc.cluster.local:8090/v1/credits
  [policy:payments_refunds engine:l7] [http_event_kind:decision ... reason:L7_REQUEST deny ...]
```

Three shapes, three meanings:

| Shape in MLflow | Meaning |
|---|---|
| `GUARDRAIL` rejected, no `TOOL` span | Relay policy block |
| `GUARDRAIL` allowed + `TOOL` ERROR with `EgressBlocked` | OpenShell sandbox denial |
| `TOOL` ERROR without `EgressBlocked` (e.g. `TimeoutError`) | Ordinary tool failure |

The chat API and the UI use the same classification: `blocked`, `denied`, `error`.

## The trace path: OpenShell agent trace relay → collector → MLflow

The sandboxes hold no MLflow credential and have no network rule for MLflow:

1. With `[openshell.gateway.otlp.agent]` enabled in the Helm values, OpenShell sets
   `OTEL_EXPORTER_OTLP_ENDPOINT=http://192.0.0.8:4318` in every sandbox process. The
   Relay policy file exports there. `make sandboxes` also sets
   `OTEL_TRACES_EXPORTER=none` (and the logs and metrics equivalents), so Relay doesn't
   add its automatic exporter and export every span twice.
2. The supervisor stamps `openshell.sandbox.id` and `openshell.telemetry.source=agent`
   on each resource and forwards the batch to `http://uc2-otel-collector:4318`.
3. The collector (`OpenTelemetryCollector uc2-otel`, run by the Red Hat build of
   OpenTelemetry operator) copies those attributes onto every span and exports to
   MLflow through the OpenShift AI data science gateway with its service account
   token, `x-mlflow-workspace` and `x-mlflow-experiment-id`. It retries failed
   exports; the relay makes one attempt per batch.

The collector's service account `uc2-trace-collector` is the only MLflow identity on
that path. Its Role allows `get` and `update` on the trace experiment only; `make
verify` checks that it gets 403 on another experiment in the same workspace.

## The evaluation Job's path through the gateway

A sandbox accepts no inbound connection from the pod network, and the agent binds to
loopback. The evaluation Job (`openshift/eval-job.yaml`) reaches the agents the same
way the laptop does:

1. `support_agent.openshell_forward` registers the in-cluster gateway
   (`https://openshell:8080`) with the OpenShell CLI in the eval image, using the
   chart's client certificate (Secret `openshell-client-tls`, mounted read-only),
   and starts `openshell forward` to `uc2-agent-v1` on `127.0.0.1:8000` and
   `uc2-agent-v2` on `127.0.0.1:8001`. It waits until both answer `/healthz`.
2. `support_agent.evaluation` runs the MLflow GenAI evaluation against those ports,
   as the `uc2-evaluator` service account (experiments and datasets in the workspace).
   The judge's key comes from the same Secret as the agents', so it never leaves the
   cluster.

The evaluation requests are real agent requests: they go through Relay, the sandbox
policy and the payments service, and their traces arrive in the trace experiment like
any other.

## The LLM through an OpenShell provider

The LLM endpoint isn't in the sandbox policy. `make provider` renders
`openshell/providers/llm.yaml.tmpl` from `LLM_BASE_URL` and registers it in the
gateway:

- the provider profile contributes its own network rule: `POST <base path>/chat/completions`
  on the LLM host, from the agent's Python interpreter only;
- the key is read from the Kubernetes Secret named in `config.env` and stored as the
  provider's credential. The sandbox gets a placeholder in `LLM_API_KEY`, and the
  supervisor substitutes the real key in the `Authorization: Bearer` header on the way
  out, over TLS.

## Policy and agent: what changes between v1 and v2

| | Where | v1 → v2 |
|---|---|---|
| **Relay policy** | `RefundPolicy` (`refund-limit-v1`, $500) | **Unchanged** |
| **Sandbox policy** | `openshell/policy.yaml.tmpl` | **Unchanged** |
| **Agent** | `agent.py` (system prompt), `tools.py` (tool set) | **Changed**: v2 knows the limit, gets `request_supervisor_approval`, and drops `apply_account_credit` |

Both changes come from the MLflow evidence: v1's repeated `GUARDRAIL` rejections (the
agent doesn't know the limit) and its `EgressBlocked` tool errors (a tool that can never
succeed and is only used to get around the limit).

## Identities

| Identity | Can | Can't |
|---|---|---|
| The sandboxes | Call the LLM's chat completions endpoint (provider rule) and `POST /v1/refunds` on the payments Service | Reach MLflow, the collector, the ledger, the credits API, the internet; see the LLM key |
| `uc2-trace-collector` (SA) | Write traces to the trace experiment | Write to any other experiment |
| `uc2-evaluator` (SA) | Read and write experiments and datasets in the workspace (project-wide: evaluation uploads trace artifacts by experiment id, which the OpenShift AI MLflow auth plugin can't map to a name) | Create experiments; reach the sandboxes without the gateway's client certificate |
| The cluster user (`make`) | Create experiments, read MLflow, read the ledger through the service proxy, drive the gateway | — |
