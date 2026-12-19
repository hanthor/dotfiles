"""scripts/bw-seed-kube.sh: seeds kubeconfig/talosconfig secure notes into
Bitwarden with bw/bw-unlock.sh stubbed. Covers path resolution, the skip for
a missing file, create-vs-edit, the unlock chain and the final sync."""
import json
import shutil
import subprocess

import pytest

from conftest import REPO, write_stub

# Every call is logged to $STUB_LOG. Bodies piped to `bw create/edit` arrive
# through `bw encode`, which compacts the JSON onto one line.
BW_STUB = r'''
echo "bw $*" >> "$STUB_LOG"
case "$1 ${2:-}" in
  "get template") echo '{"object":"item","name":null,"notes":null}' ;;
  "list items") printf '%s' "${STUB_ITEMS:-[]}" ;;
  "encode ") jq -c . ;;
  "create item") echo "CREATE $(cat)" >> "$STUB_LOG" ;;
  "edit item") echo "EDIT $3 $(cat)" >> "$STUB_LOG" ;;
  "sync ") ;;
  *) exit 99 ;;
esac
'''

UNLOCK_STUB = r'''
echo "unlock" >> "$STUB_LOG"
[ -z "${STUB_UNLOCK_FAIL:-}" ] || exit 3
echo "unlocked-session"
'''

KUBE = "apiVersion: v1\nkind: Config\nusers:\n- name: \"admin\"\n  token: 'it''s $HOME `x`'\n"
TALOS = "context: homelab\ncontexts:\n  homelab:\n    endpoints: [10.0.0.1]\n"


@pytest.fixture
def seed(stub_env, tmp_path):
    bindir, env = stub_env
    write_stub(bindir, "bw", BW_STUB)

    # Run a copy so bw-unlock.sh can be replaced by a stub.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("bw-seed-kube.sh", "bw-item.sh"):
        shutil.copy(REPO / "scripts" / name, scripts / name)
    write_stub(scripts, "bw-unlock.sh", UNLOCK_STUB)

    log = tmp_path / "calls.log"
    log.touch()
    env.pop("KUBECONFIG", None)
    env.pop("TALOSCONFIG", None)
    env.update(STUB_LOG=str(log), BW_SESSION="sess")

    class Ctx:
        pass

    c = Ctx()
    c.env, c.log, c.home, c.tmp = env, log, tmp_path / "home", tmp_path
    c.kube = tmp_path / "kubeconfig"
    c.talos = tmp_path / "talosconfig"

    def run():
        return subprocess.run(["bash", str(scripts / "bw-seed-kube.sh")], env=env,
                              capture_output=True, text=True, timeout=30)

    def calls(prefix):
        return [ln for ln in log.read_text().splitlines() if ln.startswith(prefix)]

    c.run, c.calls = run, calls
    return c


def payload(line):
    return json.loads(line.split(" ", 1)[1])


def use_files(seed):
    seed.kube.write_text(KUBE)
    seed.talos.write_text(TALOS)
    seed.env.update(KUBECONFIG=str(seed.kube), TALOSCONFIG=str(seed.talos))


def test_creates_both_secure_notes_with_file_contents(seed):
    use_files(seed)
    r = seed.run()
    assert r.returncode == 0, r.stderr

    items = {payload(c)["name"]: payload(c) for c in seed.calls("CREATE")}
    assert set(items) == {"kubeconfig", "talosconfig"}
    # notes are the file verbatim, quotes/newlines/$ intact; secure-note shape
    assert items["kubeconfig"]["notes"] == KUBE.rstrip("\n")
    assert items["talosconfig"]["notes"] == TALOS.rstrip("\n")
    for item in items.values():
        assert item["type"] == 2
        assert item["secureNote"] == {"type": 0}
        assert item["login"] is None
    assert seed.calls("EDIT") == []
    assert "Done." in r.stdout and "just apply-tags kube" in r.stdout


def test_existing_item_is_edited_in_place_not_duplicated(seed):
    use_files(seed)
    seed.env["STUB_ITEMS"] = json.dumps([
        {"id": "kube-id", "name": "kubeconfig", "type": 2},
        {"id": "other-id", "name": "kubeconfig-old", "type": 2},
    ])
    r = seed.run()
    assert r.returncode == 0, r.stderr

    (edit,) = seed.calls("EDIT")
    assert edit.startswith("EDIT kube-id ")
    assert payload(" ".join(edit.split(" ")[1:]))["notes"] == KUBE.rstrip("\n")
    # only talosconfig had no match, so only it is created
    (create,) = seed.calls("CREATE")
    assert payload(create)["name"] == "talosconfig"


def test_missing_file_is_skipped_and_others_still_seeded(seed):
    seed.talos.write_text(TALOS)
    seed.env.update(KUBECONFIG=str(seed.tmp / "nope"), TALOSCONFIG=str(seed.talos))
    r = seed.run()
    assert r.returncode == 0, r.stderr
    assert f"skip kubeconfig — {seed.tmp / 'nope'} does not exist" in r.stdout
    (create,) = seed.calls("CREATE")
    assert payload(create)["name"] == "talosconfig"


def test_defaults_to_home_kube_and_talos_paths(seed):
    (seed.home / ".kube").mkdir()
    (seed.home / ".talos").mkdir()
    (seed.home / ".kube" / "config").write_text(KUBE)
    (seed.home / ".talos" / "config").write_text(TALOS)
    r = seed.run()
    assert r.returncode == 0, r.stderr
    notes = {payload(c)["name"]: payload(c)["notes"] for c in seed.calls("CREATE")}
    assert notes == {"kubeconfig": KUBE.rstrip("\n"), "talosconfig": TALOS.rstrip("\n")}


def test_nothing_to_seed_still_syncs_and_creates_nothing(seed):
    r = seed.run()  # HOME is empty, no env overrides
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("does not exist") == 2
    assert seed.calls("CREATE") == [] and seed.calls("EDIT") == []
    assert seed.calls("bw sync")


def test_sync_runs_after_the_last_upsert(seed):
    use_files(seed)
    assert seed.run().returncode == 0
    lines = seed.log.read_text().splitlines()
    assert lines[-1] == "bw sync"
    assert max(i for i, ln in enumerate(lines) if ln.startswith("CREATE")) < len(lines) - 1


def test_session_in_env_skips_unlock(seed):
    use_files(seed)
    assert seed.run().returncode == 0
    assert seed.calls("unlock") == []


def test_unlocks_when_no_session_and_exports_it(seed):
    use_files(seed)
    seed.env.pop("BW_SESSION")
    # bw prints the session it was given, so the export can be observed
    write_stub(seed.tmp / "bin", "bw", BW_STUB.replace(
        'echo "bw $*" >> "$STUB_LOG"', 'echo "bw[$BW_SESSION] $*" >> "$STUB_LOG"'))
    r = seed.run()
    assert r.returncode == 0, r.stderr
    assert seed.calls("unlock") == ["unlock"]
    assert seed.calls("bw[unlocked-session] sync")


def test_failed_unlock_aborts_before_touching_bitwarden(seed):
    use_files(seed)
    seed.env.pop("BW_SESSION")
    seed.env["STUB_UNLOCK_FAIL"] = "1"
    r = seed.run()
    assert r.returncode == 3
    assert seed.calls("bw") == []
    assert "Done." not in r.stdout
