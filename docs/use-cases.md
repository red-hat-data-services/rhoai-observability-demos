# Joint use cases: NeMo Relay, MLflow, and OpenShift AI Observability

This describes the three joint use cases and maps each one to the demos in this repo.

**Product responsibilities**

| Product | Contribution |
|---|---|
| NVIDIA NeMo Relay | Sanitization before export, conditional execution controls, guardrail decision telemetry |
| MLflow (upstream and in OpenShift AI) | Trace inspection, evaluation datasets, comparisons across agent and policy versions |
| OpenShift AI Observability | Telemetry routing, serving metrics, latency and resource context |

---

## Use case 1: Observe tool calls without exposing sensitive inputs  *(preferred first demo)*

**Customer problem.** A customer lookup tool needs a Social Security number to
do its job. Developers need to inspect tool-call outcomes without putting
that identifier into stored traces.

**Demonstration**
1. **Run a customer lookup.** A LangGraph agent receives a chat message or API
   request and calls a lookup tool with a synthetic SSN. Show a successful
   lookup and a controlled failure, a tool timeout.
2. **Sanitize and export.** NeMo Relay redacts the SSN from tool-call spans
   before exporting them to MLflow. The tool still receives the original input.
3. **Inspect in MLflow.** Show both tool calls with their status, duration, and
   place in the agent run. Confirm the SSN is redacted and the failure is
   still understandable.

**Success criteria.** MLflow shows both lookup outcomes with useful timing and
error context. The synthetic SSN is absent from exported telemetry, and the
permitted lookup still works.

➡️ Implemented in [`demos/uc1-community`](../demos/uc1-community),
[`demos/uc1-openshell`](../demos/uc1-openshell), [`demos/uc1-rhoai`](../demos/uc1-rhoai)
and [`demos/uc1-rhoai-openshell`](../demos/uc1-rhoai-openshell).

---

## Use case 2: Use guardrail decisions to improve agent behavior

A guardrail stops an unauthorized action, but the agent keeps attempting it.
Relay blocks the restricted tool action before execution and exports the
decision. An engineer reviews the pattern in MLflow, updates the system prompt
or tool definitions, and evaluates both agent versions against the same
allowed and prohibited requests. The policy stays fixed, and the guardrails
stay on during evaluation.

**Success criteria.** Guardrail decisions reach MLflow with the attempted action,
decision, reason, and policy version. A policy rejection is distinguishable from
a tool failure. The revised agent attempts fewer prohibited actions while still
completing legitimate tasks.

➡️ Implemented in [`demos/uc2-community`](../demos/uc2-community),
[`demos/uc2-rhoai`](../demos/uc2-rhoai), [`demos/uc2-openshell`](../demos/uc2-openshell)
and [`demos/uc2-rhoai-openshell`](../demos/uc2-rhoai-openshell) (the two-layer version on
OpenShift AI, with both agent versions in OpenShell sandboxes on the cluster).

---

## Use case 3: Validate guardrail changes before rollout

Run the same agent and a labeled set of allowed and prohibited requests against
two policy versions. Compare correct blocks, false blocks, prohibited actions
allowed, and task completion in MLflow. OpenShift AI Observability adds latency
and resource context under equivalent load. The agent stays fixed while the
policy changes.

➡️ Implemented in [`demos/uc3-community`](../demos/uc3-community) (Prometheus for latency and resources), [`demos/uc3-rhoai`](../demos/uc3-rhoai) (OpenShift AI Observability) and [`demos/uc3-rhoai-openshell`](../demos/uc3-rhoai-openshell) (the same on OpenShift AI, with each policy in an OpenShell sandbox).
