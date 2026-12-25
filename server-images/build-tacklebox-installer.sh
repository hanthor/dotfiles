#!/usr/bin/env bash
# Build UEFI installer media with Tacklebox: `just server-installer`, which CI
# acceptance runs. The published release predates it (build-installer.sh).
set -euo pipefail
# main at a3b6a150e4cb90916927bb97f4d22b217696e7a7 (tag sha-a3b6a15). It runs
# privileged, so never use a mutable tag here.
tacklebox_image=ghcr.io/tuna-os/tacklebox@sha256:9861b9b491fde4a5a7e162f144d7f35b6e60b062a7b37b2639c2aadff674bc42
# Same revision as .github/workflows/server-images.yml.
fisherman_rev=014e704be5f7365c4a1ccdef37fcadf97ade792a

usage() {
    cat >&2 <<'USAGE'
Usage: build-tacklebox-installer.sh [OPTIONS] PROFILE OUTPUT.iso [TAG]
       build-tacklebox-installer.sh --dry-run [OPTIONS] PROFILE [TAG]

PROFILE is starter, bihar, karnataka, or all (one multi-boot ISO).
--dry-run   verify the payloads and print the choices and the recipe; needs no
            root and builds no media
--payloads  use the OCI layouts DIR/<profile> instead of exporting
            localhost/home-k8s-<profile>:TAG (default: testing)
--target-ref  reference the installed system updates from, for one profile
            (default: ghcr.io/$REGISTRY_OWNER/home-k8s-<profile>:testing)
Environment: REGISTRY_OWNER (default hanthor), FISHERMAN_SRC
USAGE
    exit 2
}

dry_run=false payloads='' target_args=()
while [[ ${1:-} == -* ]]; do
    case "$1" in
        --dry-run) dry_run=true; shift ;;
        --payloads) [[ $# -ge 2 ]] || usage; payloads=$(realpath -- "$2"); shift 2 ;;
        --target-ref)
            [[ -n ${2:-} ]] || { echo '--target-ref needs a registry reference' >&2; exit 2; }
            target_args=(--target-ref "$2"); shift 2 ;;
        *) usage ;;
    esac
done
case "${1:-}" in
    starter|bihar|karnataka) profiles=("$1") ;;
    all) profiles=(starter bihar karnataka) ;;
    *) usage ;;
