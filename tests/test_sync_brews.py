"""scripts/sync-brews.sh: add brews installed on the host to desktop_brews.

The script hardcodes the linuxbrew path and /tmp/Brewfile.sync, so each test
runs a copy with those two paths pointed into tmp_path. brew and yq are stubs:
brew writes a canned Brewfile, yq answers the two list reads from files and
logs each in-place edit.
"""
import subprocess

import pytest

from conftest import REPO, write_stub

SCRIPT = REPO / "scripts" / "sync-brews.sh"
BREW_PATH = "/home/linuxbrew/.linuxbrew/bin/brew"

YQ_STUB = r"""
case "$*" in
  *"-i"*) echo "$*" >> "$STUB_YQ_LOG" ;;
  ".core_brews[]"*) cat "$STUB_CORE" ;;
  ".desktop_brews[]"*) cat "$STUB_DESKTOP" ;;
  *) echo "unexpected yq: $*" >&2; exit 2 ;;
esac
"""


@pytest.fixture
def run(stub_env, tmp_path):
    bindir, env = stub_env
    brew = tmp_path / "brew"
    write_stub(tmp_path, "brew", 'echo "$*" >> "$STUB_BREW_LOG"\n'
               '[ -z "${STUB_BREW_FAIL:-}" ] || exit 1\n'
               'for a in "$@"; do case "$a" in --file=*) out="${a#--file=}";; esac; done\n'
               'cat "$STUB_BREWFILE" > "$out"\n')
    write_stub(bindir, "yq", YQ_STUB)
    sync = tmp_path / "Brewfile.sync"
    script = tmp_path / "sync-brews.sh"
    text = SCRIPT.read_text()
    assert BREW_PATH in text and "/tmp/Brewfile.sync" in text
    script.write_text(text.replace(BREW_PATH, str(brew)).replace("/tmp/Brewfile.sync", str(sync)))
    env.update(
        STUB_BREW_LOG=str(tmp_path / "brew.log"),
        STUB_YQ_LOG=str(tmp_path / "yq.log"),
        STUB_BREWFILE=str(tmp_path / "Brewfile.in"),
        STUB_CORE=str(tmp_path / "core.txt"),
        STUB_DESKTOP=str(tmp_path / "desktop.txt"),
    )

    def go(brewfile, core, desktop, **extra):
        (tmp_path / "Brewfile.in").write_text(brewfile)
        (tmp_path / "core.txt").write_text(core)
        (tmp_path / "desktop.txt").write_text(desktop)
        (tmp_path / "group_vars").mkdir(exist_ok=True)
        (tmp_path / "group_vars" / "all.yml").write_text("")
        r = subprocess.run(["bash", str(script)], cwd=tmp_path, env={**env, **extra},
                           capture_output=True, text=True)
        log = tmp_path / "yq.log"
        edits = log.read_text().splitlines() if log.exists() else []
        return r, edits

    return go


def test_adds_only_formulae_missing_from_both_lists(run):
    r, edits = run('brew "git"\nbrew "ripgrep"\nbrew "fd"\n', "git\n", "fd\n")
    assert r.returncode == 0, r.stderr
    assert edits == ['-i .desktop_brews += ["ripgrep"] group_vars/all.yml']
    assert "Adding new package to desktop_brews: ripgrep" in r.stdout
    assert "Adding new package to desktop_brews: git" not in r.stdout
    assert "group_vars/all.yml updated surgically" in r.stdout


def test_no_edit_when_everything_is_already_listed(run):
    r, edits = run('brew "git"\nbrew "fd"\n', "git\n", "fd\n")
    assert r.returncode == 0
    assert edits == []
    assert "Adding new package" not in r.stdout


def test_ignores_non_brew_lines_of_the_dump(run):
    dump = 'tap "homebrew/core"\ncask "firefox"\nvscode "ms.python"\nbrew "jq"\n'
    r, edits = run(dump, "", "")
    assert r.returncode == 0
    assert edits == ['-i .desktop_brews += ["jq"] group_vars/all.yml']


def test_package_must_match_a_whole_line_not_a_prefix(run):
    # "git-lfs" is listed; "git" shares the prefix but is a different formula.
    r, edits = run('brew "git"\n', "git-lfs\n", "")
    assert r.returncode == 0
    assert edits == ['-i .desktop_brews += ["git"] group_vars/all.yml']


def test_adds_multiple_in_sorted_order(run):
    r, edits = run('brew "zoxide"\nbrew "bat"\n', "", "")
    assert [e.split('"')[1] for e in edits] == ["bat", "zoxide"]


def test_dumps_to_the_sync_file_with_force(run, tmp_path):
    run('brew "jq"\n', "", "")
    assert (tmp_path / "brew.log").read_text().startswith("bundle dump --file=")
    assert "--force" in (tmp_path / "brew.log").read_text()


def test_brew_failure_aborts_before_any_edit(run):
    r, edits = run('brew "jq"\n', "", "", STUB_BREW_FAIL="1")
    assert r.returncode != 0
    assert edits == []
    assert "updated surgically" not in r.stdout
