"""talos-k8s/hive/kiro/wire-kiro-key.sh: Secret apply, env wiring and idempotence,
with bw, kubectl and scripts/bw-resolve.sh stubbed. jq and shred are real."""
import json
import os
import shutil
import stat
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = "talos-k8s/hive/kiro/wire-kiro-key.sh"

# `bw get notes kiro-api-key` prints $STUB_KEY. Every other bw call fails loudly.
BW_STUB = r'''
echo "bw $*" >> "$STUB_LOG"
[ "$1 $2 $3" = "get notes kiro-api-key" ] || exit 99
printf '%s' "${STUB_KEY-}"
'''

# kubectl logs its argv (one line per call) and answers `get deploy hive -o json`
# from $STUB_DEPLOY. On `create secret` it snapshots the --from-env-file file
# (content + mode) because the script shreds it on exit; the dry-run YAML it
# prints is piped into `apply -f -`, whose stdin is logged too.
KUBECTL_STUB = r'''
echo "kubectl $*" >> "$STUB_LOG"
case "$*" in
  *"get deploy hive -o json"*) cat "$STUB_DEPLOY" ;;
  *"create secret"*)
    for a in "$@"; do
      case "$a" in --from-env-file=*)
        f="${a#--from-env-file=}"
        cp "$f" "$STUB_SNAP"
        stat -c %a "$f" > "$STUB_SNAP.mode"
        echo "$f" > "$STUB_SNAP.path" ;;
      esac
    done
    echo "kind: Secret" ;;
  *"apply -f -"*) echo "APPLIED $(cat)" >> "$STUB_LOG" ;;
  *"patch deploy hive"*) ;;
  *"rollout status"*) ;;
  *) exit 99 ;;
esac
'''


def deploy(containers):
    return json.dumps({"spec": {"template": {"spec": {"containers": containers}}}})


@pytest.fixture
def wire(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "bw", BW_STUB)
    write_stub(bindir, "kubectl", KUBECTL_STUB)

    # The script resolves its repo with `git rev-parse --show-toplevel` and calls
    # $repo/scripts/bw-resolve.sh, so run a copy inside a throwaway git repo.
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "talos-k8s/hive/kiro").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    target = repo / SCRIPT
    shutil.copy(REPO / SCRIPT, target)
    resolve = repo / "scripts" / "bw-resolve.sh"
    resolve.write_text("#!/usr/bin/env bash\necho \"resolve $*\" >> \"$STUB_LOG\"\n")
    resolve.chmod(resolve.stat().st_mode | stat.S_IXUSR)

    log = tmp_path / "calls.log"
    log.touch()
    dep = tmp_path / "deploy.json"
    dep.write_text(deploy([{"name": "hive", "env": []}]))
    env.update(STUB_LOG=str(log), STUB_SNAP=str(tmp_path / "snap"),
               STUB_DEPLOY=str(dep), STUB_KEY="s3cret-kiro-key")
    # A stray inherited KUBECONFIG would be kept by `: ${KUBECONFIG:=...}`.
    env.pop("KUBECONFIG", None)

    class Ctx:
        pass

    c = Ctx()
    c.env, c.log, c.dep, c.tmp = env, log, dep, tmp_path
    c.snap = tmp_path / "snap"

    def run(*args):
        return subprocess.run(["bash", str(target), *args], env=env,
                              capture_output=True, text=True, timeout=30)

    def calls(prefix):
        return [ln for ln in log.read_text().splitlines() if ln.startswith(prefix)]

    c.run, c.calls = run, calls
    return c


def test_requires_a_namespace(wire):
    r = wire.run()
    assert r.returncode != 0
    assert "usage:" in r.stderr
    assert wire.log.read_text() == ""


def test_empty_bitwarden_note_aborts_before_touching_the_cluster(wire):
    wire.env["STUB_KEY"] = " \n\t "
    r = wire.run("hive")
    assert r.returncode == 1
    assert "kiro-api-key is empty" in r.stderr
    assert wire.calls("kubectl") == []


