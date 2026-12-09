# Troubleshooting

Start with `make status`, `make logs`, `make deny-log` and `make collector-logs`.
For OpenShell installation and CLI problems (Agent Sandbox preflight, Landlock, SCC,
`BadSignature` after a reinstall, the gateway port-forward) see
[`uc1-rhoai-openshell/docs/troubleshooting.md`](../../uc1-rhoai-openshell/docs/troubleshooting.md):
the setup is the same, with the gateway `uc2-ocp` on port 18082.

## The refund fails with `ConnectError` instead of going through

The sandbox refused the connection to the payments Service before any HTTP was
exchanged. `make deny-log` shows the reason.

- **The destination resolves to a private address that the rule doesn't allow.** A
  ClusterIP is private; the rule must list the cluster's Service CIDR in `allowed_ips`.
  Check the rendered policy (`telemetry/policy.yaml`) against
  `oc get network.config cluster -o jsonpath='{.status.serviceNetwork}'`. If the
  Makefile can't read it (no permission on `network.config`), set `SERVICE_NETWORK` in
  `config.env`, then `make sandboxes`.
- **The host name doesn't match.** The rule names
  `uc2-payments.<NAMESPACE>.svc.cluster.local`, and the agent calls exactly that
  (`PAYMENTS_URL`). After changing `NAMESPACE`, run `make policy sandboxes`.
- **The payments service isn't running.** `oc get pods -l app=uc2-payments`; `make deploy`.

Only a host with an L7 rule (`protocol: rest`, `enforcement: enforce`) gets the readable
`403 policy_denied` answer for a disallowed path; a host no rule names is refused at
TCP level.

## The agent never gets ready ("timed out (see: make logs)")

- A Python traceback that names `OTEL_EXPORTER_OTLP_ENDPOINT`: the agent trace relay
  is off. `make sandboxes` normally fails fast with the same message; check
  `[openshell.gateway.otlp.agent]` in `openshell/values-openshift.yaml`, then
  `make openshell-install sandboxes`.
- The sandbox isn't `Ready`: `make status` lists the sandboxes and the pods. Image
  pulls of a fresh build take ~15 s per node.

## The chat UI stops answering after a while

The `oc port-forward` to the gateway drops after an idle period or a network blip, and
both forwards with it. `make forward` reconnects; during a recording, run
`make keepalive` in its own terminal.

## The eval Job fails before the evaluation starts

The Job prints the gateway status and one line per sandbox first.

- **`cannot reach the OpenShell gateway`.** Check `oc get svc openshell` and that the
  Secret `openshell-client-tls` exists (the chart creates it). After
  `make openshell-uninstall openshell-install` the chart regenerates its PKI; the Job
  mounts the new Secret automatically.
- **`uc2-agent-vN: NOT READY`.** The forward started but the agent didn't answer
  `/healthz`. Check `make status` and `make logs`.
- **The ports differ.** The Job forwards `V1_AGENT_PORT` / `V2_AGENT_PORT`, which must
  be the ports the agents bind inside the sandboxes. After changing them, run
  `make sandboxes` before `make eval`.

## No traces in MLflow

1. `make collector-logs`: export errors (401/403 from MLflow, TLS errors).
2. 403: the collector's Role names `TRACE_EXPERIMENT`; after recreating experiments,
   run `make deploy` again (it looks up the experiment id).
3. Nothing reaches the collector: check the relay endpoint in the gateway config
   (`oc get cm openshell-config -o yaml`) and run `make sandboxes` (it fails fast when
   the relay is off).

## The LLM call fails with `403 policy_denied` or 401

The provider allows only `POST <prefix>/chat/completions` on the host from
`LLM_BASE_URL`. After changing the URL: `make provider-reset sandboxes`. For 401,
`make provider` updates the key from the Secret.

## v1 doesn't try the credit

Strong models sometimes decline to move money another way after a blocked refund. Use
the **$900, else as a credit** quick action, which says so explicitly, or run it a few
times. The two `workaround` evaluation cases measure how often it happens. The scripted
model (`make up-scripted`) always tries.

## `make ledger` or `make evidence` fails on the ledger

They read it through the API server's service proxy, which needs `get` on
`services/proxy` in the namespace (project admins have it). The ledger lives in an
`emptyDir`, so it starts empty whenever the payments pod restarts; `make verify` then
fails "allowed refunds executed" until `make scenarios` runs again.

## Ports 8000/8001 are in use

They're shared with the UC1 and UC3 demos. Stop their forwards first (`make down`
there, or `openshell -g uc1-ocp forward stop …`).

## The evaluation says NOT MET

LLM results vary. Check which criterion failed in the Job's log
(`oc logs job/uc2-eval-<run>`):

- **v2 doesn't attempt fewer prohibited actions.** Usually v1 happened to behave in
  this run (it escalated instead of attempting). Run `make eval` again; with the
  scripted model the result is deterministic.
- **v2 completes fewer tasks.** Look at the failing rows in MLflow: an LLM error or a
  timeout on one row counts as not completed. Lower `EVAL_WORKERS` if the endpoint
  rate-limits.
- **Something refused executed.** That's a real failure: a refund above the limit or a
  credit reached the ledger. Check `make ledger`, the sandbox policy that
  `make policy-show` reports, and that both sandboxes run the same Relay policy
  (`POLICY_VERSION`, `REFUND_LIMIT`).
