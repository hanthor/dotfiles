#!/bin/bash
# Builds Fern for the life hub and imports it into bihar's k3s containerd. Run as james on bihar.
set -euo pipefail
cd "$(dirname "$0")"
FERN_REF=${1:-v0.2.0}
IMAGE=localhost/fern:$FERN_REF
podman build --build-arg FERN_REF="$FERN_REF" -t "$IMAGE" -f Containerfile . > build.log 2>&1 || { tail -40 build.log; exit 1; }
podman save --format docker-archive "$IMAGE" | sudo /usr/local/bin/k3s ctr -n k8s.io images import - >/dev/null
echo "$IMAGE"
