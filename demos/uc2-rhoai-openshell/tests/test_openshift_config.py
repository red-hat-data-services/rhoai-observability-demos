"""Offline checks of the OpenShift wiring: gateway values, collector, payments, sandbox policy, eval Job.

The live demo depends on these files agreeing with each other: the relay endpoint must be
the collector Service, the sandbox policy must name the payments Service the template
creates (and allow only its refunds path), and the eval Job must reach the sandboxes through
the gateway on the ports `make sandboxes` binds. These tests catch drift without a cluster.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse

import yaml

from conftest import DEMO_DIR
from support_agent import openshell_forward


def _load(path: str) -> dict:
    return yaml.safe_load((DEMO_DIR / path).read_text())


def _template() -> dict:
    return _load("openshift/template.yaml")


def _object(template: dict, kind: str, name: str | None = None) -> dict:
    return next(
        o
        for o in template["objects"]
        if o["kind"] == kind and (name is None or o["metadata"]["name"] == name)
    )


def _collector() -> dict:
    return _object(_template(), "OpenTelemetryCollector", "uc2-otel")


def _config() -> dict:
    return _collector()["spec"]["config"]


def _makefile() -> str:
    return (DEMO_DIR / "Makefile").read_text()


def _rendered_policy(service_network: str = "172.30.0.0/16") -> dict:
    """What `make policy` writes, for namespace uc2-rhoai-openshell."""
    text = (DEMO_DIR / "openshell/policy.yaml.tmpl").read_text()
    text = text.replace("${PAYMENTS_HOST}", "uc2-payments.uc2-rhoai-openshell.svc.cluster.local")
    return yaml.safe_load(text.replace("${SERVICE_NETWORK}", service_network))


def test_collector_is_run_by_the_red_hat_build_of_opentelemetry_operator():
    collector = _collector()
    assert collector["apiVersion"] == "opentelemetry.io/v1beta1"
    assert "image" not in collector["spec"]
    # The only workload pods the template creates are the payments service's; the agents are sandboxes.
    deployments = [o["metadata"]["name"] for o in _template()["objects"] if o["kind"] == "Deployment"]
    assert deployments == ["uc2-payments"]


def test_agent_trace_relay_points_at_the_collector_service():
    relay = _load("openshell/values-openshift.yaml")["gatewayConfig"]["openshell.gateway.otlp.agent"]
    assert relay["enabled"] is True
    endpoint = urlparse(relay["endpoint"])
    assert endpoint.hostname == f"{_collector()['metadata']['name']}-collector"
    assert _config()["receivers"]["otlp"]["protocols"]["http"]["endpoint"].endswith(f":{endpoint.port}")


def test_collector_writes_to_the_trace_experiment_with_its_service_account():
    config = _config()
    exporter = config["exporters"]["otlp_http/mlflow"]
    assert exporter["auth"]["authenticator"] == "bearertokenauth/mlflow"
    assert exporter["headers"]["x-mlflow-experiment-id"] == "${env:TRACE_EXPERIMENT_ID}"
    assert exporter["headers"]["x-mlflow-workspace"] == "${env:MLFLOW_WORKSPACE}"
    assert config["extensions"]["bearertokenauth/mlflow"]["filename"].endswith("serviceaccount/token")
    assert _collector()["spec"]["serviceAccount"] == "uc2-trace-collector"
    rule = _object(_template(), "Role", "uc2-trace-writer")["rules"][0]
    assert rule["verbs"] == ["get", "update"] and rule["resourceNames"] == ["${TRACE_EXPERIMENT}"]
    # verify.py checks this identity (AGENT_TOKEN) against the not-granted experiment.
    assert "create token uc2-trace-collector" in _makefile()


def test_sandbox_policy_names_the_payments_service_and_allows_only_refunds():
    service = _object(_template(), "Service", "uc2-payments")
    port = service["spec"]["ports"][0]
    assert port["port"] == 8090 and port["name"] == "http"
    assert "PAYMENTS_HOST := uc2-payments.$(NAMESPACE).svc.cluster.local" in _makefile()

    policy = _rendered_policy()
    assert set(policy["network_policies"]) == {"payments_refunds"}
    rule = policy["network_policies"]["payments_refunds"]
    (endpoint,) = rule["endpoints"]
    assert endpoint["host"] == "uc2-payments.uc2-rhoai-openshell.svc.cluster.local"
    assert endpoint["port"] == port["port"]
    assert endpoint["protocol"] == "rest" and endpoint["enforcement"] == "enforce"
    assert endpoint["rules"] == [{"allow": {"method": "POST", "path": "/v1/refunds"}}]
    # A cluster Service resolves to a private address: OpenShell refuses it unless the
    # endpoint lists the Service CIDR.
    assert endpoint["allowed_ips"] == ["172.30.0.0/16"]
    assert rule["binaries"] == [{"path": "/usr/bin/python3.12"}]
    assert "/opt/app-root" in policy["filesystem_policy"]["read_only"]


def test_payments_service_runs_the_local_code_and_keeps_the_ledger_outside_the_sandbox():
    deployment = _object(_template(), "Deployment", "uc2-payments")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["command"] == ["python", "/opt/payments/app.py"]
    env = {e["name"]: e["value"] for e in container["env"]}
    assert env["PORT"] == "8090" and env["LEDGER_FILE"].startswith("/data/")
    volumes = {v["name"]: v for v in deployment["spec"]["template"]["spec"]["volumes"]}
    assert volumes["code"]["configMap"]["name"] == "uc2-payments-code"
    assert "create configmap uc2-payments-code" in _makefile() and "payments/app.py" in _makefile()
    # `make ledger` / `make evidence` read the ledger through the API server's service proxy.
    assert "/services/uc2-payments:http/proxy/v1/ledger" in _makefile()


def test_eval_job_reaches_the_sandboxes_through_the_gateway():
    job_template = _load("openshift/eval-job.yaml")
    params = {p["name"]: p.get("value") for p in job_template["parameters"]}
    job = _object(job_template, "Job")
    pod = job["spec"]["template"]["spec"]
    assert pod["serviceAccountName"] == "uc2-evaluator"
    container = pod["containers"][0]
    command = container["args"][0]
    assert command.startswith("python -m support_agent.openshell_forward")
    assert "--agent v1=http://127.0.0.1:${V1_PORT}" in command
    assert "--agent v2=http://127.0.0.1:${V2_PORT}" in command
    assert container["image"].endswith("/uc2-eval:latest")
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert urlparse(env["OPENSHELL_GATEWAY_ENDPOINT"]).hostname == "openshell"
    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
    assert mounts["openshell-client-tls"] == env["OPENSHELL_CLIENT_TLS_DIR"]
    secret = next(v for v in pod["volumes"] if v["name"] == "openshell-client-tls")["secret"]
    assert secret["secretName"] == "openshell-client-tls"
    # The Job's sandboxes and ports are the ones the Makefile creates and binds.
    makefile = _makefile()
    for version, port in (("V1", "8000"), ("V2", "8001")):
        assert params[f"{version}_PORT"] == port
        assert f"{version}_AGENT_PORT ?= {port}" in makefile
        assert f"{version}_SANDBOX ?= {params[f'{version}_SANDBOX']}" in makefile


def test_gateway_registration_writes_a_cli_entry_without_gateway_add(tmp_path, monkeypatch):
    tls = tmp_path / "tls"
    tls.mkdir()
    for key in ("ca.crt", "tls.crt", "tls.key"):
        (tls / key).write_text(key)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    gateway_dir = openshell_forward.register_gateway("in-cluster", "https://openshell:8080", tls)
    metadata = yaml.safe_load((gateway_dir / "metadata.json").read_text())
    assert metadata["gateway_endpoint"] == "https://openshell:8080" and metadata["auth_mode"] == "mtls"
    assert (gateway_dir / "mtls" / "tls.key").stat().st_mode & 0o777 == 0o600
    assert openshell_forward.parse_targets(["uc2-agent-v1=8000"]) == {"uc2-agent-v1": 8000}


def test_eval_image_pins_the_openshell_cli_by_checksum():
    containerfile = (DEMO_DIR / "agent/Containerfile.eval").read_text()
    sha = re.search(r"OPENSHELL_SHA256=([0-9a-f]{64})", containerfile)
    assert sha and "sha256sum -c" in containerfile
    assert hashlib.sha256(b"").hexdigest() != sha.group(1)
    build = _object(_template(), "BuildConfig", "uc2-eval")
    assert build["spec"]["strategy"]["dockerStrategy"]["from"]["name"] == "uc2-agent:latest"


def test_llm_provider_profile_matches_the_agent_interpreter():
    profile = _load("openshell/providers/llm.yaml.tmpl")
    assert profile["id"] == "uc2-llm" and profile["binaries"] == ["/usr/bin/python3.12"]
    (endpoint,) = profile["endpoints"]
    assert endpoint["rules"] == [{"allow": {"method": "POST", "path": "${LLM_PATH_PREFIX}/chat/completions"}}]
