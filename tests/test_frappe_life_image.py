"""frappe-life-image/build.sh must build from exact versions, not from moving branches."""

import json
import os
import re
import shutil
import subprocess
import textwrap

import pytest
import yaml
from conftest import REPO, write_stub

KIT = REPO / "home-k3s/bihar/frappe-life-image"
EXACT_TAG = re.compile(r"v\d+\.\d+\.\d+")


def pin(name):
    """The value build.sh declares for a pin; the pins are bumped by hand, so tests must not repeat them."""
    values = re.findall(rf"^{name}=(.*)$", (KIT / "build.sh").read_text(), re.MULTILINE)
    assert len(values) == 1, f"{name} must be pinned once at the top of build.sh"
    return values[0]


def next_patch(tag):
    head, patch = tag.rsplit(".", 1)
    return f"{head}.{int(patch) + 1}"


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
    write_stub(bindir, "kubectl", r'''
echo "$*" >> "$KUBECTL_LOG"
printf '%s\n' "${LIVE_VERSIONS-frappe 0.0.1}"
exit "${KUBECTL_RC:-0}"
''')
    env["KUBECTL_LOG"] = str(tmp_path / "kubectl.log")
    for name in ("LIFE_KUBE_CONTEXT", "SKIP_VERSION_CHECK"):
        env.pop(name, None)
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

    build.env = env  # tests change what the stubbed live site answers
    return work, upstream, commits, build


def test_builds_from_exact_versions(kit):
    work, _, _, build = kit
    _, args = build()
    apps = json.loads((work / "src/apps.json").read_text())
    refs = {app["url"].rsplit("/", 1)[1]: app["branch"] for app in apps}
    assert args["FRAPPE_BRANCH"] == pin("FRAPPE_BRANCH")
    assert refs["erpnext"] == pin("ERPNEXT_TAG")
    for ref in (args["FRAPPE_BRANCH"], *refs.values()):
        assert EXACT_TAG.fullmatch(ref), f"{ref} is not an exact version tag"
    assert re.fullmatch(r"[0-9a-f]{40}", pin("FRAPPE_DOCKER_COMMIT"))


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
    # build() keeps earlier edits to the script, so each case states both pins.
    current = {"FRAPPE_BRANCH": pin("FRAPPE_BRANCH"), "FRAPPE_DOCKER_COMMIT": commits[0]}
    for change in ({"FRAPPE_BRANCH": next_patch(current["FRAPPE_BRANCH"])}, {"FRAPPE_DOCKER_COMMIT": commits[1]}):
        tag, args = build(**{**current, **change})
        assert tag != first[0]
        assert args["CACHE_BUST"] != first[1]["CACHE_BUST"]


def live(**versions):
    """`bench version` output; apps not named run exactly their pin."""
    pins = dict(re.findall(r'frappe/(\w+)", "branch": "([^"]+)"', (KIT / "build.sh").read_text()))
    pins |= {"frappe": pin("FRAPPE_BRANCH"), "erpnext": pin("ERPNEXT_TAG")}
    pins |= {"life_hub": "999.0.0"} | versions
    return "\n".join(f"{app} {v.removeprefix('v')} version-16 (abc1234)" for app, v in pins.items())


@pytest.mark.parametrize("versions", [{}, {"frappe": "v1.0.0", "erpnext": "v16.9.0", "wiki": "v3.6.9"}])
def test_builds_when_no_pin_is_older_than_the_live_site(kit, tmp_path, versions):
    *_, build = kit
    build.env["LIVE_VERSIONS"] = live(**versions)
    build()
    assert (tmp_path / "kubectl.log").read_text() == (
        "--context karnataka-k3s -n life exec deploy/frappe -c backend -- bench version\n"
    )


def test_live_site_context_can_be_overridden(kit, tmp_path):
    *_, build = kit
    build.env["LIFE_KUBE_CONTEXT"] = "other"
    build()
    assert (tmp_path / "kubectl.log").read_text().startswith("--context other ")


def assert_stops_before_building(build, tmp_path, *messages):
    with pytest.raises(subprocess.CalledProcessError) as error:
        build()
    assert not (tmp_path / "podman.log").exists()
    for message in messages:
        assert message in error.value.stderr


@pytest.mark.parametrize("app", ["frappe", "erpnext", "gameplan", "drive", "insights", "crm", "wiki"])
def test_a_pin_older_than_the_live_site_stops_the_build(kit, tmp_path, app):
    *_, build = kit
    build.env["LIVE_VERSIONS"] = live(**{app: "v99.0.0"})
    assert_stops_before_building(build, tmp_path, app, "99.0.0", "older")


def test_a_live_app_without_a_pin_stops_the_build(kit, tmp_path):
    *_, build = kit
    build.env["LIVE_VERSIONS"] = live(hrms="v16.1.0")
    assert_stops_before_building(build, tmp_path, "hrms", "16.1.0", "no pin")


