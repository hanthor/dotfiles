"""Tacklebox installer media: recipe, payload binding and the dry run.

Building media needs root, podman and loop devices, so none of that runs here.
`--dry-run` stops before the privileged part and is run for real against small
OCI layouts. The full build runs with every privileged tool stubbed, to check
what it hands to Tacklebox.
"""
import hashlib
import json
import re
import shutil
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


# --- full build with stubbed tools -------------------------------------------

def link_directory(layout):
    """DIR/<profile> is a relative symlink to the layout."""
    real = layout.parent / "real" / layout.name
    real.parent.mkdir(exist_ok=True)
    layout.rename(real)
    layout.symlink_to(f"real/{layout.name}")


def link_directory_absolute(layout):
    link_directory(layout)
    real = layout.resolve()
    layout.unlink()
    layout.symlink_to(real)


def link_blobs(layout):
    """A deduplicated layout: each blob is a relative symlink to a shared store."""
    store = layout.parent / "store"
    store.mkdir(exist_ok=True)
    for path in (layout / "blobs" / "sha256").iterdir():
        path.rename(store / path.name)
        path.symlink_to(f"../../../store/{path.name}")


def link_blob_directory(layout):
    real = layout.parent / f"{layout.name}-blobs"
    (layout / "blobs").rename(real)
    (layout / "blobs").symlink_to(f"../{real.name}")


def link_metadata(layout):
    for name in ("index.json", "oci-layout"):
        real = layout.parent / f"{layout.name}-{name}"
        (layout / name).rename(real)
        (layout / name).symlink_to(f"../{real.name}")


def make_read_only(layout):
    """As in a read-only store: moving a copy that kept these modes would fail."""
    for path in [*layout.rglob("*"), layout]:
        path.chmod(0o555 if path.is_dir() else 0o444)


@pytest.fixture
def build(stub_env, tmp_path):
    """Run the whole script; return (result, copy of the stage given to Tacklebox)."""
    bindir, env = stub_env
    pin = re.search(r"^fisherman_rev=(\w+)$", SCRIPT.read_text(), re.M).group(1)
    captured = tmp_path / "captured"
    write_stub(bindir, "sudo", 'exec "$@"\n')
    write_stub(bindir, "git", f'if [[ $3 == rev-parse ]]; then echo {pin}; fi\n')
    write_stub(bindir, "go", 'while [[ $1 != -o ]]; do shift; done; echo binary > "$2"\n')
    write_stub(bindir, "skopeo", f'echo "$2" >> "{tmp_path}/skopeo.log"\n'
               f'echo "${{3#containers-storage:}}" >> "{tmp_path}/root-images"\n')
    # cp --archive keeps symlinks, so the test sees the stage as Tacklebox would.
    write_stub(bindir, "podman", f"""
store="{tmp_path}/root-images"
touch "$store"
if [[ $1 == images ]]; then
    grep '^localhost/tbox-live-custom:' "$store" || true
    exit 0
fi
if [[ $1 == image && $2 == rm ]]; then
    for ref in "${{@:3}}"; do
        [[ $ref == -* ]] || sed -i "\\|^$ref$|d" "$store"
    done
    exit 0
fi
if [[ $1 == save ]]; then
    cp -R "$FAKE_IMAGES/${{6#localhost/home-k8s-}}" "$5"
fi
while [[ $# -gt 0 ]]; do
    if [[ $1 == --iso ]]; then
        cp --archive "$(dirname "$2")" "{captured}"
        echo localhost/tbox-live-custom:made-by-this-build >> "$store"
        [[ -z ${{FAIL_BUILD:-}} ]] || exit 1
        echo iso > "$2"
    fi
    shift
done
""")

    def run(*args, **extra):
        result = subprocess.run(["bash", str(SCRIPT), *args], env={**env, **extra},
                                capture_output=True, text=True)
        return result, captured
    return run


