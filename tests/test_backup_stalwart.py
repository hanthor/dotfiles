"""scripts/backup-stalwart.sh against stubbed kubectl, age and curl.

The kubectl stub keeps the Deployment's replica count in a file and refuses to
export while the server is up, as RocksDB's lock does. An export that was cut off
holds the lock ("exporting") until its pod is deleted.
"""
import hashlib
import json
import os
import signal
import subprocess
import time

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts/backup-stalwart.sh"
UPLOAD = "https://objects.example/p/SECRET-PAR/o/"
WEBHOOK = "https://discord.example/api/webhooks/1/SECRET-HOOK"
DEPLOYMENT = {
    "spec": {
        "replicas": 1,
        "selector": {"matchLabels": {"app": "stalwart"}},
        "template": {"spec": {
            "securityContext": {"runAsUser": 2000, "fsGroup": 2000},
            "tolerations": [{"key": "tuna-os/slow-link", "value": "true",
                             "effect": "NoSchedule"}],
            "containers": [{
                "name": "stalwart",
                "image": "docker.io/stalwartlabs/stalwart:v1.3.1",
                "env": [{"name": "STALWART_HOSTNAME", "value": "id.example"}],
                "readinessProbe": {"httpGet": {"path": "/", "port": 8080}},
                "volumeMounts": [
                    {"name": "config", "mountPath": "/etc/stalwart"},
                    {"name": "data", "mountPath": "/var/lib/stalwart"}],
            }],
            "volumes": [
                {"name": "config", "persistentVolumeClaim": {"claimName": "stalwart-config"}},
                {"name": "data", "persistentVolumeClaim": {"claimName": "stalwart-data"}}],
        }},
    },
}
PAYLOAD = b"tar bytes"

KUBECTL = r"""
echo "$*" >> "$S/kubectl.log"
shift 2  # -n NAMESPACE
case "$*" in
  "get --raw /readyz")
    # "api-down" holds how many calls still fail.
    left=$(cat "$S/api-down" 2>/dev/null || echo 0)
    if [ "$left" -gt 0 ]; then echo $((left - 1)) > "$S/api-down"; exit 1; fi ;;
  "get deployment stalwart -o json")
    jq --argjson r "$(cat "$S/replicas")" '.spec.replicas = $r' "$S/deployment.json" ;;
  "scale deployment/stalwart --replicas="*)
    n=${3#--replicas=}
    if [ "$n" != 0 ] && [ -e "$S/scale-up-fails" ]; then exit 1; fi
    if [ "$n" != 0 ] && [ -e "$S/exporting" ]; then touch "$S/started-while-locked"; fi
    echo "$n" > "$S/replicas" ;;
  "create -f -") cat > "$S/pod.json" ;;
  *" --export "*)
    [ "$(cat "$S/replicas")" = 0 ] || { echo "store is locked" >&2; exit 1; }
    touch "$S/exporting"
    [ ! -e "$S/export-hangs" ] || exec sleep 30
    [ ! -e "$S/export-fails" ] || exit 1
    rm "$S/exporting" ;;
  "delete pod stalwart-backup "*)
    # Only a pod that exists can fail to go; "delete-fails" holds how many times.
    if [ -e "$S/pod.json" ]; then
      left=$(cat "$S/delete-fails" 2>/dev/null || echo 0)
      if [ "$left" -gt 0 ]; then echo $((left - 1)) > "$S/delete-fails"; exit 1; fi
      rm -f "$S/exporting"
    fi ;;
  *" sha256sum "*) echo "$(cat "$S/sha")  /backup/stalwart.tar" ;;
  *" cat "*) cat "$S/payload" ;;
esac
"""
AGE = r"""
echo "$*" >> "$S/age.log"
while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift 2 ;; -r) shift 2 ;; *) in=$1; shift ;; esac; done
{ echo "age-encryption.org/v1"; cat "$in"; } > "$out"
"""
# URLs must come through `-K -` on stdin, never argv: argv is world-readable.
CURL = r"""
config=$(cat)
echo "$*" >> "$S/curl.argv"
case "$config" in
  *discord*)
    while [ $# -gt 0 ]; do [ "$1" != --data ] || echo "$2" >> "$S/discord.log"; shift; done ;;
  *)
    echo "$config" >> "$S/upload.log"
    [ ! -e "$S/upload-fails" ] || exit 22 ;;
esac
"""


