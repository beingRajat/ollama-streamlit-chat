#!/usr/bin/env bash
# Run ON the RunPod pod (as root). Joins the pod to your tailnet and exposes Ollama
# to your own Tailscale devices only - nothing is opened to the internet.
#
#   TS_AUTHKEY=tskey-auth-xxxx bash scripts/runpod-tailscale.sh
#
# Auth key: https://login.tailscale.com/admin/settings/keys -> "Generate auth key"
#   (one-off, NOT reusable). State lives on /workspace, so the pod keeps the same
#   tailnet name across restarts and the key is only needed the first time.
# Re-run this script after every pod restart (it is idempotent).
set -euo pipefail

HOST="${TS_HOSTNAME:-gpu-pod}"          # laptop reaches Ollama at http://$HOST:11434
OLLAMA_PORT="${OLLAMA_PORT:-11434}"
STATE=/workspace/tailscale              # persistent network volume

command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh
mkdir -p "$STATE"

# Containers have no /dev/net/tun, so run tailscaled in userspace-networking mode.
if ! pgrep -x tailscaled >/dev/null; then
  nohup tailscaled --tun=userspace-networking --statedir="$STATE" >"$STATE/tailscaled.log" 2>&1 &
  for _ in $(seq 20); do tailscale status >/dev/null 2>&1 && break; sleep 1; done
fi

if tailscale status >/dev/null 2>&1; then
  echo "Already logged in to the tailnet."
else
  : "${TS_AUTHKEY:?First run: set TS_AUTHKEY (see header)}"
  tailscale up --auth-key="$TS_AUTHKEY" --hostname="$HOST"
fi

# Forward tailnet TCP $OLLAMA_PORT -> local Ollama. --bg keeps it across restarts of tailscaled.
tailscale serve --bg --tcp="$OLLAMA_PORT" "tcp://localhost:$OLLAMA_PORT"
tailscale serve status
echo "Done. From your laptop: curl http://$HOST:$OLLAMA_PORT/api/tags"
