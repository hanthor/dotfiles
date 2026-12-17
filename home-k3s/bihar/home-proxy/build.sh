#!/bin/bash
# Builds localhost/caddy-cloudflare:2 on bihar and imports it into k3s containerd.
set -euo pipefail
cd "$(dirname "$0")"
IMAGE=localhost/caddy-cloudflare:2
podman build -t "$IMAGE" -f Containerfile . > build.log 2>&1 || { tail -30 build.log; exit 1; }
podman save --format docker-archive "$IMAGE" | sudo /usr/local/bin/k3s ctr -n k8s.io images import - >/dev/null
echo "$IMAGE"
