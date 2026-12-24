"""frappe-life-image/build.sh must build from exact versions, not from moving branches."""

import json
import os
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

KIT = REPO / "home-k3s/bihar/frappe-life-image"


def git(cwd, *args, env=None):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True, text=True, env=env,
    ).stdout.strip()


@pytest.fixture
def kit(tmp_path, stub_env):
    """A copy of the build kit, with a local frappe_docker upstream and stubbed podman/sudo."""
    bindir, env = stub_env

    upstream = tmp_path / "upstream"
    cf = upstream / "images/layered/Containerfile"
    cf.parent.mkdir(parents=True)
    git(upstream, "init", "-q")
    git(upstream, "config", "uploadpack.allowAnySHA1InWant", "true")
    commits = []
    for n in ("pinned", "newer"):
        cf.write_text(f"# {n}\nRUN --mount=type=secret,id=apps_json true\n")
        git(upstream, "add", "-A")
        git(upstream, "commit", "-qm", n)
        commits.append(git(upstream, "rev-parse", "HEAD"))

    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        f'[url "file://{upstream}"]\n\tinsteadOf = https://github.com/frappe/frappe_docker\n'
    )
    env = {**env, "GIT_CONFIG_GLOBAL": str(gitconfig), "PODMAN_LOG": str(tmp_path / "podman.log")}

    work = tmp_path / "repo/home-k3s/bihar/frappe-life-image"
    shutil.copytree(KIT, work, ignore=shutil.ignore_patterns("frappe_docker", "src", "build.log"))
    skill = tmp_path / "repo/roles/pi/files/skills/life-hub"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("skill\n")

    write_stub(bindir, "podman", r'''
echo "$*" >> "$PODMAN_LOG"
[ "$1 $2" != "image exists" ]
''')
    write_stub(bindir, "sudo", "cat >/dev/null")

    script = work / "build.sh"
    text = script.read_text()

    def build(**pins):
        new = text
        for name, value in {"FRAPPE_DOCKER_COMMIT": commits[0], **pins}.items():
            lines = new.splitlines(keepends=True)
            hits = [i for i, line in enumerate(lines) if line.startswith(f"{name}=")]
            assert len(hits) == 1, f"{name} must be pinned once at the top of build.sh"
            lines[hits[0]] = f"{name}={value}\n"
            new = "".join(lines)
        script.write_text(new)
        log = tmp_path / "podman.log"
        log.unlink(missing_ok=True)
        subprocess.run(["bash", str(script)], check=True, env=env, capture_output=True, text=True)
        base = next(line for line in log.read_text().splitlines() if line.startswith("build --network"))
        words = base.split()
        args = dict(words[i + 1].split("=", 1) for i, w in enumerate(words) if w == "--build-arg")
        return words[words.index("-t") + 1], args

    return work, upstream, commits, build


def test_builds_from_exact_versions(kit):
    work, _, _, build = kit
    _, args = build()
    assert args["FRAPPE_BRANCH"] == "v16.68.0"
    apps = json.loads((work / "src/apps.json").read_text())
    refs = {app["url"].rsplit("/", 1)[1]: app["branch"] for app in apps}
    assert refs["erpnext"] == "v16.64.0"
    assert not [ref for ref in refs.values() if ref.startswith("version-")]


@pytest.mark.parametrize("existing", [False, True])
def test_frappe_docker_is_at_the_pinned_commit_and_patched_once(kit, existing):
    work, upstream, commits, build = kit
    if existing:  # a checkout left by the old script: upstream HEAD, already patched
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{upstream}", str(work / "frappe_docker")],
                       check=True, env=os.environ)
        cf = work / "frappe_docker/images/layered/Containerfile"
        cf.write_text("ENV pnpm_config_dangerously_allow_all_builds=true\n" + cf.read_text())
    for _ in range(2):
        build()
        assert git(work / "frappe_docker", "rev-parse", "HEAD") == commits[0]
        text = (work / "frappe_docker/images/layered/Containerfile").read_text()
        assert text.startswith("# pinned\n")
        assert text.count("ENV pnpm_config_dangerously_allow_all_builds") == 1


def test_base_image_is_rebuilt_when_a_pin_changes(kit):
    _, _, commits, build = kit
    first = build()
    assert build() == first
    for pins in ({"FRAPPE_BRANCH": "v16.69.0"}, {"FRAPPE_DOCKER_COMMIT": commits[1]}):
        tag, args = build(**{"FRAPPE_BRANCH": "v16.68.0", **pins})
        assert tag != first[0]
        assert args["CACHE_BUST"] != first[1]["CACHE_BUST"]