def test_secret_is_applied_from_a_private_env_file_not_argv(wire):
    r = wire.run("hive")
    assert r.returncode == 0, r.stderr
    assert "hive: secret kiro-api applied" in r.stdout
    # The key reaches kubectl only through the env file.
    assert wire.snap.read_text() == "KIRO_API_KEY=s3cret-kiro-key\n"
    assert (wire.tmp / "snap.mode").read_text().strip() == "600"
    assert "s3cret-kiro-key" not in wire.log.read_text()
    assert "s3cret-kiro-key" not in r.stdout + r.stderr
    create = wire.calls("kubectl -n hive create secret generic kiro-api")
    assert len(create) == 1 and "--dry-run=client -o yaml" in create[0]
    assert wire.calls("APPLIED kind: Secret")


def test_env_file_is_in_dev_shm_and_removed_on_exit(wire):
    wire.run("hive")
    path = (wire.tmp / "snap.path").read_text().strip()
    assert path.startswith("/dev/shm/kiro.")
    assert not os.path.exists(path)


def test_key_whitespace_is_stripped(wire):
    wire.env["STUB_KEY"] = "  abc def\n"
    wire.run("hive")
    assert wire.snap.read_text() == "KIRO_API_KEY=abcdef\n"


def test_namespace_is_passed_to_every_kubectl_call(wire):
    wire.run("hive-reef")
    calls = wire.calls("kubectl")
    assert calls and all(c.startswith("kubectl -n hive-reef ") for c in calls)


def test_default_kubeconfig_is_the_aws_migration_one(wire, tmp_path):
    # kubectl stub cannot see the env it inherited in its log, so ask for it.
    write_stub(tmp_path / "bin", "kubectl",
               'echo "KUBECONFIG=$KUBECONFIG" >> "$STUB_LOG"\n' + KUBECTL_STUB)
    wire.run("hive")
    home = wire.env["HOME"]
    assert wire.calls("KUBECONFIG=")[0] == f"KUBECONFIG={home}/.kube/config-aws-migration"


def test_explicit_kubeconfig_is_kept(wire, tmp_path):
    write_stub(tmp_path / "bin", "kubectl",
               'echo "KUBECONFIG=$KUBECONFIG" >> "$STUB_LOG"\n' + KUBECTL_STUB)
    wire.env["KUBECONFIG"] = "/tmp/other-config"
    wire.run("hive")
    assert wire.calls("KUBECONFIG=")[0] == "KUBECONFIG=/tmp/other-config"


def test_missing_hive_container_is_an_error_and_nothing_is_patched(wire):
    wire.dep.write_text(deploy([{"name": "sidecar", "env": []}]))
    r = wire.run("hive")
    assert r.returncode == 1
    assert "no container 'hive' in hive/hive" in r.stderr
    assert wire.calls("kubectl -n hive patch") == []


def test_env_already_wired_skips_patch_and_restart(wire):
    wire.dep.write_text(deploy([{"name": "hive", "env": [
        {"name": "OTHER", "value": "1"}, {"name": "KIRO_API_KEY"}]}]))
    r = wire.run("hive")
    assert r.returncode == 0
    assert "env KIRO_API_KEY already wired — no restart" in r.stdout
    assert wire.calls("kubectl -n hive patch") == []
    assert wire.calls("kubectl -n hive rollout") == []
    # The Secret is still refreshed so a rotated key lands without a restart.
    assert wire.calls("kubectl -n hive create secret")


def test_patch_targets_the_hive_container_index_and_waits_for_rollout(wire):
    wire.dep.write_text(deploy([
        {"name": "sidecar", "env": []},
        {"name": "hive", "env": [{"name": "OTHER", "value": "1"}]}]))
    r = wire.run("hive")
    assert r.returncode == 0, r.stderr
    assert "env wired — pod restarting (Recreate)" in r.stdout
    (patch,) = wire.calls("kubectl -n hive patch deploy hive --type json -p ")
    ops = json.loads(patch.split("-p ", 1)[1])
    assert ops == [{
        "op": "add",
        "path": "/spec/template/spec/containers/1/env/-",
        "value": {"name": "KIRO_API_KEY", "valueFrom": {"secretKeyRef": {
            "name": "kiro-api", "key": "KIRO_API_KEY", "optional": True}}},
    }]
    calls = wire.calls("kubectl")
    assert calls[-1] == "kubectl -n hive rollout status deploy/hive --timeout=600s"
    assert calls[-2].startswith("kubectl -n hive patch deploy hive")
