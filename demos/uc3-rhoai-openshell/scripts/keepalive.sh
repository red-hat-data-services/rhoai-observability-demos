#!/usr/bin/env bash
# Keep the three chat UIs up during a live demo or a recording.
#
# The chat UIs reach the sandboxes through a chain of tunnels on the laptop:
#   localhost:800N -> `openshell forward` -> localhost:18081 (`oc port-forward`) -> gateway -> sandbox
# When the `oc port-forward` drops (network blip, idle API connection), every UI goes down with it.
#
# This script polls each agent's /healthz every INTERVAL seconds through that whole chain, which
# also keeps the tunnels from going idle. If an agent stops answering, it repairs the chain: a fresh
# gateway port-forward when the gateway is unreachable, then the agent forwards that are down.
#
# Usage (from the demo folder):   make keepalive      or   scripts/keepalive.sh
# Stop with Ctrl-C. The forwards stay up after the script stops.
set -u
cd "$(dirname "$0")/.."

NS=$(sed -n 's/^NAMESPACE=//p' config.env 2>/dev/null | tail -1)
NS=${NS:-uc3-rhoai-openshell}
GW=${OPENSHELL_GATEWAY:-uc3-ocp}
GW_PORT=${OPENSHELL_GATEWAY_PORT:-18081}
INTERVAL=${INTERVAL:-2}
PF=.port-forward
FORWARDS="${POLICY_V1_LOCAL_PORT:-8000}:uc3-agent-policy-v1 ${POLICY_V2_LOCAL_PORT:-8001}:uc3-agent-policy-v2 ${POLICY_V3_LOCAL_PORT:-8002}:uc3-agent-policy-v3"
mkdir -p "$PF"

log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*"; }
healthy() { curl -fsS -m 3 "http://127.0.0.1:$1/healthz" 2>/dev/null | grep -q true; }
gateway_ok() { openshell -g "$GW" status 2>/dev/null | grep -q 'Status: Connected'; }

restart_gateway() {
  # Any earlier gateway port-forward (from this folder or another copy of the demo) is replaced.
  pkill -f "port-forward -n $NS svc/openshell $GW_PORT:8080" 2>/dev/null
  sleep 1
  nohup oc port-forward -n "$NS" svc/openshell "$GW_PORT:8080" >>"$PF/gateway.log" 2>&1 </dev/null &
  echo $! >"$PF/gateway.pid"
  for _ in $(seq 1 20); do nc -z 127.0.0.1 "$GW_PORT" 2>/dev/null && break; sleep 0.25; done
  for _ in $(seq 1 20); do gateway_ok && return 0; sleep 0.5; done
  return 1
}

restart_forward() {  # $1 local port, $2 sandbox
  openshell -g "$GW" forward stop "$1" "$2" >/dev/null 2>&1
  openshell -g "$GW" forward start "$1" "$2" -d </dev/null >"$PF/forward-$2.log" 2>&1
}

trap 'log "stopped (the forwards stay up)"; exit 0' INT TERM
log "watching ${FORWARDS// /, } through gateway $GW (localhost:$GW_PORT), every ${INTERVAL}s"

while :; do
  down=""
  for f in $FORWARDS; do healthy "${f%%:*}" || down="$down $f"; done
  if [ -n "$down" ]; then
    log "down:$down"
    if ! gateway_ok; then
      log "gateway unreachable: restarting the port-forward"
      if ! restart_gateway; then log "gateway still unreachable, retrying"; sleep "$INTERVAL"; continue; fi
    fi
    # Wait only for these restarts: a bare `wait` would also wait for the gateway port-forward
    # started above, which never exits, and hang the loop.
    pids=""
    for f in $down; do restart_forward "${f%%:*}" "${f#*:}" & pids="$pids $!"; done
    wait $pids
    ok=0
    for _ in $(seq 1 15); do
      ok=1; for f in $down; do healthy "${f%%:*}" || ok=0; done
      [ "$ok" = 1 ] && break; sleep 1
    done
    if [ "$ok" = 1 ]; then log "restored:$down"; else log "still down:$down (retrying)"; fi
  fi
  sleep "$INTERVAL"
done
