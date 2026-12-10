"""Unit tests for roles/pi/files/skills/tunaos-build-sim/scripts/sim-run.sh.

The script resolves a distro preset and ENV overrides into a `podman run`
command line. `podman` is replaced by a stub on PATH that records its argv one
word per line, so no container is started. SIM_RUN_TMPDIR points into tmp_path,
so the real scratch directory is never created.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SIM_RUN = REPO / "roles/pi/files/skills/tunaos-build-sim/scripts/sim-run.sh"


@pytest.fixture
def run(stub_env, tmp_path):
    bindir, env = stub_env
    repo = tmp_path / "ctx"
    (repo / "build_scripts").mkdir(parents=True)
    (repo / "build_scripts/90-image-info.sh").write_text("true\n")
    scratch = tmp_path / "scratch"
    env["SIM_RUN_TMPDIR"] = str(scratch)
    log = tmp_path / "podman.argv"
    write_stub(bindir, "podman", f'printf "%s\\n" "$@" > "{log}"\n')

    def go(*args, script="build_scripts/90-image-info.sh", repo_root=repo):
        proc = subprocess.run(
            [str(SIM_RUN), str(repo_root), script, *args],
            env=env, capture_output=True, text=True,
        )
        argv = log.read_text().splitlines() if log.exists() else None
        return proc, argv

    go.repo = repo
    go.scratch = scratch
    return go


def env_pairs(argv):
    """The KEY=VAL values passed with -e."""
    return {a.split("=", 1)[0]: a.split("=", 1)[1]
            for i, a in enumerate(argv) if i and argv[i - 1] == "-e" and "=" in a}


def test_default_base_is_arch_preset(run):
    proc, argv = run()
    assert proc.returncode == 0, proc.stderr
    assert argv[:2] == ["run", "--rm"]
    assert "docker.io/archlinux/archlinux:latest" in argv
    e = env_pairs(argv)
    assert e["BASE_IMAGE"] == "docker.io/archlinux/archlinux:latest"
    assert e["IMAGE_NAME"] == "marlin"
    assert e["IMAGE_NAME_VARIANT"] == "marlin"
    assert e["IMAGE_VENDOR"] == "tuna-os"
    assert e["IMAGE_REGISTRY"] == "ghcr.io"
    assert e["DESKTOP_FLAVOR"] == "gnome"
    assert e["ENABLE_SSHD"] == "1"
    assert e["SHA_HEAD_SHORT"] == "simtest"
    assert "base=arch" in proc.stderr


def test_mounts_repo_and_scratch_and_runs_script_in_container(run):
    proc, argv = run()
    assert f"{run.repo}:/run/context:z" in argv
    assert f"{run.scratch}:/scratch:z" in argv
    assert "TMPDIR=/scratch" in argv
    assert argv[-2:] == ["bash", "/run/context/build_scripts/90-image-info.sh"]


def test_creates_scratch_directory(run):
    assert not run.scratch.exists()
    run()
    assert run.scratch.is_dir()


@pytest.mark.parametrize("base,ct_image,base_image,name", [
    ("el10", "quay.io/centos-bootc/centos-bootc:stream10",
     "quay.io/almalinuxorg/almalinux-bootc:10", "skipjack"),
    ("ubuntu", "docker.io/library/ubuntu:resolute",
     "docker.io/library/ubuntu:resolute", "grouper"),
    ("debian", "docker.io/library/debian:trixie",
     "docker.io/library/debian:trixie", "flounder"),
    ("opensuse", "registry.opensuse.org/opensuse/tumbleweed:latest",
     "registry.opensuse.org/opensuse/tumbleweed:latest", "sailfin"),
    ("gentoo", "docker.io/gentoo/stage3:latest",
     "docker.io/gentoo/stage3:latest", "guppy"),
])
def test_base_presets(run, base, ct_image, base_image, name):
    proc, argv = run("--base", base)
    assert proc.returncode == 0, proc.stderr
    assert ct_image in argv
    e = env_pairs(argv)
    assert e["BASE_IMAGE"] == base_image
    assert e["IMAGE_NAME"] == name


def test_el10_runs_a_different_image_than_it_reports_as_base(run):
    # The container used to run the script and BASE_IMAGE are separate
    # preset fields; el10 is the preset where they differ.
    _, argv = run("--base", "el10")
    assert "quay.io/centos-bootc/centos-bootc:stream10" in argv
    assert env_pairs(argv)["BASE_IMAGE"] == "quay.io/almalinuxorg/almalinux-bootc:10"


def test_image_override_changes_container_but_not_base_image(run):
    proc, argv = run("--image", "example.invalid/custom:1")
    assert proc.returncode == 0, proc.stderr
    assert argv[-3] == "example.invalid/custom:1", "the container image is the arg before `bash <script>`"
    assert env_pairs(argv)["BASE_IMAGE"] == "docker.io/archlinux/archlinux:latest"
    assert "image=example.invalid/custom:1" in proc.stderr


def test_base_and_image_flags_combine_in_either_order(run):
    _, argv = run("--image", "example.invalid/x:2", "--base", "debian")
    assert "example.invalid/x:2" in argv
    assert env_pairs(argv)["IMAGE_NAME"] == "flounder"


def test_extra_env_overrides_defaults_and_adds_new_keys(run):
    proc, argv = run("--base", "ubuntu", "DESKTOP_FLAVOR=kde", "ENABLE_SSHD=0", "FOO=a=b")
    assert proc.returncode == 0, proc.stderr
    e = env_pairs(argv)
    assert e["DESKTOP_FLAVOR"] == "kde"
    assert e["ENABLE_SSHD"] == "0"
    assert e["FOO"] == "a=b", "only the first = splits key from value"
    assert e["IMAGE_NAME"] == "grouper"


def test_extra_env_can_override_preset_derived_values(run):
    _, argv = run("IMAGE_NAME=custom")
    assert env_pairs(argv)["IMAGE_NAME"] == "custom"


def test_unknown_base_is_rejected_before_podman(run):
    proc, argv = run("--base", "plan9")
    assert proc.returncode == 1
    assert "unknown --base 'plan9'" in proc.stderr
    assert argv is None


def test_missing_script_is_rejected_before_podman(run):
    proc, argv = run(script="build_scripts/nope.sh")
    assert proc.returncode == 1
    assert "build_scripts/nope.sh not found" in proc.stderr
    assert argv is None


@pytest.mark.parametrize("flag", ["--base", "--image"])
def test_flag_without_value_fails(run, flag):
    proc, argv = run(flag)
    assert proc.returncode != 0
    assert f"{flag} needs a value" in proc.stderr
    assert argv is None


def test_missing_arguments_print_usage(stub_env):
    _, env = stub_env
    proc = subprocess.run([str(SIM_RUN)], env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "usage: sim-run" in proc.stderr
    proc = subprocess.run([str(SIM_RUN), "/tmp"], env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "usage: sim-run" in proc.stderr
