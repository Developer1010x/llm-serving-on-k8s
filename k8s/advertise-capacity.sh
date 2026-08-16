#!/usr/bin/env bash
# Advertise a fake `nvidia.com/gpu` extended resource on the kind node.
#
# This is the mechanism documented in the Kubernetes docs under "Advertise extended resources
# for a node": a PATCH against the node's status.capacity. It is enough to reproduce the
# SCHEDULING behaviour in SCHED-01 and SCHED-02, because the scheduler's arithmetic over
# extended resources does not care where the capacity came from.
#
# It is NOT a device plugin. It never runs Allocate, so nothing is injected into any container.
# See LIMITATIONS.md. `make exp-validate` replays these same manifests against the real plugin.
set -euo pipefail
IFS=$'\n\t'

NODE="${1:-llm-serving-lab-control-plane}"
COUNT="${2:-1}"

# ~1 in the resource name is the JSON-Patch escape for "/" (RFC 6901).
kubectl proxy --port=8001 >/dev/null 2>&1 &
PROXY_PID=$!
trap 'kill "${PROXY_PID}" 2>/dev/null || true' EXIT
sleep 2

curl -sS --fail \
  --header "Content-Type: application/json-patch+json" \
  --request PATCH \
  --data "[{\"op\": \"add\", \"path\": \"/status/capacity/nvidia.com~1gpu\", \"value\": \"${COUNT}\"}]" \
  "http://localhost:8001/api/v1/nodes/${NODE}/status" >/dev/null

echo "advertised nvidia.com/gpu=${COUNT} on ${NODE}"
kubectl get node "${NODE}" -o jsonpath='{.status.capacity}' | tr ',' '\n'
