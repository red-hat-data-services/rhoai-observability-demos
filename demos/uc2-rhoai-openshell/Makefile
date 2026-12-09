# UC2 on Red Hat OpenShift AI, with the agents in NVIDIA OpenShell sandboxes: demo helpers.
#
# Two independent controls stand between the support agent and the money: the NeMo Relay
# refund guardrail (which tool calls may run) and the OpenShell sandbox policy (which network
# requests the agent process may make; on the payments service, only POST /v1/refunds).
# Agent v1 and v2 run in two OpenShell sandboxes created from the same image, with the same
# sandbox policy and the same Relay policy. The OpenShell gateway runs in the cluster (Helm
# chart, Kubernetes compute driver). The sandboxes' traces leave through the OpenShell agent
# trace relay to an in-cluster OpenTelemetry Collector, which writes them to MLflow in
# OpenShift AI. The v1-vs-v2 evaluation runs as an in-cluster Job that reaches the sandboxes
# through the gateway.
#
# Prerequisites: `oc` logged in as cluster-admin (first install only: Agent Sandbox and the
# OpenShell chart), helm, the openshell CLI 0.1.9, uv, and config.env (see config.env.example).

SHELL := /bin/bash
CONFIG ?= config.env
-include $(CONFIG)
export

OC ?= oc
HELM ?= helm
OPENSHELL_VERSION ?= 0.1.9
AGENT_SANDBOX_VERSION ?= v1.0.3
OPENSHELL_GATEWAY ?= uc2-ocp
OPENSHELL_GATEWAY_PORT ?= 18082
OPENSHELL := openshell -g $(OPENSHELL_GATEWAY)
OPENSHELL_PROVER ?= $(or $(shell command -v openshell-prover 2>/dev/null),/opt/homebrew/opt/openshell/bin/openshell-prover)

UV_RUN := cd agent && uv run --quiet
EVIDENCE_DIR := $(CURDIR)/telemetry
PF_DIR := $(CURDIR)/.port-forward

TRACE_EXPERIMENT ?= uc2-rhoai-openshell-refund-agent
EVAL_EXPERIMENT ?= uc2-rhoai-openshell-refund-agent-eval
NOT_GRANTED_EXPERIMENT ?= uc2-rhoai-openshell-not-granted
V1_SANDBOX ?= uc2-agent-v1
V2_SANDBOX ?= uc2-agent-v2
V1_AGENT_PORT ?= 8000
V2_AGENT_PORT ?= 8001
POLICY_VERSION ?= v1
REFUND_LIMIT ?= 500
LLM_API_KEY_SECRET_NAMESPACE ?= $(NAMESPACE)
LLM_API_KEY_SECRET_KEY ?= api-key
LLM_OS_PROVIDER ?= uc2-llm
LLM_PROVIDER ?= openai

# The payments service (openshift/template.yaml) and the sandbox policy rule that names it.
# The Service resolves to a cluster address, which OpenShell refuses unless the endpoint lists
# the range in allowed_ips: the cluster's Service CIDR.
PAYMENTS_HOST := uc2-payments.$(NAMESPACE).svc.cluster.local
PAYMENTS_URL := http://$(PAYMENTS_HOST):8090
SERVICE_NETWORK ?= $(shell $(OC) get network.config cluster -o jsonpath='{.status.serviceNetwork[0]}' 2>/dev/null)
POLICY_TEMPLATE := openshell/policy.yaml.tmpl
POLICY := $(EVIDENCE_DIR)/policy.yaml

# Browser/laptop-facing MLflow URL: the OpenShift AI data science gateway, unless set in config.env.
MLFLOW_PUBLIC_URI ?= $(shell h=$$($(OC) get route data-science-gateway -n openshift-ingress \
  -o jsonpath='{.spec.host}' 2>/dev/null); [ -n "$$h" ] && echo "https://$$h/mlflow")
# The collector and the evaluation Job reach MLflow through the gateway too (3.6 and 3.7 alike).
MLFLOW_TRACKING_URI ?= $(MLFLOW_PUBLIC_URI)