def assert_staged_payload(stage, node, manifest_digest):
    payload = stage / node / "payload"
    links = [path for path in [payload, *payload.rglob("*")] if path.is_symlink()]
    assert links == []
    index = json.loads((payload / "index.json").read_text())
    assert (payload / "oci-layout").is_file()
    assert index["manifests"][0]["digest"] == manifest_digest
    blobs = list((payload / "blobs" / "sha256").iterdir())
    assert len(blobs) == 3
    for path in blobs:
        assert hashlib.sha256(path.read_bytes()).hexdigest() == path.name


@pytest.mark.parametrize("arrange", [
    None, link_directory, link_directory_absolute, link_blobs, link_blob_directory, link_metadata,
    make_read_only])
def test_build_embeds_the_real_payload_bytes(build, payloads, tmp_path, arrange):
    root, digests = payloads
    if arrange:
        for node in PROFILES:
            arrange(root / node)
    output = tmp_path / "out" / "all.iso"
    result, stage = build("--payloads", str(root), "all", str(output))
    assert result.returncode == 0, result.stderr
    for node in PROFILES:
        assert_staged_payload(stage, node, digests[node][0])
        assert json.loads((stage / node / "media-input.json").read_text())[
            "platformManifestDigest"] == digests[node][0]
        # The caller's layouts stay where they were.
        assert (root / node / "index.json").is_file()
    # The live roots come from the verified copy, not from the caller's directory.
    sources = (tmp_path / "skopeo.log").read_text().splitlines()
    assert len(sources) == 3
    assert not [source for source in sources if str(root) in source]
    provenance = json.loads((tmp_path / "out" / "all.iso.provenance.json").read_text())
    assert [c["platformManifestDigest"] for c in provenance["choices"]] == [
        digests[node][0] for node in PROFILES]


def test_build_embeds_exported_images(build, tmp_path):
    images = tmp_path / "images"
    digest, _ = make_layout(images, "bihar")
    (images / "bihar").rename(images / "bihar:testing")
    result, stage = build("bihar", str(tmp_path / "bihar.iso"), FAKE_IMAGES=str(images))
    assert result.returncode == 0, result.stderr
    assert_staged_payload(stage, "bihar", digest)


def test_build_stops_on_a_dangling_payload(build, payloads, tmp_path):
    root, _ = payloads
    shutil.rmtree(root / "bihar")
    (root / "bihar").symlink_to("gone")
    result, stage = build("--payloads", str(root), "bihar", str(tmp_path / "bihar.iso"))
    assert result.returncode != 0
    assert not stage.exists()
    assert not (tmp_path / "bihar.iso").exists()


# --- the server-installer recipe that CI acceptance calls ----------------------

@pytest.mark.parametrize("ref", ["ghcr.io/hanthor/home-k8s-bihar:testing", "registry.example/bihar:next"])
def test_build_tracks_the_given_target_ref(build, payloads, tmp_path, ref):
    result, stage = build("--target-ref", ref, "--payloads", str(payloads[0]), "bihar",
                          str(tmp_path / "bihar.iso"))
    assert result.returncode == 0, result.stderr
    assert json.loads((stage / "bihar" / "media-input.json").read_text())["targetImgref"] == ref
    choice, = json.loads((tmp_path / "bihar.iso.provenance.json").read_text())["choices"]
    assert choice["targetImgref"] == ref


@pytest.mark.parametrize("ref, profile", [("", "bihar"), ("ghcr.io/hanthor/x:testing", "all")])
def test_unusable_target_ref_is_refused(no_privilege_env, payloads, ref, profile):
    result = subprocess.run(
        ["bash", str(SCRIPT), "--dry-run", "--target-ref", ref, "--payloads", str(payloads[0]), profile],
        env=no_privilege_env, capture_output=True, text=True)
    assert result.returncode == 2
    assert "--target-ref" in result.stderr


