"""Unit tests for talos-k8s/hive/ops/scripts/hive-inventory.sh.

The script asks each backend (agy, anthropic, kiro, openai) which models it can
run by `kubectl exec`-ing into the hive pod. `kubectl` is replaced by a stub on
PATH that answers per backend from files in the stub dir, so nothing touches a
cluster. HIVE_INVENTORY_STATE points into tmp_path, so the real inventory cache
is never read or written.
"""
import json
import subprocess

import pytest

from conftest import REPO, write_stub

INVENTORY = REPO / "talos-k8s/hive/ops/scripts/hive-inventory.sh"

AGY = ("Fetching models...\n"
       "gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
       "Not A Model Row\n"
       "bad_id!\tRejected\n"
       "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n")
ANTHROPIC = json.dumps({"data": [
    {"id": "claude-fable-5-1", "display_name": "Claude Fable 5.1"},
    {"id": "claude-haiku-5"},
]})
KIRO = json.dumps({"models": [
    {"modelId": "claude-opus-4.6", "modelName": "Opus 4.6", "rateMultiplier": 2.2},
    {"modelId": "qwen3-coder"},
]})
OPENAI = json.dumps({"jsonrpc": "2.0", "id": 0, "result": {}}) + "\n" + json.dumps(
    {"jsonrpc": "2.0", "id": 1, "result": {"data": [
        {"id": "gpt-5.6-sol", "displayName": "GPT-5.6 Sol"},
        {"id": "gpt-5.5"},
    ]}})


@pytest.fixture
def env(stub_env, tmp_path):
    bindir, e = stub_env
    state = tmp_path / "state"
    e["HIVE_INVENTORY_STATE"] = str(state)
    e.pop("HIVE_ROTATE_STATE", None)
    e.pop("KUBERNETES_SERVICE_HOST", None)
    e.pop("KUBECONFIG", None)
    e.pop("HIVE_NS", None)
    return bindir, e, state


def stub_kubectl(bindir, agy="", anthropic="", kiro="", openai="", pod="hive-0",
                 publish_ok=True):
    """kubectl stub: `get pods` prints `pod`; `exec` answers by backend (matched
    on a marker in the remote command); `create`/`apply` record the publish."""
    for name, body in (("agy", agy), ("anthropic", anthropic),
                       ("kiro", kiro), ("openai", openai)):
        (bindir / f"{name}.out").write_text(body)
    write_stub(bindir, "kubectl", f"""
echo "$*" >> "{bindir}/calls"
echo "KUBECONFIG=${{KUBECONFIG-unset}}" >> "{bindir}/kubeconfig"
case "$1" in
  get) printf '%s' '{pod}' ;;
  exec)
    case "$*" in
      *"agy models"*) cat "{bindir}/agy.out" ;;
      *api.anthropic.com*) cat "{bindir}/anthropic.out" ;;
      *ListAvailableModels*) cat "{bindir}/kiro.out" ;;
      *"codex app-server"*) cat "{bindir}/openai.out" ;;
    esac ;;
  create) echo "apiVersion: v1" ;;
  apply) cat > "{bindir}/applied"{'' if publish_ok else '; exit 1'} ;;
esac
""")


def run(env_pair, *args):
    _, e, _ = env_pair
    return subprocess.run(["bash", str(INVENTORY), *args], capture_output=True,
                          text=True, timeout=30, env=e)


def cache_lines(state):
    return (state / "inventory.tsv").read_text().splitlines()


def cache_rows(state):
    return [ln.split("\t") for ln in cache_lines(state) if not ln.startswith("#")]


# ── argument handling and `show` ──────────────────────────────────────────

def test_unknown_action_is_usage_error(env):
    r = run(env, "bogus")
    assert r.returncode == 2
    assert "usage:" in r.stderr


def test_show_without_cache_fails(env):
    r = run(env, "show")
    assert r.returncode == 1
    assert "no inventory at" in r.stderr


def test_show_prints_header_and_rows_but_not_comments(env):
    _, _, state = env
    state.mkdir()
    (state / "inventory.tsv").write_text(
        "# generated 2026-01-01T00:00:00Z by hive-inventory.sh\n"
        "# notes: kiro:unreadable\n"
        "google\tagy\tgemini-3.8-flash-high\tGemini 3.8 Flash (High)\n")
    r = run(env, "show")
    assert r.returncode == 0
    lines = r.stdout.splitlines()
    assert lines[0].split() == ["PROVIDER", "BACKEND", "MODEL_ID", "DISPLAY"]
    assert lines[1].split(None, 3) == ["google", "agy", "gemini-3.8-flash-high",
                                        "Gemini 3.8 Flash (High)"]
    assert len(lines) == 2


# ── collect ───────────────────────────────────────────────────────────────

def test_collect_without_pod_fails_before_touching_cache(env):
    bindir, _, state = env
    stub_kubectl(bindir, pod="")
    r = run(env)
    assert r.returncode == 1
    assert "no hive pod in hive" in r.stderr
    assert not (state / "inventory.tsv").exists()