@pytest.mark.parametrize("answer", [
    {"KUBECTL_RC": "1"},
    {"LIVE_VERSIONS": ""},
    {"LIVE_VERSIONS": "erpnext 0.0.1"},
    {"LIVE_VERSIONS": "frappe unknown"},
])
def test_an_unreadable_live_site_stops_the_build(kit, tmp_path, answer):
    *_, build = kit
    build.env.update(answer)
    assert_stops_before_building(build, tmp_path, "LIFE_KUBE_CONTEXT")


def test_version_check_can_be_skipped(kit, tmp_path):
    *_, build = kit
    build.env.update(SKIP_VERSION_CHECK="1", KUBECTL_RC="1")
    build()
    assert not (tmp_path / "kubectl.log").exists()


def manifests():
    """The bihar manifests that run the life image, by file name."""
    return {p.name: p.read_text() for p in KIT.parent.glob("*.yaml") if "localhost/frappe-life:" in p.read_text()}


def readme_section(title):
    return (KIT / "README.md").read_text().split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


@pytest.mark.parametrize("section", ["Upgrade", "Rollback"])
def test_readme_applies_every_manifest_that_runs_the_image(section):
    commands = [line for line in readme_section(section).splitlines() if " apply -f " in line]
    for name in manifests():
        assert any(f"../{name}" in line for line in commands), f"{section} never applies {name}"


def test_rollback_restores_before_the_old_deployment_can_migrate():
    text = readme_section("Rollback")
    order = [text.index(s) for s in ("--replicas=0", "kind: Pod", "bench --site life restore", " apply -f ")]
    assert order == sorted(order)

    heredoc = re.search(r"<<EOF\n(.*?)^ *EOF$", text, re.DOTALL | re.MULTILINE).group(1)
    pod = yaml.safe_load(textwrap.dedent(heredoc))["spec"]
    assert "initContainers" not in pod
    [container] = pod["containers"]
    assert "command" not in container  # the image ENTRYPOINT links the old assets into the sites volume
    assert "migrate" not in " ".join(container["args"])
    claims = {v["persistentVolumeClaim"]["claimName"] for v in pod["volumes"]}
    assert claims == {"life-sites"}


@pytest.mark.parametrize("restore_fails", [False, True])
def test_rollback_keeps_backup_data_and_key_out_of_the_checkout(tmp_path, stub_env, restore_fails):
    """The repo is public: the decrypted backup and the age key must never land in the checkout."""
    bindir, env = stub_env
    step = readme_section("Rollback").split("\n3. ", 1)[1].split("\n4. ", 1)[0]
    script = "".join(textwrap.dedent(b) for b in re.findall(r"^ *```sh\n(.*?)^ *```$", step, re.DOTALL | re.MULTILINE))
    script = script.replace("<stamp>", "20261224")

    data = tmp_path / "data"
    data.mkdir()
    (data / "x-database.sql.gz").write_text("secret")
    subprocess.run(["tar", "cf", str(tmp_path / "archive.tar"), "-C", str(data), "."], check=True)
    checkout, private = tmp_path / "checkout", tmp_path / "private"
    checkout.mkdir()
    private.mkdir()

    write_stub(bindir, "oci", 'while [ "$1" != --file ]; do shift; done; cp "$ARCHIVE" "$2"')
    write_stub(bindir, "bw", "echo AGE-SECRET-KEY-TEST")
    write_stub(bindir, "jq", "cat")
    write_stub(bindir, "age", '[ -s "$3" ] && cat "$4"')
    write_stub(bindir, "kubectl", r'''
case " $* " in
  *" cp "*) while [ "$1" != cp ]; do shift; done; ls -A "$2" > "$COPIED" ;;
  *" exec "*) exit "$RESTORE_RC" ;;
  *" delete pod "*) touch "$DELETED" ;;
esac
''')
    env = {**env, "TMPDIR": str(private), "ARCHIVE": str(tmp_path / "archive.tar"),
           "COPIED": str(tmp_path / "copied"), "DELETED": str(tmp_path / "deleted"),
           "RESTORE_RC": str(int(restore_fails))}
    subprocess.run(["bash", "-c", script], check=False, cwd=checkout, env=env, capture_output=True, text=True)

    assert list(checkout.iterdir()) == []
    assert (tmp_path / "copied").read_text().split() == ["x-database.sql.gz"]  # no key, no archive
    # A failed restore keeps the files and the pod for a retry; a successful one removes both.
    assert bool(list(private.iterdir())) == restore_fails
    assert (tmp_path / "deleted").exists() != restore_fails
    assert all(p.stat().st_mode & 0o077 == 0 for p in private.iterdir())