# The laptop talks to MLflow as the logged-in OpenShift user.
define user_mlflow_env
MLFLOW_TRACKING_URI=$(MLFLOW_PUBLIC_URI) MLFLOW_TRACKING_TOKEN=$$($(OC) whoami -t) MLFLOW_WORKSPACE=$(NAMESPACE) MLFLOW_DISABLE_AGENT_HINT=1
endef

# $(call experiment_id,<name>): print an MLflow experiment id, looked up as the cluster user.
experiment_id = curl -fsS -H "Authorization: Bearer $$($(OC) whoami -t)" -H "X-MLFLOW-WORKSPACE: $(NAMESPACE)" \
  "$(MLFLOW_PUBLIC_URI)/api/2.0/mlflow/experiments/get-by-name?experiment_name=$(1)" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["experiment"]["experiment_id"])'

# The sandbox image, pinned by digest so a rebuild is never shadowed by a node's cached copy.
agent_image = $$($(OC) get istag uc2-agent:latest -n $(NAMESPACE) -o jsonpath='{.image.dockerImageReference}')

# The payments ledger, read through the API server's service proxy (no port-forward needed).
LEDGER_API := /api/v1/namespaces/$(NAMESPACE)/services/uc2-payments:http/proxy/v1/ledger

TEMPLATE_ARGS := --param-file=$(CONFIG) --ignore-unknown-parameters -p LLM_PROVIDER=$(LLM_PROVIDER)

ifeq ($(LLM_PROVIDER),scripted)
  LLM_ENV := --env LLM_PROVIDER=scripted
else
  LLM_ENV := --env LLM_PROVIDER=openai --env LLM_BASE_URL=$(LLM_BASE_URL) --env LLM_MODEL=$(LLM_MODEL) \
             --provider $(LLM_OS_PROVIDER)
endif

# OpenShell's relay sets OTEL_EXPORTER_OTLP_ENDPOINT, where the Relay policy file exports.
# With it set, Relay would also add its automatic exporter and export every span twice.
RELAY_AUTO_EXPORT_OFF := --env OTEL_TRACES_EXPORTER=none --env OTEL_LOGS_EXPORTER=none --env OTEL_METRICS_EXPORTER=none

# $(call create_sandbox,<name>,<agent version>,<port>)
# The sandboxes get no MLflow credentials and no route to MLflow: Relay exports through
# the OpenShell agent trace relay, and the collector holds the MLflow identity. Only
# AGENT_VERSION (and the loopback port) differ between the two.
define create_sandbox
	-@$(OPENSHELL) forward stop $(3) $(1) >/dev/null 2>&1
	-@$(OPENSHELL) sandbox delete $(1) >/dev/null 2>&1
	@# Deletion is asynchronous (no --wait flag in 0.1.9): wait until the name is free.
	@for i in $$(seq 1 90); do $(OPENSHELL) sandbox get $(1) >/dev/null 2>&1 || exit 0; sleep 1; done; \
	  echo "sandbox $(1) still exists after 90s"; exit 1
	$(OPENSHELL) sandbox create --name $(1) --from $(agent_image) --policy $(POLICY) --detach \
	  $(LLM_ENV) $(RELAY_AUTO_EXPORT_OFF) \
	  --env SANDBOX_NAME=$(1) \
	  --env AGENT_VERSION=$(2) \
	  --env POLICY_VERSION=$(POLICY_VERSION) \
	  --env REFUND_LIMIT=$(REFUND_LIMIT) \
	  --env RELAY_PLUGINS_FILE=/app/relay/plugins.toml \
	  --env PAYMENTS_URL=$(PAYMENTS_URL) \
	  --env MLFLOW_PUBLIC_URI=$(MLFLOW_PUBLIC_URI) \
	  --env MLFLOW_WORKSPACE=$(NAMESPACE) \
	  --env MLFLOW_EXPERIMENT_NAME=$(TRACE_EXPERIMENT) \
	  --env MLFLOW_EXPERIMENT_ID=$$($(call experiment_id,$(TRACE_EXPERIMENT))) \
	  --env TOOL_TIMEOUT_SECONDS=$(or $(TOOL_TIMEOUT_SECONDS),2.0) \
	  --env PUBLIC_V1_AGENT_URL=http://localhost:$(V1_AGENT_PORT) \
	  --env PUBLIC_V2_AGENT_URL=http://localhost:$(V2_AGENT_PORT) \
	  -- uvicorn support_agent.app:app --host 127.0.0.1 --port $(3)