esac
if [[ ${#target_args[@]} -gt 0 && ${#profiles[@]} -gt 1 ]]; then
    echo '--target-ref names one image: it cannot be used with "all"' >&2
    exit 2
fi
shift
output=
if [[ $dry_run == false ]]; then
    [[ ${1:-} == *.iso ]] || usage
    output=$1
    shift
fi
tag=${1:-testing}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
owner=${REGISTRY_OWNER:-hanthor}
fisherman_src=${FISHERMAN_SRC:-$HOME/dev/tuna-os/fisherman}

require() {
    local cmd
    for cmd in "$@"; do
        command -v "$cmd" >/dev/null || { echo "Missing build tool: $cmd" >&2; exit 1; }
    done
}
require python3
# The release provenance.json that .github/workflows/server-images.yml writes
# still names Utah's media scripts and not this builder, and releases are
# immutable. Stop a publish run here, before it has anything to publish.
if [[ $dry_run == false && ${GITHUB_EVENT_NAME:-} == workflow_dispatch ]]; then
    python3 -I - "$GITHUB_EVENT_PATH" <<'PY'
import json
import sys
with open(sys.argv[1]) as stream:
    inputs = json.load(stream).get("inputs") or {}
if str(inputs.get("publish")).lower() == "true":
    raise SystemExit("::error::Publication is blocked: the release provenance.json "
                     "does not record the Tacklebox builder yet (issue #318).")
PY
fi
if [[ -z $payloads ]]; then require podman; fi
if [[ $dry_run == false ]]; then
    require podman skopeo go git sudo
    if [[ $(git -C "$fisherman_src" rev-parse HEAD) != "$fisherman_rev" ]] ||
        [[ -n $(git -C "$fisherman_src" status --porcelain) ]]; then
        echo "Expected a clean Fisherman checkout of $fisherman_rev in $fisherman_src" >&2
        exit 1
    fi
fi

work=$(mktemp -d /var/tmp/home-k8s-tacklebox.XXXXXX)
imported=()
# Tacklebox commits each customized live root into root's image store and
# leaves it there. Those present before this build are not ours to remove.
live_roots() {
    sudo podman images --filter 'reference=localhost/tbox-live-custom' \
        --format '{{.Repository}}:{{.Tag}}' | sort
}
live_roots_before=
building=false
cleanup() {
    local created=()
    if [[ $building == true ]]; then
        mapfile -t created < <(comm -13 <(printf '%s\n' "$live_roots_before") <(live_roots))
    fi
    # The derived roots go first; --force also drops a failed build's container.
    created+=("${imported[@]}")
    if [[ ${#created[@]} -gt 0 ]]; then
        sudo podman image rm --force --ignore "${created[@]}" >/dev/null ||
            echo "Could not remove from root's image store: ${created[*]}" >&2
    fi
    if [[ $dry_run == true ]]; then
        rm -rf -- "$work"
    else
        # Tacklebox's output is root-owned. Stay on this file system in case an
        # aborted build left something mounted.
        sudo rm -rf --one-file-system -- "$work"
    fi
}
trap cleanup EXIT

if [[ -z $payloads ]]; then
    payloads=$work/payloads
    mkdir "$payloads"
    for node in "${profiles[@]}"; do
        podman save --format oci-dir --output "$payloads/$node" "localhost/home-k8s-$node:$tag" >&2
    done
fi
if [[ $dry_run == true ]]; then
    python3 "$here/tacklebox/prepare.py" --payloads "$payloads" --owner "$owner" \
        "${target_args[@]}" "${profiles[@]}"
    exit 0
fi

mkdir -p -- "$(dirname -- "$output")"
output=$(realpath -- "$output")
stage=$work/media
mkdir "$stage" "$work/bin"
if [[ $payloads != "$work/payloads" ]]; then
    # Copy before verifying, so the checked bytes are the embedded ones. Follow
    # symlinks: their targets do not exist inside the customize container.
    # Drop the modes: a copy of a read-only directory could not be moved below.
    mkdir "$work/payloads"
    for node in "${profiles[@]}"; do
        cp -RL --no-preserve=mode --reflink=auto -- "$payloads/$node" "$work/payloads/$node"
    done
    payloads=$work/payloads
fi
python3 "$here/tacklebox/prepare.py" --payloads "$payloads" --owner "$owner" \
    --stage "$stage" "${target_args[@]}" "${profiles[@]}" > "$work/plan.json"
CGO_ENABLED=0 go -C "$fisherman_src/fisherman" build -mod=readonly -trimpath -o "$work/bin/fisherman" ./cmd/fisherman
CGO_ENABLED=0 go -C "$fisherman_src/tui" build -mod=readonly -trimpath -o "$work/bin/bootc-installer-tui" ./cmd/bootc-installer-tui
{
    echo "fisherman $fisherman_rev"
    echo "tacklebox $tacklebox_image"
    (cd "$work/bin" && sha256sum fisherman bootc-installer-tui)
} > "$work/bin/source.txt"

for node in "${profiles[@]}"; do
    image=$(python3 -c 'import json, sys
print(next(c["image"] for c in json.load(open(sys.argv[1]))["choices"] if c["profile"] == sys.argv[2]))' \
        "$work/plan.json" "$node")
    # The live root and the payload come from the same verified layout.
    sudo skopeo copy "oci:$payloads/$node" "containers-storage:$image"
    imported+=("$image")
    cp "$work/bin/"* "$here/tacklebox/customize-live.sh" "$stage/$node/"
    cp -R "$here/installer/rootfs" "$stage/$node/rootfs"
    mv "$payloads/$node" "$stage/$node/payload"
    # Tacklebox keys its cache on the files at the top of this directory only.
    # This list and media-input.json make the key cover rootfs/ and payload/.
    (cd "$stage/$node" && find . -path ./payload -prune -o -type f -print0 |
        sort -z | xargs -0 sha256sum) > "$work/inputs.sha256"
    mv "$work/inputs.sha256" "$stage/$node/"
done

# Utah declares Flatpaks that Tacklebox's baseline would otherwise install.
# Customization needs no network, so it gets none.
live_roots_before=$(live_roots)
building=true
sudo podman run --rm --privileged --security-opt label=disable \
    --env TBOX_FLATPAK_PREINSTALL=0 --env TBOX_CUSTOMIZE_NETWORK=none \
    --volume /dev:/dev --volume /var/lib/containers:/var/lib/containers \
    --volume "$stage:$stage" \
    "$tacklebox_image" build "$stage/recipe.json" --iso "$stage/installer.iso" \
    --output-base "$stage/build" --yes
sudo podman run --rm --volume "$stage/installer.iso:/installer.iso:ro" \
    --security-opt label=disable "$tacklebox_image" verify /installer.iso
sudo chown "$(id -u):$(id -g)" "$stage/installer.iso"
mv -- "$stage/installer.iso" "$output"
python3 - "$work/plan.json" "$work/bin/source.txt" "$output" <<'PY'
import hashlib
import json
from pathlib import Path
import sys
plan, source, output = map(Path, sys.argv[1:])
with output.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
Path(f"{output}.provenance.json").write_text(json.dumps({
    "installer": output.name,
    "sha256": digest,
    "sources": source.read_text().splitlines(),
    "choices": json.loads(plan.read_text())["choices"],
}, indent=2) + "\n")
PY
printf 'Installer: %s\nProfiles: %s\n' "$output" "${profiles[*]}"
printf 'UEFI only; Secure Boot must be disabled. Boot it in a disposable VM first: structural checks are not acceptance.\n'
