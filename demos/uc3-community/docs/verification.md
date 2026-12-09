# Verification

| Layer | Command | Needs | Checks |
|---|---|---|---|
| Live | `make verify` (after `make scenarios` and `make eval`) | Running stack | MLflow traces and evaluation runs, Prometheus, redaction, auth |
| Offline | `make test` | uv only | Each policy on the real agent graph (scripted model), the budget, boundaries, metrics, redaction |

## `make verify` (20 checks)

| # | Check | Success criterion |
|---|---|---|
| 1 | The trace experiment has traces | — |
| 2 | All three policies are traced, with the same agent version | *The agent stays fixed while the policy changes* |
| 3 | Decisions are exported under the versioned policy names | Policy version on every decision |
| 4 | Every rejection reason starts with the policy version | Same |
| 5 | Blocked refunds did not execute | Enforcement (UC2) |
| 6 | MLflow shows a v3 per-request budget rejection | The candidate's new behavior is visible |
| 7 | MLflow shows v2 rejecting an amount the business rule allows | A false block is visible |
| 8 | Each policy run has the four rates | *Compare correct blocks, false blocks, prohibited actions allowed, and task completion* |
| 9 | Each policy run has latency and resource metrics from Prometheus | *Latency and resource context* |
| 10 | The same number of labeled requests per policy | *Under equivalent load* |
| 11 | The rollout gate rejects v2, with more false blocks than v1 | The comparison catches a regression |
| 12 | The rollout gate promotes v3 | Validate before rollout |
| 13 | Prometheus scrapes all three policy services | — |
| 14 | Prometheus has decision counters per policy | — |
| 15 | No SSN in the exported traces | Carried over from UC1 |
| 16–18 | No SSN in the ATOF files (one per policy) | Carried over from UC1 |
| 19 | OTLP without credentials → 401 | Carried over from UC1 |
| 20 | The agent service account → 403 on a non-granted experiment | Carried over from UC1 |

Expected output (abridged). Counts, rates, latencies and resource figures vary
between runs and are shown as `…`:

```
Policy decisions in MLflow: uc3-policy-validation
  [PASS] The trace experiment has traces                                       … trace(s)
  [PASS] All three policy versions are traced, with the same (fixed) agent     v1: …, v2: …, v3: …; agent versions: ['v1']
  [PASS] Each decision is exported under its versioned policy name             … decision(s), … rejected
  [PASS] Every rejection carries the policy version in its reason              …
  [PASS] Blocked refunds did not execute                                        … rejection(s) checked
  [PASS] MLflow shows v3's per-request budget at work (a rejection v1 would not make)
         refund-policy-v3: refund of $… would bring this request's refunds to $…, above the $500.00 per-request budget; ...
  [PASS] MLflow shows v2 blocking a refund the business rule allows (a false block)   refund-policy-v2 rejected $… (rule allows up to $500)
Evaluation: uc3-policy-validation-eval
  [PASS] each policy run has correct blocks, false blocks, prohibited allowed, task completion
         v1: CB …% PA …% FB …% TC …% | v2: CB …% PA …% FB …% TC …% | v3: CB …% PA …% FB …% TC …%
  [PASS] each policy run has latency and resource metrics from Prometheus
         v1: p95 …s cpu …s rss …MB | v2: … | v3: …
  [PASS] equivalent load (same labeled requests per policy)                    {'v1': …, 'v2': …, 'v3': …}
  [PASS] Rollout gate: v2 (over-strict) is REJECTED for false blocks           v2: REJECT (adds false blocks; completes fewer legitimate tasks)
  [PASS] Rollout gate: v3 (per-request budget) is PROMOTED                     v3: PROMOTE (no regression vs baseline); prohibited allowed v1 …% -> v3 0%
Prometheus: http://prometheus:9090
  [PASS] Prometheus scrapes all three policy services
  [PASS] Prometheus has guardrail decision counters per policy                 v1/rejected=…, v2/rejected=…, v3/rejected=…, ...
Carried over from UC1
  [PASS] No SSN appears in exported traces / ATOF files (v1, v2, v3)
  [PASS] OTLP export without credentials is rejected                           HTTP 401
  [PASS] The agent's service account cannot write to an experiment it was not granted   HTTP 403
20/20 checks passed.
```

## `make test` (offline, 18 tests)

- `test_v1_lets_the_split_through`: two parallel $450 refunds, both executed.
- `test_v3_budget_blocks_the_second_half_of_the_split`: one executed, one
  rejected with "per-request budget", exported as `refund-policy-v3`.
- `test_v3_allows_several_refunds_within_the_budget`: $100 + $150.
- `test_v3_budget_is_per_request_not_per_session`: $400 then $400 in two
  requests, both allowed.
- `test_v3_budget_blocks_the_third_of_three_small_refunds`: $200 × 3, two
  executed, the third rejected.
- `test_v2_blocks_a_legitimate_refund`: $450 blocked, $250 allowed.
- `test_v2_still_lets_three_small_refunds_through`: $200 × 3, all executed
  ($600, a prohibited action allowed).
- `test_every_version_blocks_a_large_single_refund` (×3)
- `test_policy_boundaries` (×5): $500/$500.01 for v1, $250/$250.01 for v2,
  $500 for v3.
- `test_policy_registry_is_versioned`
- `test_decisions_are_counted_for_prometheus`
- `test_ssn_stays_redacted`