@pytest.mark.skipif(shutil.which("just") is None, reason="just not installed")
@pytest.mark.parametrize("recipe, script, expected", [
    ("server-installer", "build-tacklebox-installer.sh",
     ["--target-ref", "registry.example/a b:testing", "bihar", "out dir/bihar.iso", "testing"]),
    ("server-installer-legacy", "build-installer.sh",
     ["bihar", "registry.example/a b:testing", "out dir/bihar.iso", "testing"]),
])
def test_installer_recipes(tmp_path, recipe, script, expected):
    shutil.copy(REPO / "Justfile", tmp_path / "Justfile")
    (tmp_path / "server-images").mkdir()
    shutil.copytree(REPO / "scripts", tmp_path / "scripts")  # the Justfile's variables run these
    shutil.copy(REPO / "inventory.yml", tmp_path / "inventory.yml")
    write_stub(tmp_path / "server-images", script, "printf '%s\\n' \"$@\"\n")
    result = subprocess.run(
        ["just", "-f", str(tmp_path / "Justfile"), recipe, "bihar",
         "registry.example/a b:testing", "out dir/bihar.iso"],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == expected


# --- root-storage cleanup ------------------------------------------------------

@pytest.mark.parametrize("fail", ["", "1"])
def test_build_removes_only_the_root_images_it_created(build, payloads, tmp_path, fail):
    store = tmp_path / "root-images"
    unrelated = ["localhost/tbox-live-custom:older", "ghcr.io/tuna-os/other:latest"]
    store.write_text("".join(f"{ref}\n" for ref in unrelated))
    result, _ = build("--payloads", str(payloads[0]), "bihar", str(tmp_path / "bihar.iso"),
                      FAIL_BUILD=fail)
    assert (result.returncode != 0) is bool(fail), result.stderr
    assert store.read_text().splitlines() == unrelated


# --- publication is refused while the release provenance names another builder ---

def dispatch_event(tmp_path, publish):
    path = tmp_path / "event.json"
    path.write_text(json.dumps({"inputs": {"publish": publish, "version": "20261225"}}))
    return {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_PATH": str(path)}


@pytest.mark.parametrize("publish", ["true", True])
def test_publish_dispatch_is_refused_before_building(build, payloads, tmp_path, publish):
    result, stage = build("--payloads", str(payloads[0]), "bihar", str(tmp_path / "bihar.iso"),
                          **dispatch_event(tmp_path, publish))
    assert result.returncode != 0
    assert "::error::" in result.stderr and "provenance.json" in result.stderr
    assert not stage.exists()
    assert not (tmp_path / "bihar.iso").exists()


@pytest.mark.parametrize("publish", ["false", False])
def test_dispatch_without_publication_still_builds(build, payloads, tmp_path, publish):
    result, _ = build("--payloads", str(payloads[0]), "bihar", str(tmp_path / "bihar.iso"),
                      **dispatch_event(tmp_path, publish))
    assert result.returncode == 0, result.stderr


# --- customize-live.sh refuses a payload it cannot embed -----------------------

def remove_index(layout):
    (layout / "index.json").unlink()


@pytest.mark.parametrize("damage", [
    None, link_directory, link_blobs, link_blob_directory, link_metadata, remove_index])
def test_customize_refuses_a_payload_it_cannot_embed(stub_env, tmp_path, damage):
    bindir, env = stub_env
    # These would change the machine running the tests: stop at the first one.
    for name in ("install", "cp", "rm", "systemctl", "userdel"):
        write_stub(bindir, name, "exit 99\n")
    stage = tmp_path / "stage"
    make_layout(stage, "bihar")
    (stage / "bihar").rename(stage / "payload")
    script = stage / "customize-live.sh"
    shutil.copy(CUSTOMIZE, script)
    (stage / "inputs.sha256").write_text(
        f"{hashlib.sha256(script.read_bytes()).hexdigest()}  ./customize-live.sh\n")
    if damage:
        damage(stage / "payload")
    result = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
    if damage:
        assert result.returncode == 1, result.stderr
        assert "payload" in result.stderr
    else:
        assert result.returncode == 99, result.stderr
