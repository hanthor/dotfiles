#!/bin/bash
# Builds the "life" Frappe image: frappe + erpnext + gameplan + drive + insights + crm + wiki
# (layered base), plus life_hub (agent skills, Containerfile.life),
# then imports it into bihar's k3s containerd. Run as james on bihar from a checkout of this repo; prints the
# image tag to put in ../frappe-life.yaml. Pattern copied from karnataka's frappe-lms-image/build.sh.
# ghcr.io/frappe/erpnext ships erpnext alone, so the layered Containerfile builds the app set.
# Every input is pinned to a tag or commit; read README.md before changing a pin.
set -euo pipefail
cd "$(dirname "$0")"

# frappe tag: also the tag of the docker.io/frappe/build and docker.io/frappe/base images.
FRAPPE_BRANCH=v16.68.0
ERPNEXT_TAG=v16.64.0
FRAPPE_DOCKER_COMMIT=a65dfa2b26ba2cf1d6ea99a0af158a9519d9ee1d

mkdir -p src
cat > src/apps.json <<APPS
[{"url": "https://github.com/frappe/erpnext", "branch": "$ERPNEXT_TAG"},
 {"url": "https://github.com/frappe/gameplan", "branch": "v0.1.60"},
 {"url": "https://github.com/frappe/drive", "branch": "v0.4.5"},
 {"url": "https://github.com/frappe/insights", "branch": "v3.52.1"},
 {"url": "https://github.com/frappe/crm", "branch": "v16.9.0"},
 {"url": "https://github.com/frappe/wiki", "branch": "v3.7.0"}]
APPS
rev=$({ echo "$FRAPPE_BRANCH $FRAPPE_DOCKER_COMMIT"; cat src/apps.json; } | sha256sum | cut -c1-8)
BASE=localhost/frappe-life-base:v16-$rev

# life_hub serves the agent skills over Frappe's MCP endpoint; their source is roles/pi/files/skills/life-*.
rm -rf life_hub/skills && mkdir -p life_hub/skills
cp -r ../../../roles/pi/files/skills/life-* life_hub/skills/
lrev=$(cd life_hub && find . -type f ! -path './*.egg-info/*' -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-8)
IMAGE=localhost/frappe-life:v16-$rev-$lrev

[ -d frappe_docker ] || git clone -q --depth 1 https://github.com/frappe/frappe_docker
# --force drops the sed patch below from an earlier run; it is applied again after the checkout.
git -C frappe_docker fetch -q --depth 1 origin "$FRAPPE_DOCKER_COMMIT"
git -C frappe_docker checkout -q --force "$FRAPPE_DOCKER_COMMIT"
# Drive runs `pnpm install` through corepack, which fetches pnpm 12; pnpm 11+ fails on dependency build
# scripts it was not told to approve (ERR_PNPM_IGNORED_BUILDS). Allow them for the image build.
cf=frappe_docker/images/layered/Containerfile
grep -q dangerously_allow_all_builds "$cf" || sed -i '0,/^RUN --mount=type=secret,id=apps_json/s//ENV pnpm_config_dangerously_allow_all_builds=true npm_config_dangerously_allow_all_builds=true\n&/' "$cf"
# apps.json is a build secret, which podman leaves out of the cache key; CACHE_BUST forces a rebuild
# whenever an input changes. The base tag is the hash of the app list, frappe tag and frappe_docker
# commit: an existing one is reused.
podman image exists "$BASE" || podman build --network host --secret id=apps_json,src=src/apps.json --build-arg CACHE_BUST="$rev" \
  --build-arg FRAPPE_BRANCH="$FRAPPE_BRANCH" --build-arg FRAPPE_IMAGE_PREFIX=docker.io/frappe \
  -f frappe_docker/images/layered/Containerfile -t "$BASE" frappe_docker > build.log 2>&1 \
  || { tail -40 build.log; exit 1; }
podman build --build-arg BASE="$BASE" -f Containerfile.life -t "$IMAGE" . >> build.log 2>&1 \
  || { tail -40 build.log; exit 1; }
podman save --format docker-archive "$IMAGE" | sudo /usr/local/bin/k3s ctr -n k8s.io images import - >/dev/null
echo "$IMAGE"
