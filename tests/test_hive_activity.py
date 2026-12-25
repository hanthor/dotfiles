"""Unit tests for talos-k8s/hive/ops/scripts/hive-activity.sh.

The script snapshots fleet activity into activity.json and can publish it to
the hub-front ConfigMap. Nothing here touches a cluster: HIVE_LIB points at a
stub library (hive_kube_env / hive_open), and `kubectl`, `curl` and `sleep`
are stubs on PATH driven by fixture files in a tmp dir.
"""
import json
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "talos-k8s/hive/ops/scripts/hive-activity.sh"

STUB_LIB = """
hive_kube_env() { :; }
hive_open() {  # <ns>: fixture status-<ns>.json present => readable spoke
  [ -f "$FIX/status-$1.json" ] || return 1
  POD="pod-$1"
  STATUS_JSON=$(cat "$FIX/status-$1.json")
}
"""

STATUS = {
    "hiveId": "school-1",
    "acmmLevel": 4,
    "governorMode": "NORMAL",
    "agents": [{"name": "quality", "cli": "claude", "model": "m1", "paused": False,
                "busy": True, "state": "working", "extra": "dropped"}],
}


def repo_row(repo, **counts):
    row = {"repo": repo, "agents": []}
    for k in ("issues", "prs", "comments", "merges", "reviews"):
        row[k] = {"count": counts.get(k, 0)}
    return row


@pytest.fixture
def env(stub_env, tmp_path):
    bindir, e = stub_env
    fix = tmp_path / "fix"
    fix.mkdir()
    (fix / "lib.sh").write_text(STUB_LIB)
    e.update(FIX=str(fix), HIVE_LIB=str(fix / "lib.sh"),
             HIVE_ACTIVITY_STATE=str(tmp_path / "state"))
    write_stub(bindir, "sleep", "exit 0\n")
    # curl: serve registry.json, else fail like `curl --fail` would.
    write_stub(bindir, "curl", '''
echo "$@" >> "$FIX/curl.log"
[ -f "$FIX/registry.json" ] && cat "$FIX/registry.json" || exit 22
''')
    # kubectl: exec -> beads-<ns>.json; get -> configmap.json; replace -> capture stdin.
    write_stub(bindir, "kubectl", '''
case "$1" in
  exec) ns="$3"; [ -f "$FIX/beads-$ns.json" ] && cat "$FIX/beads-$ns.json" || echo '[]' ;;
  get) cat "$FIX/configmap.json" ;;
  replace) cat > "$FIX/replaced.json"; echo x >> "$FIX/replace.count"; [ -f "$FIX/replace-fails" ] && exit 1; exit 0 ;;
esac
''')
    return bindir, e, fix


def run(env_pair, *args):
    _, e, _ = env_pair
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True,
                          text=True, timeout=60, env=e)


def put(fix, name, data):
    (fix / name).write_text(data if isinstance(data, str) else json.dumps(data))


