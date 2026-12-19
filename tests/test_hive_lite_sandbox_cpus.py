"""hive-lite sandbox.cpus mitigation script (tuna-os/hive#378).

The live spoke configs exist only on karnataka, so the checked-in
artifact is the editor script: it must be idempotent, preserve the
rest of the config (comments, mode), back up before writing, refuse
ambiguous shapes, and roll back cleanly with --remove.
"""
import importlib.util
import os
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "home-k3s" / "hive-lite" / "set-sandbox-cpus.py"

spec = importlib.util.spec_from_file_location("set_sandbox_cpus", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

LIVE_LIKE = """\
# reef spoke
name = "reef"

[governor]
max_parallel = 2

[sandbox]
memory_mb = 4096  # per session
image = "localhost/hive-lite-runner:poc"
"""


def run(path, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(path), *args],
        capture_output=True, text=True)


def write(tmp_path, text=LIVE_LIKE, mode=0o600):
    p = tmp_path / "hive.toml"
    p.write_text(text)
    os.chmod(p, mode)
    return p


def cpus_of(p):
    return tomllib.loads(p.read_text()).get("sandbox", {}).get("cpus")


def test_sets_cpus_in_existing_sandbox_table(tmp_path):
    p = write(tmp_path)
    r = run(p)
    assert r.returncode == 0, r.stderr
    assert cpus_of(p) == 2
    doc = tomllib.loads(p.read_text())
    assert doc["sandbox"]["memory_mb"] == 4096
    assert doc["governor"]["max_parallel"] == 2
    assert "# reef spoke" in p.read_text()  # comments preserved
    assert stat.S_IMODE(p.stat().st_mode) == 0o600  # mode preserved
    backups = list(tmp_path.glob("hive.toml.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_text() == LIVE_LIKE
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600


def test_idempotent_no_rewrite_no_second_backup(tmp_path):
    p = write(tmp_path)
    assert run(p).returncode == 0
    after_first = p.read_text()
    r = run(p)
    assert r.returncode == 0 and "no change" in r.stdout
    assert p.read_text() == after_first
    assert len(list(tmp_path.glob("hive.toml.bak-*"))) == 1


def test_check_reports_unset_and_writes_nothing(tmp_path):
    p = write(tmp_path)
    r = run(p, "--check")
    assert r.returncode == 1
    assert "unset (unlimited)" in r.stdout
    assert p.read_text() == LIVE_LIKE
    assert run(p).returncode == 0
    assert run(p, "--check").returncode == 0


def test_dry_run_writes_nothing(tmp_path):
    p = write(tmp_path)
    r = run(p, "--dry-run")
    assert r.returncode == 0 and "would set" in r.stdout
    assert p.read_text() == LIVE_LIKE
    assert not list(tmp_path.glob("hive.toml.bak-*"))


def test_remove_is_rollback(tmp_path):
    p = write(tmp_path)
    assert run(p).returncode == 0
    assert run(p, "--remove").returncode == 0
    assert cpus_of(p) is None
    assert tomllib.loads(p.read_text())["sandbox"]["memory_mb"] == 4096
    # Removing again is a no-op success.
    assert run(p, "--remove").returncode == 0


def test_replaces_existing_value_keeping_comment(tmp_path):
    p = write(tmp_path, "[sandbox]\ncpus = 8  # too much\nmemory_mb = 4096\n")
    assert run(p).returncode == 0
    assert cpus_of(p) == 2
    assert "# too much" in p.read_text()


def test_appends_sandbox_table_when_missing(tmp_path):
    p = write(tmp_path, 'name = "school"\n')
    assert run(p).returncode == 0
    assert cpus_of(p) == 2


def test_dotted_key_form(tmp_path):
    p = write(tmp_path, "sandbox.cpus = 8\nsandbox.memory_mb = 4096\n")
    assert run(p).returncode == 0
    assert cpus_of(p) == 2


def test_custom_cpus_and_floor(tmp_path):
    p = write(tmp_path)
    assert run(p, "--cpus", "4").returncode == 0
    assert cpus_of(p) == 4
    assert run(p, "--cpus", "0").returncode != 0
    assert cpus_of(p) == 4


def test_refuses_ambiguous_or_broken_configs(tmp_path):
    for text in (
        "[sandbox]\ncpus = 2\n[sandbox]\nmemory_mb = 4096\n",  # dup table
        'sandbox = { memory_mb = 4096 }\n',                    # inline
        '[sandbox]\ncpus = "2"\n',                             # non-integer
        "[sandbox\ncpus = 2\n",                                # unparseable
    ):
        p = write(tmp_path, text)
        r = run(p)
        assert r.returncode == 2, (text, r.stdout, r.stderr)
        assert p.read_text() == text  # untouched


def test_missing_file_refused(tmp_path):
    r = run(tmp_path / "nope.toml")
    assert r.returncode == 2