def test_collect_all_backends_writes_cache_and_publishes(env):
    bindir, _, state = env
    stub_kubectl(bindir, AGY, ANTHROPIC, KIRO, OPENAI)
    r = run(env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "inventory: 8 model(s)"
    assert sorted(cache_rows(state)) == sorted([
        # agy keeps only "<id>\t<name>" rows whose id is a model-shaped slug
        ["google", "agy", "gemini-3.8-flash-high", "Gemini 3.8 Flash (High)"],
        ["google", "agy", "gemini-3.8-flash-low", "Gemini 3.8 Flash (Low)"],
        # a model with no display_name falls back to its id
        ["anthropic", "claude", "claude-fable-5-1", "Claude Fable 5.1"],
        ["anthropic", "claude", "claude-haiku-5", "claude-haiku-5"],
        # kiro ids are converted to pi's form (4.6 -> 4-6) and prefixed
        ["kiro", "pi", "kiro-api-key/claude-opus-4-6", "Opus 4.6 x2.2"],
        ["kiro", "pi", "kiro-api-key/qwen3-coder", "qwen3-coder x?"],
        ["openai", "codex", "gpt-5.6-sol", "GPT-5.6 Sol"],
        ["openai", "codex", "gpt-5.5", "gpt-5.5"],
    ])
    assert cache_lines(state)[1] == "# notes:"
    assert not (state / "inventory.tsv.tmp").exists()
    # per-provider counts are summarised on stdout
    for provider, n in (("google", 2), ("anthropic", 2), ("kiro", 2), ("openai", 2)):
        assert f"  {provider:<10} {n}" in r.stdout
    # ... and the cache is published as a ConfigMap in the hive namespace
    calls = (bindir / "calls").read_text()
    assert "create configmap hive-model-inventory -n hive" in calls
    assert "--from-literal=notes=none" in calls
    assert (bindir / "applied").exists()


def test_unreadable_backends_are_named_in_notes_and_contribute_no_rows(env):
    bindir, _, state = env
    stub_kubectl(bindir, agy=AGY)
    r = run(env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == (
        "inventory: 2 model(s) anthropic:unreadable kiro:unreadable openai:unreadable")
    assert cache_lines(state)[1] == (
        "# notes: anthropic:unreadable kiro:unreadable openai:unreadable")
    assert {row[0] for row in cache_rows(state)} == {"google"}
    assert "--from-literal=notes= anthropic:unreadable kiro:unreadable openai:unreadable" \
        in (bindir / "calls").read_text()


# The empty-inventory guard is broken: `grep -c . "$TMP" || echo 0` prints "0"
# and then "0" again (grep -c exits 1 on no match), so `[ "$rows" -lt 1 ]` fails
# with "integer expression expected" and the script carries on to overwrite the
# good cache with an empty one and publish it. Remove the xfail marks when the
# guard is fixed.
EMPTY_GUARD_BROKEN = pytest.mark.xfail(
    strict=True, reason="rows=$(grep -c . ... || echo 0) yields '0\\n0'; guard never trips")


@EMPTY_GUARD_BROKEN
def test_malformed_backend_output_counts_as_unreadable(env):
    bindir, _, state = env
    stub_kubectl(bindir, anthropic="<html>502 Bad Gateway</html>", kiro="{}",
                 openai="not json at all", agy="Fetching models...\n")
    r = run(env)
    assert r.returncode == 1
    assert "inventory came back empty" in r.stderr
    for note in ("agy:unreadable", "anthropic:unreadable", "kiro:unreadable",
                 "openai:unreadable"):
        assert note in r.stderr


@EMPTY_GUARD_BROKEN
def test_empty_collection_keeps_previous_cache(env):
    bindir, _, state = env
    state.mkdir()
    (state / "inventory.tsv").write_text("# yesterday\ngoogle\tagy\told-model\tOld\n")
    stub_kubectl(bindir)
    r = run(env)
    assert r.returncode == 1
    assert "keeping previous cache" in r.stderr
    assert (state / "inventory.tsv").read_text() == \
        "# yesterday\ngoogle\tagy\told-model\tOld\n"
    assert not (state / "inventory.tsv.tmp").exists()
    # nothing was published over the good ConfigMap
    assert "create configmap" not in (bindir / "calls").read_text()


def test_publish_failure_warns_but_collection_succeeds(env):
    bindir, _, state = env
    stub_kubectl(bindir, agy=AGY, publish_ok=False)
    r = run(env)
    assert r.returncode == 0
    assert "WARN: could not publish hive-model-inventory ConfigMap" in r.stderr
    assert len(cache_rows(state)) == 2


def test_namespace_override_is_used_for_every_kubectl_call(env):
    bindir, e, _ = env
    e["HIVE_NS"] = "hive-staging"
    stub_kubectl(bindir, agy=AGY)
    assert run(env).returncode == 0
    calls = (bindir / "calls").read_text().splitlines()
    assert all("-n hive-staging" in c for c in calls if c.split()[0] in
               ("get", "exec", "create"))
    assert not any("-n hive " in c for c in calls)


# ── kubeconfig selection ──────────────────────────────────────────────────

def test_outside_cluster_defaults_kubeconfig_to_aws_migration(env):
    bindir, e, _ = env
    stub_kubectl(bindir, agy=AGY)
    assert run(env).returncode == 0
    seen = set((bindir / "kubeconfig").read_text().splitlines())
    assert seen == {f"KUBECONFIG={e['HOME']}/.kube/config-aws-migration"}


def test_outside_cluster_keeps_explicit_kubeconfig(env):
    bindir, e, _ = env
    e["KUBECONFIG"] = "/custom/kubeconfig"
    stub_kubectl(bindir, agy=AGY)
    assert run(env).returncode == 0
    assert set((bindir / "kubeconfig").read_text().splitlines()) == {
        "KUBECONFIG=/custom/kubeconfig"}


def test_in_cluster_unsets_kubeconfig(env):
    bindir, e, _ = env
    e["KUBERNETES_SERVICE_HOST"] = "10.0.0.1"
    e["KUBECONFIG"] = "/custom/kubeconfig"
    stub_kubectl(bindir, agy=AGY)
    assert run(env).returncode == 0
    assert set((bindir / "kubeconfig").read_text().splitlines()) == {"KUBECONFIG=unset"}