def test_rejects_unknown_action(env):
    r = run(env, "bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr


def test_snapshot_with_no_readable_spokes_and_no_registry(env):
    _, _, fix = env
    r = run(env, "snapshot")
    assert r.returncode == 0
    assert "WARN: school status unreadable" in r.stderr
    snap = json.loads(r.stdout)
    assert snap["spokes"] == []
    assert snap["beads"] == []
    assert snap["registry"] is None
    assert snap["generated_at"].endswith("Z")


def test_snapshot_maps_spoke_status_and_omits_unreadable_ones(env):
    _, _, fix = env
    put(fix, "status-hive.json", STATUS)  # "school"; hive-reef/hive-hanthor unreadable
    r = run(env, "snapshot")
    assert r.returncode == 0
    assert "WARN: reef status unreadable" in r.stderr
    assert "WARN: hanthor status unreadable" in r.stderr
    snap = json.loads(r.stdout)
    assert [s["spoke"] for s in snap["spokes"]] == ["school"]
    spoke = snap["spokes"][0]
    assert spoke["hiveId"] == "school-1"
    assert spoke["acmmLevel"] == 4
    assert spoke["governorMode"] == "NORMAL"
    # Only the whitelisted agent fields survive.
    assert spoke["agents"] == [{"name": "quality", "cli": "claude", "model": "m1",
                                "paused": False, "busy": True, "state": "working"}]


def test_snapshot_merges_beads_newest_first_and_caps_at_80(env):
    _, _, fix = env
    put(fix, "status-hive.json", STATUS)
    put(fix, "status-hive-reef.json", STATUS)
    school = [{"spoke": "school", "agent": "a", "id": f"s{i}", "updated": f"2026-11-{i:02d}T00:00:00Z"}
              for i in range(1, 29)]
    reef = [{"spoke": "reef", "agent": "b", "id": f"r{i}", "updated": f"2026-12-{i:02d}T00:00:00Z"}
            for i in range(1, 29)]
    # The pod-side filter emits one array per agent; more than 80 in total.
    put(fix, "beads-hive.json", json.dumps(school) + json.dumps(school[:20]) + json.dumps(school[:20]))
    put(fix, "beads-hive-reef.json", reef)
    snap = json.loads(run(env, "snapshot").stdout)
    beads = snap["beads"]
    assert len(beads) == 80
    assert beads[0]["id"] == "r28"
    updated = [b["updated"] for b in beads]
    assert updated == sorted(updated, reverse=True)


def test_registry_keeps_active_repos_nulls_empty_sections_and_sorts(env):
    _, _, fix = env
    active = repo_row("z/zeta", prs=2)
    active["agents"] = [
        {"agent": "quality", "prs": {"count": 2}},
        {"agent": "idle", "prs": {"count": 0}},
    ]
    put(fix, "registry.json", {"hives": [{
        "id": "h1", "org": "hanthor", "acmmLevel": 3, "governorMode": "NORMAL",
        "agentCount": 5, "online": True, "totalTokens24h": 10, "secret": "dropped",
        "repoActivity": [active, repo_row("a/idle"), repo_row("a/alpha", merges=1)],
    }]})
    reg = json.loads(run(env, "snapshot").stdout)["registry"]
    hive = reg["hives"][0]
    assert hive["id"] == "h1" and hive["totalTokens24h"] == 10
    assert "secret" not in hive
    assert [r["repo"] for r in hive["repoActivity"]] == ["a/alpha", "z/zeta"]
    alpha, zeta = hive["repoActivity"]
    assert alpha["merges"] == {"count": 1}
    assert alpha["prs"] is None and alpha["issues"] is None
    assert zeta["prs"] == {"count": 2}
    assert [a["agent"] for a in zeta["agents"]] == ["quality"]


def test_registry_without_hives_becomes_null(env):
    _, _, fix = env
    put(fix, "registry.json", {"hives": []})
    assert json.loads(run(env, "snapshot").stdout)["registry"] is None


def test_registry_tries_cluster_dns_before_public_url(env):
    _, _, fix = env
    put(fix, "registry.json", {"hives": [{"id": "h", "repoActivity": []}]})
    run(env, "snapshot")
    calls = (fix / "curl.log").read_text()
    assert "http://hive-hub.hive-hub.svc:3001/api/registry" in calls
    # In-cluster lookup succeeded, so the public URL is never needed.
    assert "hub.tunaos.org" not in calls


def test_registry_falls_back_to_public_url(env):
    bindir, e, fix = env
    put(fix, "registry.json", {"hives": [{"id": "h", "repoActivity": []}]})
    write_stub(bindir, "curl", '''
echo "$@" >> "$FIX/curl.log"
case "$*" in *hive-hub.hive-hub.svc*) exit 6 ;; esac
cat "$FIX/registry.json"
''')
    snap = json.loads(run(env, "snapshot").stdout)
    assert snap["registry"]["hives"][0]["id"] == "h"
    assert "hub.tunaos.org" in (fix / "curl.log").read_text()


def test_bead_window_hours_reach_the_pod_command(env):
    bindir, e, fix = env
    put(fix, "status-hive.json", STATUS)
    write_stub(bindir, "kubectl", 'echo "$*" > "$FIX/kubectl.args"; echo "[]"\n')
    e["HIVE_ACTIVITY_BEAD_HOURS"] = "12"
    run(env, "snapshot")
    assert "12 hours ago" in (fix / "kubectl.args").read_text()


def test_publish_replaces_only_activity_key(env):
    _, _, fix = env
    put(fix, "configmap.json", {"kind": "ConfigMap",
                                "data": {"index.html": "<html/>", "activity.json": "old"}})
    r = run(env, "publish")
    assert r.returncode == 0
    assert r.stdout.startswith("published activity.json (")
    sent = json.loads((fix / "replaced.json").read_text())
    assert sent["data"]["index.html"] == "<html/>"
    assert json.loads(sent["data"]["activity.json"])["spokes"] == []


def test_publish_fails_after_two_attempts(env):
    _, _, fix = env
    put(fix, "configmap.json", {"data": {}})
    (fix / "replace-fails").write_text("")
    r = run(env, "publish")
    assert r.returncode == 1
    assert "could not publish hub-front ConfigMap" in r.stderr
    assert len((fix / "replace.count").read_text().split()) == 2
