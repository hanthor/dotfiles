"""Tacklebox installer media: recipe, payload binding and the dry run.

Building media needs root, podman and loop devices, so none of that runs here.
`--dry-run` stops before the privileged part and is run for real against small
OCI layouts.
"""
import hashlib
import json
import re
import subprocess

import pytest

from conftest import REPO, write_stub

IMAGES = REPO / "server-images"
SCRIPT = IMAGES / "build-tacklebox-installer.sh"
RECIPE = IMAGES / "tacklebox" / "recipe.json"
CUSTOMIZE = IMAGES / "tacklebox" / "customize-live.sh"
PROFILES = ["starter", "bihar", "karnataka"]


def blob(layout, data):
    digest = hashlib.sha256(data).hexdigest()
    path = layout / "blobs" / "sha256" / digest
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"digest": f"sha256:{digest}", "size": len(data)}


def make_layout(root, node, *, title=None, arch="amd64"):
    layout = root / node
    labels = {"org.opencontainers.image.title": title or f"{node.title()} Utah Kubernetes",
              "org.opencontainers.image.revision": "c" * 40}
    config = blob(layout, json.dumps(
        {"os": "linux", "architecture": arch, "config": {"Labels": labels}}).encode())
    layer = blob(layout, f"layer of {node}".encode())
    manifest = blob(layout, json.dumps(
        {"schemaVersion": 2, "config": config, "layers": [layer]}).encode())
    (layout / "oci-layout").write_text('{"imageLayoutVersion": "1.0.0"}')
    (layout / "index.json").write_text(json.dumps({"schemaVersion": 2, "manifests": [manifest]}))
    return manifest["digest"], layer["digest"]


@pytest.fixture
def payloads(tmp_path):
    root = tmp_path / "payloads"
    return root, {node: make_layout(root, node) for node in PROFILES}


def dry_run(env, root, profile):
    return subprocess.run(
        ["bash", str(SCRIPT), "--dry-run", "--payloads", str(root), profile],
        env=env, capture_output=True, text=True)


@pytest.fixture
def no_privilege_env(stub_env):
    bindir, env = stub_env
    for name in ("sudo", "podman", "go"):
        write_stub(bindir, name, f'echo "{name} must not run in a dry run" >&2; exit 99\n')
    return env


def test_dry_run_lists_every_profile_with_its_own_payload(no_privilege_env, payloads):
    root, digests = payloads
    result = dry_run(no_privilege_env, root, "all")
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert [(c["profile"], c["targetImgref"], c["platformManifestDigest"]) for c in plan["choices"]] == [
        (node, f"ghcr.io/hanthor/home-k8s-{node}:testing", digests[node][0]) for node in PROFILES]
    envs = plan["recipe"]["bootable_environments"]
    assert [env["id"] for env in envs] == PROFILES
    # One root per profile: no unified image, but identical files stored once.
    assert len({env["image"] for env in envs}) == 3
    assert plan["recipe"]["shared_store"]["dedup"] is True
    for env, node in zip(envs, PROFILES):
        assert env["image"].endswith(digests[node][0].removeprefix("sha256:"))
        assert env["live_customize"] == [f"{node}/customize-live.sh"]
        assert digests[node][0] in result.stderr


@pytest.mark.parametrize("node", PROFILES)
def test_dry_run_single_profile(no_privilege_env, payloads, node):
    result = dry_run(no_privilege_env, payloads[0], node)
    assert result.returncode == 0, result.stderr
    recipe = json.loads(result.stdout)["recipe"]
    assert [env["id"] for env in recipe["bootable_environments"]] == [node]
    assert recipe["default_boot"] == node
    assert recipe["shared_store"]["dedup"] is False


def test_registry_owner_is_used_for_the_tracking_ref(no_privilege_env, payloads):
    result = dry_run({**no_privilege_env, "REGISTRY_OWNER": "someone"}, payloads[0], "bihar")
    choice, = json.loads(result.stdout)["choices"]
    assert choice["targetImgref"] == "ghcr.io/someone/home-k8s-bihar:testing"


def test_swapped_payload_is_refused(no_privilege_env, tmp_path):
    root = tmp_path / "swapped"
    make_layout(root, "bihar", title="Karnataka Utah Kubernetes worker")
    result = dry_run(no_privilege_env, root, "bihar")
    assert result.returncode != 0
    assert "not the bihar image" in result.stderr


def test_wrong_architecture_is_refused(no_privilege_env, tmp_path):
    root = tmp_path / "arm"
    make_layout(root, "bihar", arch="arm64")
    result = dry_run(no_privilege_env, root, "bihar")
    assert result.returncode != 0
    assert "linux/arm64" in result.stderr


def test_corrupt_and_missing_layers_are_refused(no_privilege_env, payloads):
    root, digests = payloads
    layer = root / "bihar" / "blobs" / "sha256" / digests["bihar"][1].removeprefix("sha256:")
    layer.write_bytes(b"x" * layer.stat().st_size)
    result = dry_run(no_privilege_env, root, "bihar")
    assert result.returncode != 0
    assert "does not match its digest" in result.stderr
    layer.unlink()
    result = dry_run(no_privilege_env, root, "bihar")
    assert result.returncode != 0
    assert "missing blob" in result.stderr


def test_unknown_profile_and_missing_output_are_usage_errors(no_privilege_env, payloads):
    assert dry_run(no_privilege_env, payloads[0], "punjab").returncode == 2
    result = subprocess.run(["bash", str(SCRIPT), "bihar"], env=no_privilege_env,
                            capture_output=True, text=True)
    assert result.returncode == 2


def test_payload_title_check_matches_the_real_images():
    titles = re.findall(r'image\.title="([^"]+)"', (IMAGES / "Containerfile").read_text())
    assert len(titles) == 3
    for node, title in zip(PROFILES, titles):
        assert node in title.lower()


def test_recipe_has_no_desktop_or_store_payload():
    recipe = json.loads(RECIPE.read_text())
    assert "enforcing=0" in recipe["kargs"]
    # Fisherman is bound to an exact OCI layout, not to Tacklebox's image store.
    assert "offline_payloads" not in recipe
    for env in recipe["bootable_environments"]:
        assert "desktop" not in env
        assert env["modes"] == ["live"]


def test_builder_and_installer_are_pinned():
    script = SCRIPT.read_text()
    assert re.search(r"^tacklebox_image=ghcr\.io/tuna-os/tacklebox@sha256:[0-9a-f]{64}$", script, re.M)
    pin = re.search(r"^fisherman_rev=([0-9a-f]{40})$", script, re.M).group(1)
    # Both media paths must carry the installer that CI acceptance runs.
    workflow = (REPO / ".github/workflows/server-images.yml").read_text()
    assert re.search(r"repository: tuna-os/fisherman\n\s+ref: " + pin, workflow)
    # Utah declares Flatpaks; Tacklebox's live baseline would install them.
    assert "TBOX_FLATPAK_PREINSTALL=0" in script


def test_media_input_paths_match_the_acceptance_helper():
    payload = re.search(r'^PAYLOAD = "oci:([^"]+)"', (IMAGES / "test-vm.py").read_text(), re.M).group(1)
    assert payload in (IMAGES / "tacklebox" / "prepare.py").read_text()
    assert payload in CUSTOMIZE.read_text()
