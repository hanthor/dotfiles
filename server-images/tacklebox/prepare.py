#!/usr/bin/env python3
"""Bind each installer profile to its exact OCI payload and render the recipe.

Prints the plan (choices and Tacklebox recipe) as JSON on stdout and a summary
on stderr. With --stage, also writes recipe.json and one media-input.json per
profile there. Standard library only.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

LIVE_PAYLOAD = "/usr/share/home-k8s/payload"
PROFILES = ("starter", "bihar", "karnataka")


def read_blob(layout, descriptor, *, load=False):
    """Check a blob's size and sha256; return its bytes only when asked."""
    algorithm, _, digest = descriptor["digest"].partition(":")
    if algorithm != "sha256" or len(digest) != 64 or not set(digest) <= set("0123456789abcdef"):
        raise SystemExit(f"{layout}: unsupported digest {descriptor['digest']!r}")
    path = layout / "blobs" / algorithm / digest
    if not path.is_file():
        raise SystemExit(f"{layout}: missing blob {descriptor['digest']}")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest or path.stat().st_size != descriptor["size"]:
        raise SystemExit(f"{layout}: blob does not match its digest {descriptor['digest']}")
    return path.read_bytes() if load else None


def inspect_payload(layout, node):
    """Verify the whole layout and return (manifest digest, source revision)."""
    try:
        version = json.loads((layout / "oci-layout").read_text())["imageLayoutVersion"]
        manifests = json.loads((layout / "index.json").read_text())["manifests"]
    except OSError as error:
        raise SystemExit(f"{layout}: not an OCI layout: {error}") from None
    if version != "1.0.0" or len(manifests) != 1:
        raise SystemExit(f"{layout}: expected an OCI 1.0.0 layout with exactly one manifest")
    manifest = json.loads(read_blob(layout, manifests[0], load=True))
    if "config" not in manifest or not manifest.get("layers"):
        raise SystemExit(f"{layout}: expected an image manifest with layers, not an index")
    config = json.loads(read_blob(layout, manifest["config"], load=True))
    platform = f"{config.get('os')}/{config.get('architecture')}"
    if platform != "linux/amd64":
        raise SystemExit(f"{layout}: payload is {platform}, expected linux/amd64")
    labels = config.get("config", {}).get("Labels") or {}
    title = labels.get("org.opencontainers.image.title", "")
    if node not in title.lower():
        raise SystemExit(f"{layout}: payload titled {title!r} is not the {node} image")
    for layer in manifest["layers"]:
        read_blob(layout, layer)
    return manifests[0]["digest"], labels.get("org.opencontainers.image.revision", "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payloads", type=Path, required=True, help="directory with one OCI layout per profile")
    parser.add_argument("--owner", required=True, help="GHCR owner of the canonical tracking references")
    parser.add_argument("--target-ref", help="tracking reference of a single profile, instead of the owner's")
    parser.add_argument("--stage", type=Path, help="write recipe.json and media-input.json files here")
    parser.add_argument("profiles", nargs="+", choices=PROFILES)
    args = parser.parse_args()
    if args.target_ref and len(args.profiles) > 1:
        parser.error("--target-ref names one image and needs exactly one profile")

    recipe = json.loads(Path(__file__).with_name("recipe.json").read_text())
    recipe["bootable_environments"] = [
        env for env in recipe["bootable_environments"] if env["id"] in args.profiles]
    # Each profile keeps its own root and payload. On multi-boot media the
    # combined squashfs stores their identical files, OCI blobs included, once.
    recipe["shared_store"]["dedup"] = len(args.profiles) > 1
    recipe["default_boot"] = recipe["bootable_environments"][0]["id"]
    choices = []
    for env in recipe["bootable_environments"]:
        node = env["id"]
        digest, revision = inspect_payload(args.payloads / node, node)
        # Name the live root by digest, so it cannot come from another build.
        env["image"] = f"localhost/home-k8s-tacklebox-{node}:{digest.removeprefix('sha256:')}"
        choices.append({
            "profile": node,
            "title": env["title"],
            "image": env["image"],
            "targetImgref": args.target_ref or f"ghcr.io/{args.owner}/home-k8s-{node}:testing",
            "platformManifestDigest": digest,
            "sourceRevision": revision,
        })
        if args.stage:
            (args.stage / node).mkdir(parents=True, exist_ok=True)
            (args.stage / node / "media-input.json").write_text(json.dumps({
                "schemaVersion": 1,
                "kind": "home-k8s-live",
                "image": f"oci:{LIVE_PAYLOAD}",
                "platformManifestDigest": digest,
                "ociLayoutPath": LIVE_PAYLOAD,
                "targetImgref": choices[-1]["targetImgref"],
                "platform": "linux/amd64",
            }, indent=2) + "\n")
    if args.stage:
        (args.stage / "recipe.json").write_text(json.dumps(recipe, indent=2) + "\n")
    for choice in choices:
        print(f"{choice['profile']:<10} {choice['targetImgref']}  {choice['platformManifestDigest']}", file=sys.stderr)
    print(json.dumps({"choices": choices, "recipe": recipe}, indent=2))


if __name__ == "__main__":
    main()