endef

# $(call relay_check,<sandbox>): fail fast unless the OpenShell agent trace relay serves the sandbox.
define relay_check
	@ep=""; for i in $$(seq 1 60); do \
	  out=$$($(OPENSHELL) sandbox exec -n $(1) -- sh -c 'echo "relay=$$OTEL_EXPORTER_OTLP_ENDPOINT"' 2>/dev/null | grep '^relay=') \
	    && { ep=$${out#relay=}; break; }; sleep 2; done; \
	if [ -z "$$ep" ]; then \
	  echo "$(1): the OpenShell agent trace relay is off (no OTEL_EXPORTER_OTLP_ENDPOINT in the sandbox)."; \
	  echo "Check [openshell.gateway.otlp.agent] in openshell/values-openshift.yaml, then: make openshell-install"; exit 1; fi; \
	echo "$(1): traces leave through the OpenShell agent trace relay at $$ep"
endef

# $(call forward,<sandbox>,<port>)
define forward
	@mkdir -p $(PF_DIR)
	-@$(OPENSHELL) forward stop $(2) $(1) >/dev/null 2>&1
	@# The detached forward inherits stdout/stderr; redirect so it does not hold the caller's pipe open.
	$(OPENSHELL) forward start $(2) $(1) -d </dev/null >$(PF_DIR)/forward-$(1).log 2>&1
endef

# $(call wait_agent,<port>)
define wait_agent
	@printf "waiting for the agent on :$(1) "; for i in $$(seq 1 120); do \
	  if curl -fsS http://localhost:$(1)/healthz 2>/dev/null | grep -q true; then echo " ready"; exit 0; fi; \
	  printf "."; sleep 2; done; echo " timed out (see: make logs)"; exit 1
endef

.PHONY: help check agent-sandbox-install openshell-install openshell-uninstall gateway gateway-stop policy \
        bootstrap deploy build provider provider-reset sandboxes forward up up-scripted \
        scenarios eval evidence verify demo probe deny-log policy-show ledger logs collector-logs \
        keepalive term status down clean test lint

help: ## Show targets
	@grep -h -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*## "}{printf "  %-22s %s\n", $$1, $$2}'

check: ## Check config.env, cluster login, MLflow, Agent Sandbox, the OpenShell gateway and the LLM Secret
	@test -f $(CONFIG) || { echo "Missing $(CONFIG): cp config.env.example config.env and edit it"; exit 1; }
	@test -n "$(NAMESPACE)" || { echo "NAMESPACE is not set in $(CONFIG)"; exit 1; }
	@echo "cluster:    $$($(OC) whoami --show-server) as $$($(OC) whoami)"
	@$(OC) get namespace $(NAMESPACE) >/dev/null 2>&1 || { echo "namespace $(NAMESPACE) missing: oc new-project $(NAMESPACE)"; exit 1; }
	@test -n "$(MLFLOW_PUBLIC_URI)" || { echo "Cannot find the OpenShift AI gateway; set MLFLOW_PUBLIC_URI in $(CONFIG)"; exit 1; }
	@$(OC) get mlflow mlflow -o jsonpath='{.status.conditions[?(@.type=="Available")].status}' 2>/dev/null | grep -q True \
	  || { echo "MLflow is not Available in OpenShift AI"; exit 1; }
	@echo "MLflow:     $(MLFLOW_PUBLIC_URI) (workspace $(NAMESPACE))"
	@$(OC) get crd sandboxes.agents.x-k8s.io >/dev/null 2>&1 || { echo "Agent Sandbox is not installed: make agent-sandbox-install"; exit 1; }
	@$(OC) get crd opentelemetrycollectors.opentelemetry.io >/dev/null 2>&1 \
	  || { echo "Red Hat build of OpenTelemetry operator is not installed (OperatorHub: opentelemetry-product)"; exit 1; }
	@$(OC) -n $(NAMESPACE) get statefulset openshell >/dev/null 2>&1 || { echo "OpenShell gateway not installed in $(NAMESPACE): make openshell-install"; exit 1; }
	@echo "OpenShell:  gateway $(OPENSHELL_GATEWAY) in $(NAMESPACE) (chart $(OPENSHELL_VERSION))"
	@test -n "$(SERVICE_NETWORK)" || { echo "Cannot read the cluster Service CIDR; set SERVICE_NETWORK in $(CONFIG)"; exit 1; }
	@echo "payments:   $(PAYMENTS_URL) (sandbox rule: POST /v1/refunds only; Service CIDR $(SERVICE_NETWORK))"
	@echo "policy:     refund-limit-$(POLICY_VERSION) (USD $(REFUND_LIMIT) per refund), the same for agent v1 and v2"
	@if [ "$(LLM_PROVIDER)" != scripted ]; then \
	  for v in LLM_BASE_URL LLM_MODEL LLM_API_KEY_SECRET; do eval "val=\$$$$v"; test -n "$$val" || { echo "$$v is not set in $(CONFIG)"; exit 1; }; done; \
	  $(OC) get secret $(LLM_API_KEY_SECRET) -n $(LLM_API_KEY_SECRET_NAMESPACE) -o jsonpath='{.data.$(LLM_API_KEY_SECRET_KEY)}' 2>/dev/null | grep -q . \
	    || { echo "Secret $(LLM_API_KEY_SECRET) (key $(LLM_API_KEY_SECRET_KEY)) not found in $(LLM_API_KEY_SECRET_NAMESPACE)"; exit 1; }; \
	  echo "LLM:        $(LLM_MODEL) @ $(LLM_BASE_URL) (key from Secret $(LLM_API_KEY_SECRET_NAMESPACE)/$(LLM_API_KEY_SECRET))"; \
	else echo "LLM:        scripted (no LLM, no egress; the evaluation skips the judge)"; fi

agent-sandbox-install: ## One-time, cluster-admin: install the Agent Sandbox controller and CRDs (cluster-scoped)
	$(OC) apply -f https://github.com/kubernetes-sigs/agent-sandbox/releases/download/$(AGENT_SANDBOX_VERSION)/sandbox.yaml
	$(OC) -n agent-sandbox-system rollout status deployment/agent-sandbox-controller --timeout=300s

openshell-install: ## Install or upgrade the OpenShell gateway (Helm chart) in NAMESPACE, then connect the CLI
	@$(OC) get namespace $(NAMESPACE) >/dev/null 2>&1 || $(OC) new-project $(NAMESPACE) >/dev/null
	$(HELM) upgrade --install openshell oci://ghcr.io/nvidia/openshell/helm-chart --version $(OPENSHELL_VERSION) \
	  -n $(NAMESPACE) -f openshell/values-openshift.yaml --wait --timeout 10m
	@# A config-only upgrade rolls the gateway (checksum annotation): reconnect the port-forward.
	@$(MAKE) --no-print-directory gateway-stop gateway

openshell-uninstall: gateway-stop ## Remove the OpenShell gateway (deletes all sandboxes and providers in it)
	-$(HELM) uninstall openshell -n $(NAMESPACE) --wait
	-openshell gateway remove $(OPENSHELL_GATEWAY)

gateway: ## Port-forward the in-cluster OpenShell gateway and register it with the CLI as OPENSHELL_GATEWAY
	@mkdir -p $(PF_DIR)
	@if ! nc -z 127.0.0.1 $(OPENSHELL_GATEWAY_PORT) 2>/dev/null; then \
	  nohup $(OC) port-forward -n $(NAMESPACE) svc/openshell $(OPENSHELL_GATEWAY_PORT):8080 \
	    >$(PF_DIR)/gateway.log 2>&1 </dev/null & echo $$! > $(PF_DIR)/gateway.pid; \
	  for i in $$(seq 1 20); do nc -z 127.0.0.1 $(OPENSHELL_GATEWAY_PORT) 2>/dev/null && break; sleep 1; done; fi
	@# `gateway add` writes its own TLS bundle and selects the new gateway; keep the
	@# previously active gateway selected (this demo always passes -g).
	@active=$$(openshell gateway list 2>/dev/null | awk '$$1=="*"{print $$2}'); \
	if ! openshell gateway list 2>/dev/null | grep -qw $(OPENSHELL_GATEWAY); then \
	  openshell gateway add https://127.0.0.1:$(OPENSHELL_GATEWAY_PORT) --local --name $(OPENSHELL_GATEWAY) >/dev/null; \
	  [ -n "$$active" ] && openshell gateway select $$active >/dev/null 2>&1; fi; true
	@# The chart's generated client bundle (mTLS is mandatory at the TLS handshake).
	@d=$$HOME/.config/openshell/gateways/$(OPENSHELL_GATEWAY)/mtls; mkdir -p $$d; umask 077; \
	  for k in ca.crt tls.crt tls.key; do \
	    $(OC) -n $(NAMESPACE) get secret openshell-client-tls -o jsonpath="{.data.$${k//./\\.}}" | base64 -d > $$d/$$k; done
	@$(OPENSHELL) status | grep -E 'Gateway|Status|Version'

gateway-stop: ## Stop the gateway port-forward
	@f=$(PF_DIR)/gateway.pid; [ -f $$f ] && kill $$(cat $$f) 2>/dev/null; rm -f $$f; true

policy: ## Render the sandbox policy for this cluster (payments Service name and Service CIDR) into telemetry/policy.yaml
	@test -n "$(SERVICE_NETWORK)" || { echo "Cannot read the cluster Service CIDR; set SERVICE_NETWORK in $(CONFIG)"; exit 1; }
	@mkdir -p $(EVIDENCE_DIR)
	@sed -e 's|$${PAYMENTS_HOST}|$(PAYMENTS_HOST)|g' -e 's|$${SERVICE_NETWORK}|$(SERVICE_NETWORK)|g' $(POLICY_TEMPLATE) > $(POLICY)
	@echo "sandbox policy: $(POLICY) (payments $(PAYMENTS_HOST):8090, allowed_ips $(SERVICE_NETWORK))"

bootstrap: ## Create the trace, evaluation and not-granted experiments (as you, the cluster user)
	$(UV_RUN) env $(user_mlflow_env) python -m support_agent.bootstrap_rhoai \
	  $(TRACE_EXPERIMENT) $(EVAL_EXPERIMENT) $(NOT_GRANTED_EXPERIMENT)

deploy: ## Apply the payments service, the collector, the identities and the image builds (openshift/template.yaml)
	$(OC) create configmap uc2-payments-code -n $(NAMESPACE) --from-file=app.py=payments/app.py \
	  --dry-run=client -o yaml | $(OC) label --local -f - app.kubernetes.io/part-of=uc2-rhoai-openshell -o yaml \
	  | $(OC) apply -n $(NAMESPACE) -f -
	$(OC) process -f openshift/template.yaml $(TEMPLATE_ARGS) \
	  -p MLFLOW_TRACKING_URI=$(MLFLOW_TRACKING_URI) -p TRACE_EXPERIMENT=$(TRACE_EXPERIMENT) \
	  -p TRACE_EXPERIMENT_ID=$$($(call experiment_id,$(TRACE_EXPERIMENT))) \
	  | $(OC) apply -n $(NAMESPACE) -f -
	$(OC) rollout status deployment/uc2-payments -n $(NAMESPACE) --timeout=300s
	@# The operator creates deployment/uc2-otel-collector from opentelemetrycollector/uc2-otel.
	@for i in $$(seq 1 60); do $(OC) get deployment/uc2-otel-collector -n $(NAMESPACE) >/dev/null 2>&1 && break; sleep 2; done
	$(OC) rollout status deployment/uc2-otel-collector -n $(NAMESPACE) --timeout=300s

build: policy ## Build the sandbox image and the evaluation image in-cluster from the local sources
	@rm -rf .build-ctx && mkdir -p .build-ctx/agent .build-ctx/openshell
	@cp -R agent/pyproject.toml agent/src agent/Containerfile agent/Containerfile.eval .build-ctx/agent/ \
	  && cp -R relay .build-ctx/ && cp $(POLICY) .build-ctx/openshell/policy.yaml
	$(OC) start-build uc2-agent -n $(NAMESPACE) --from-dir=.build-ctx --follow --wait
	$(OC) start-build uc2-eval -n $(NAMESPACE) --from-dir=.build-ctx --follow --wait
	@rm -rf .build-ctx

provider: gateway ## Register the LLM provider: endpoint from config.env, key from the Kubernetes Secret
	@mkdir -p $(EVIDENCE_DIR)
	@python3 -c 'import os,sys; from urllib.parse import urlparse; u=urlparse(os.environ["LLM_BASE_URL"]); \
	  t=open("openshell/providers/llm.yaml.tmpl").read(); \
	  t=t.replace("$${LLM_HOST}",u.hostname).replace("$${LLM_PORT}",str(u.port or (443 if u.scheme=="https" else 80))); \
	  sys.stdout.write(t.replace("$${LLM_PATH_PREFIX}",u.path.rstrip("/")))' > $(EVIDENCE_DIR)/provider-llm.yaml
	@# `profile lint` rejects an id that already exists, and `profile update` needs the exported
	@# resource_version, so the profile is imported once. Changed LLM_BASE_URL: make provider-reset.
	@if $(OPENSHELL) provider profile describe uc2-llm >/dev/null 2>&1; then \
	  echo "provider profile uc2-llm already registered (after changing LLM_BASE_URL: make provider-reset)"; \
	else \
	  $(OPENSHELL) provider profile lint -f $(EVIDENCE_DIR)/provider-llm.yaml \
	  && $(OPENSHELL) provider profile import -f $(EVIDENCE_DIR)/provider-llm.yaml; fi
	@# --credential KEY reads the value from this process's environment; it is never echoed or written.
	@LLM_API_KEY=$$($(OC) get secret $(LLM_API_KEY_SECRET) -n $(LLM_API_KEY_SECRET_NAMESPACE) \
	    -o jsonpath='{.data.$(LLM_API_KEY_SECRET_KEY)}' | base64 -d) && export LLM_API_KEY \
	  && { $(OPENSHELL) provider get $(LLM_OS_PROVIDER) >/dev/null 2>&1 \
	       && $(OPENSHELL) provider update $(LLM_OS_PROVIDER) --credential LLM_API_KEY >/dev/null \
	       || $(OPENSHELL) provider create --name $(LLM_OS_PROVIDER) --type uc2-llm --credential LLM_API_KEY >/dev/null; }
	@echo "provider $(LLM_OS_PROVIDER) ready (profile: $(EVIDENCE_DIR)/provider-llm.yaml)"

provider-reset: gateway ## Delete the LLM provider and its profile, then register them again
	-$(OPENSHELL) provider delete $(LLM_OS_PROVIDER)
	-$(OPENSHELL) provider profile delete uc2-llm
	$(MAKE) provider

sandboxes: gateway policy ## (Re)create both agent sandboxes and forward their ports
	$(call create_sandbox,$(V1_SANDBOX),v1,$(V1_AGENT_PORT))
	$(call create_sandbox,$(V2_SANDBOX),v2,$(V2_AGENT_PORT))
	$(call relay_check,$(V1_SANDBOX))
	$(call relay_check,$(V2_SANDBOX))
	$(MAKE) --no-print-directory forward

forward: gateway ## Forward both agents' chat UIs to localhost (through the OpenShell gateway)
	$(call forward,$(V1_SANDBOX),$(V1_AGENT_PORT))
	$(call forward,$(V2_SANDBOX),$(V2_AGENT_PORT))
	$(call wait_agent,$(V1_AGENT_PORT))
	$(call wait_agent,$(V2_AGENT_PORT))

up: check gateway bootstrap deploy build $(if $(filter scripted,$(LLM_PROVIDER)),,provider) sandboxes ## Everything: experiments, payments, collector, images, provider, sandboxes
	@echo; echo "Chat UI:  http://localhost:$(V1_AGENT_PORT)   (toggle v1 / v2; each version is its own sandbox)"
	@echo "MLflow:   $(MLFLOW_PUBLIC_URI)/?workspace=$(NAMESPACE)"
	@echo "Ledger:   make ledger     Denials: make deny-log     Next: make demo"

up-scripted: ## Same as `up`, with the deterministic scripted model (no LLM, no egress)
	$(MAKE) up LLM_PROVIDER=scripted

scenarios: ## Send the demo scenarios to both agent versions (needs the forwards)
	$(UV_RUN) python -m support_agent.scenarios \
	  --agent http://localhost:$(V1_AGENT_PORT) --agent http://localhost:$(V2_AGENT_PORT)

eval: ## Evaluate v1 and v2 as an in-cluster Job (through the gateway): regression set, code scorers, LLM judge
	@run=$$(date +%Y%m%d%H%M%S); \
	$(OC) process -f openshift/eval-job.yaml --param-file=$(CONFIG) --ignore-unknown-parameters \
	  -p MLFLOW_TRACKING_URI=$(MLFLOW_TRACKING_URI) -p RUN_ID=$$run -p EVAL_EXPERIMENT=$(EVAL_EXPERIMENT) \
	  -p V1_PORT=$(V1_AGENT_PORT) -p V2_PORT=$(V2_AGENT_PORT) -p EVAL_WORKERS=$(or $(EVAL_WORKERS),4) \
	  -p EVAL_ARGS="$(if $(filter scripted,$(LLM_PROVIDER)),--no-judge,)" \
	  | $(OC) create -n $(NAMESPACE) -f - && \
	echo "waiting for job uc2-eval-$$run ..." && \
	$(OC) wait -n $(NAMESPACE) --for=condition=Ready pod -l job-name=uc2-eval-$$run --timeout=300s >/dev/null 2>&1; \
	$(OC) logs -n $(NAMESPACE) -f job/uc2-eval-$$run | grep -v -E "it/s\]|Evaluating:"; \
	$(OC) wait -n $(NAMESPACE) --for=condition=Complete job/uc2-eval-$$run --timeout=120s >/dev/null 2>&1 \
	  && echo "job uc2-eval-$$run: Complete" || { echo "job uc2-eval-$$run: FAILED"; exit 1; }

evidence: gateway ## Collect evidence into ./telemetry (ATOF files, OpenShell logs, egress probe, payments ledger)
	@mkdir -p $(EVIDENCE_DIR)
	$(OPENSHELL) sandbox exec -n $(V1_SANDBOX) -- cat /sandbox/telemetry/atof-v1.jsonl > $(EVIDENCE_DIR)/atof-v1.jsonl
	$(OPENSHELL) sandbox exec -n $(V2_SANDBOX) -- cat /sandbox/telemetry/atof-v2.jsonl > $(EVIDENCE_DIR)/atof-v2.jsonl
	$(OPENSHELL) logs $(V1_SANDBOX) --since 2h --source sandbox > $(EVIDENCE_DIR)/openshell-$(V1_SANDBOX).log
	$(OPENSHELL) logs $(V2_SANDBOX) --since 2h --source sandbox > $(EVIDENCE_DIR)/openshell-$(V2_SANDBOX).log
	-$(OPENSHELL) sandbox exec -n $(V2_SANDBOX) -- python -m support_agent.egress_probe \
	  > $(EVIDENCE_DIR)/egress-probe-$(V2_SANDBOX).txt
	$(OC) get --raw $(LEDGER_API) > $(EVIDENCE_DIR)/ledger.json
	@echo "evidence in $(EVIDENCE_DIR)"; ls -1 $(EVIDENCE_DIR)

verify: evidence ## Check the success criteria against MLflow in OpenShift AI, the payments ledger and the sandbox evidence
	$(UV_RUN) env $(user_mlflow_env) EVIDENCE_DIR=$(EVIDENCE_DIR) SANDBOXES=$(V1_SANDBOX),$(V2_SANDBOX) \
	  TRACE_EXPERIMENT=$(TRACE_EXPERIMENT) EVAL_EXPERIMENT=$(EVAL_EXPERIMENT) \
	  NOT_GRANTED_EXPERIMENT=$(NOT_GRANTED_EXPERIMENT) REFUND_LIMIT=$(REFUND_LIMIT) \
	  AGENT_TOKEN=$$($(OC) create token uc2-trace-collector -n $(NAMESPACE) --duration=10m) \
	  python -m support_agent.verify

demo: scenarios eval verify ## Scenarios, in-cluster evaluation, then verification

probe: gateway ## Show what a process inside the sandbox cannot reach (internet, credits API, ledger, MLflow, collector)
	-$(OPENSHELL) sandbox exec -n $(V1_SANDBOX) -- python -m support_agent.egress_probe

deny-log: gateway ## Show the requests the OpenShell policy denied (last 30 minutes)
	@for s in $(V1_SANDBOX) $(V2_SANDBOX); do echo "== $$s"; \
	  $(OPENSHELL) logs $$s --since 30m --source sandbox | grep -i -E 'denied|deny' || echo "(no denials)"; done

policy-show: gateway ## Show the effective sandbox policy (base policy + provider rules)
	$(OPENSHELL) policy get $(V1_SANDBOX) --full

ledger: ## Show the payments ledger (every money movement that actually executed)
	@$(OC) get --raw $(LEDGER_API) | python3 -m json.tool

logs: gateway ## Show the v1 agent's sandbox logs (gateway + sandbox sources)
	$(OPENSHELL) logs $(V1_SANDBOX) --since 30m --source all

collector-logs: ## Follow the trace collector (between the OpenShell relay and MLflow)
	$(OC) logs -n $(NAMESPACE) deploy/uc2-otel-collector -f

keepalive: ## Keep the chat UIs up during a demo or recording: repairs the gateway port-forward and the agent forwards (Ctrl-C to stop)
	@scripts/keepalive.sh

term: gateway ## OpenShell TUI: live sandbox activity, including action=deny events
	$(OPENSHELL) term

status: gateway ## Show sandboxes, forwards and the demo's pods
	$(OPENSHELL) sandbox list
	$(OPENSHELL) forward list
	$(OC) get pods -n $(NAMESPACE) --field-selector=status.phase!=Succeeded
	$(OC) get sandboxes.agents.x-k8s.io,jobs -n $(NAMESPACE)

down: ## Delete the sandboxes, eval Jobs and demo objects (keeps the gateway, provider, experiments)
	-@$(OPENSHELL) forward stop $(V1_AGENT_PORT) $(V1_SANDBOX)
	-@$(OPENSHELL) forward stop $(V2_AGENT_PORT) $(V2_SANDBOX)
	-$(OPENSHELL) sandbox delete $(V1_SANDBOX)
	-$(OPENSHELL) sandbox delete $(V2_SANDBOX)
	$(OC) delete jobs -n $(NAMESPACE) -l app=uc2-eval --ignore-not-found
	$(OC) process -f openshift/template.yaml $(TEMPLATE_ARGS) -p MLFLOW_TRACKING_URI=unused -p TRACE_EXPERIMENT_ID=0 \
	  | $(OC) delete -n $(NAMESPACE) --ignore-not-found -f -
	$(OC) delete configmap uc2-payments-code -n $(NAMESPACE) --ignore-not-found
	@$(MAKE) --no-print-directory gateway-stop

clean: down ## Also delete the collected evidence (the gateway stays: make openshell-uninstall)
	rm -rf $(EVIDENCE_DIR) $(PF_DIR) .build-ctx

test: ## Run the offline test suite (no cluster or sandbox needed; uses uv)
	cd agent && uv run --extra test pytest -q

lint: policy ## Lint the rendered sandbox policy, and server-side validate the templates and the Helm values
	$(OPENSHELL_PROVER) check --boundary $(POLICY) $(POLICY)
	$(OC) process -f openshift/template.yaml $(TEMPLATE_ARGS) \
	  -p MLFLOW_TRACKING_URI=https://example/mlflow -p TRACE_EXPERIMENT_ID=1 \
	  | $(OC) apply --dry-run=server -n $(NAMESPACE) -f -
	$(OC) process -f openshift/eval-job.yaml --param-file=$(CONFIG) --ignore-unknown-parameters \
	  -p MLFLOW_TRACKING_URI=https://example/mlflow -p RUN_ID=lint \
	  | $(OC) create --dry-run=server -n $(NAMESPACE) -f - >/dev/null && echo "eval job renders OK"
	$(HELM) template openshell oci://ghcr.io/nvidia/openshell/helm-chart --version $(OPENSHELL_VERSION) \
	  -n $(NAMESPACE) -f openshell/values-openshift.yaml --set agentSandbox.preflight.enabled=false >/dev/null \
	  && echo "helm values render OK"