class Box:
    def __init__(self, state, backups, env):
        self.state, self.backups, self.env = state, backups, env

    def flag(self, name):
        (self.state / name).touch()

    def read(self, name):
        p = self.state / name
        return p.read_text() if p.exists() else ""

    def run(self, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def old(self, n=8):
        names = [f"stalwart-202612{day:02}T033000Z.tar.age" for day in range(1, n + 1)]
        for name in names:
            (self.backups / name).write_text("old")
        return names

    def names(self):
        return sorted(p.name for p in self.backups.glob("stalwart-*"))

    def alerts(self):
        return [json.loads(line)["content"] for line in self.read("discord.log").splitlines()]


@pytest.fixture
def box(stub_env, tmp_path):
    bindir, env = stub_env
    state, backups, tmp = (tmp_path / d for d in ("state", "backups", "tmp"))
    for d in (state, backups, tmp):
        d.mkdir()
    write_stub(bindir, "kubectl", KUBECTL)
    write_stub(bindir, "age", AGE)
    write_stub(bindir, "curl", CURL)
    write_stub(bindir, "sleep", 'case "$1" in 30) exec /bin/sleep 30 ;; esac\n')
    (state / "deployment.json").write_text(json.dumps(DEPLOYMENT))
    (state / "replicas").write_text("1")
    (state / "payload").write_bytes(PAYLOAD)
    (state / "sha").write_text(hashlib.sha256(PAYLOAD).hexdigest())
    env.update(S=str(state), TMPDIR=str(tmp),
               STALWART_BACKUP_DIR=str(backups),
               STALWART_BACKUP_AGE_RECIPIENT="age1test",
               STALWART_BACKUP_UPLOAD_URL=UPLOAD,
               DISCORD_WEBHOOK_URL=WEBHOOK)
    return Box(state, backups, env)


def assert_server_restored(box):
    assert box.read("replicas").strip() == "1"
    log = box.read("kubectl.log")
    assert log.rindex("delete pod stalwart-backup") > log.index("create -f -"), "pod left behind"
    assert not (box.state / "started-while-locked").exists()
    assert not list((box.state.parent / "tmp").iterdir()), "plaintext left behind"


def test_success_encrypts_uploads_and_prunes(box):
    old = box.old()
    r = box.run()
    assert r.returncode == 0, r.stderr
    assert_server_restored(box)
    names = box.names()
    new = names[-1]
    assert len(names) == 7 and names[:-1] == old[2:]
    assert (box.backups / new).read_bytes() == b"age-encryption.org/v1\n" + PAYLOAD
    assert f'url = "{UPLOAD}{new}"' in box.read("upload.log")
    assert "-r age1test" in box.read("age.log")
    assert box.alerts() == []
    assert "SECRET" not in box.read("curl.argv") + r.stdout + r.stderr


def test_server_is_back_before_the_archive_is_copied(box):
    assert box.run().returncode == 0
    log = box.read("kubectl.log")
    assert (log.index("--replicas=0") < log.index("--export")
            < log.index("--replicas=1") < log.index(" cat "))


def test_export_pod_copies_the_server_spec(box):
    assert box.run().returncode == 0
    pod = json.loads(box.read("pod.json"))
    server = DEPLOYMENT["spec"]["template"]["spec"]
    assert pod["spec"]["tolerations"] == server["tolerations"]
    assert pod["spec"]["securityContext"] == server["securityContext"]
    # Must not match the Service's selector, or sign-ins would be routed to it.
    assert pod["metadata"]["labels"]["app"] != "stalwart"
    c, = pod["spec"]["containers"]
    assert c["image"] == server["containers"][0]["image"]
    assert c["env"] == server["containers"][0]["env"]
    assert "readinessProbe" not in c
    assert {m["mountPath"] for m in c["volumeMounts"]} == {
        "/etc/stalwart", "/var/lib/stalwart", "/backup"}


def test_export_failure_restores_server_and_prunes_nothing(box):
    old = box.old()
    box.flag("export-fails")
    r = box.run()
    assert r.returncode != 0
    assert_server_restored(box)
    assert box.names() == old
    assert box.read("upload.log") == ""
    alert, = box.alerts()
    assert "exporting" in alert and "lock" not in alert


def terminate_during_export(box):
    box.flag("export-hangs")
    p = subprocess.Popen(["bash", str(SCRIPT)], env=box.env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 20
    while not (box.state / "exporting").exists():
        assert time.time() < deadline and p.poll() is None
        time.sleep(0.05)
    os.kill(p.pid, signal.SIGTERM)
    assert p.wait(timeout=15) != 0


def test_termination_during_export_releases_the_lock_then_restores_server(box):
    terminate_during_export(box)
    assert_server_restored(box)
    log = box.read("kubectl.log")
    assert log.rindex("delete pod") < log.index("--replicas=1")
    alert, = box.alerts()
    assert "lock" not in alert


def test_failed_pod_deletion_still_starts_the_server_and_is_in_the_alert(box):
    (box.state / "delete-fails").write_text("9")
    terminate_during_export(box)
    assert box.read("replicas").strip() == "1"
    alert, = box.alerts()
    assert "store lock" in alert and "still scaled to zero" not in alert
    assert "kubectl -n identity delete pod stalwart-backup" in alert


def test_pod_deletion_is_tried_again_after_the_server_is_started(box):
    (box.state / "delete-fails").write_text("1")
    terminate_during_export(box)
    assert box.read("replicas").strip() == "1"
    log = box.read("kubectl.log")
    assert log.index("--replicas=1") < log.rindex("delete pod")
    assert not (box.state / "exporting").exists()
    alert, = box.alerts()
    assert "lock" not in alert


def test_alert_names_both_problems_when_nothing_can_be_undone(box):
    (box.state / "delete-fails").write_text("9")
    box.flag("scale-up-fails")
    terminate_during_export(box)
    alert, = box.alerts()
    assert "still scaled to zero" in alert
    # The lock must go first, or the scale-up command does not help.
    assert alert.index("delete pod stalwart-backup") < alert.index("--replicas=1")


def test_failed_cleanup_after_a_good_backup_is_not_an_alert(box):
    (box.state / "delete-fails").write_text("9")
    r = box.run()
    assert r.returncode == 0, r.stderr
    assert "stalwart-backup" in r.stderr and "unencrypted" in r.stderr
    assert box.alerts() == []


def test_alert_says_when_the_server_stays_down(box):
    box.flag("scale-up-fails")
    r = box.run()
    assert r.returncode != 0
    alert, = box.alerts()
    assert "still scaled to zero" in alert


def test_truncated_copy_is_not_kept(box):
    old = box.old()
    (box.state / "sha").write_text("0" * 64)
    assert box.run().returncode != 0
    assert_server_restored(box)
    assert box.names() == old
    assert len(box.alerts()) == 1


def test_upload_failure_prunes_nothing_and_is_not_a_fresh_backup(box):
    old = box.old()
    for name in old:
        os.utime(box.backups / name, (0, 0))
    box.flag("upload-fails")
    r = box.run()
    assert r.returncode != 0
    assert_server_restored(box)
    names = box.names()
    assert set(old) < set(names)
    extra, = set(names) - set(old)
    assert extra.endswith(".tar.age.not-uploaded")
    alert, = box.alerts()
    assert "uploading" in alert and "SECRET" not in alert + r.stderr
    assert box.run("--check").returncode != 0


def test_waits_for_the_cluster_api_after_a_reboot(box):
    (box.state / "api-down").write_text("3")
    r = box.run()
    assert r.returncode == 0, r.stderr
    log = box.read("kubectl.log")
    assert log.count("/readyz") == 4
    assert log.rindex("/readyz") < log.index("get deployment")
    assert box.alerts() == []


def test_api_that_never_answers_is_an_alert_and_touches_nothing(box):
    (box.state / "api-down").write_text("1000000")
    box.env["STALWART_BACKUP_API_WAIT_SECONDS"] = "1"
    r = box.run()
    assert r.returncode != 0
    log = box.read("kubectl.log")
    assert "deployment" not in log and "delete" not in log
    alert, = box.alerts()
    assert "waiting for the cluster API" in alert


def test_server_already_down_is_left_alone(box):
    (box.state / "replicas").write_text("0")
    assert box.run().returncode != 0
    assert "scale" not in box.read("kubectl.log")
    assert len(box.alerts()) == 1


@pytest.mark.parametrize("missing", ["STALWART_BACKUP_AGE_RECIPIENT", "STALWART_BACKUP_UPLOAD_URL"])
def test_missing_setting_never_touches_the_server(box, missing):
    del box.env[missing]
    r = box.run()
    assert r.returncode != 0 and missing in r.stderr
    assert box.read("kubectl.log") == ""
    assert len(box.alerts()) == 1


def test_keep_zero_is_refused(box):
    old = box.old()
    box.env["STALWART_BACKUP_KEEP"] = "0"
    assert box.run().returncode != 0
    assert box.names() == old


def backup_aged(box, hours, text="x"):
    p = box.backups / "stalwart-20261220T033000Z.tar.age"
    p.write_text(text)
    t = time.time() - hours * 3600
    os.utime(p, (t, t))


def test_check_fresh(box):
    backup_aged(box, 2)
    r = box.run("--check")
    assert r.returncode == 0, r.stderr
    assert box.alerts() == []


def test_check_stale(box):
    backup_aged(box, 27)
    r = box.run("--check")
    assert r.returncode != 0
    alert, = box.alerts()
    assert "stalwart-20261220T033000Z.tar.age" in alert and "26" in alert
    box.env["STALWART_BACKUP_MAX_AGE_HOURS"] = "48"
    assert box.run("--check").returncode == 0


@pytest.mark.parametrize("case", ["empty", "no-dir", "zero-bytes"])
def test_check_missing(box, case):
    if case == "no-dir":
        box.backups.rmdir()
    elif case == "zero-bytes":
        backup_aged(box, 1, text="")
    assert box.run("--check").returncode != 0
    alert, = box.alerts()
    assert "no Stalwart backup" in alert


def test_check_without_webhook_still_fails(box):
    del box.env["DISCORD_WEBHOOK_URL"]
    r = box.run("--check")
    assert r.returncode != 0
    assert "DISCORD_WEBHOOK_URL" in r.stderr
