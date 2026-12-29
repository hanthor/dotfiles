"""Ansible is gone from this repo (#343). Keep it gone.

docs/src/ansible-migration.md lists what replaced it and the historical names
that stay on purpose; ALLOWED below is that same list.
"""
import json
from pathlib import Path
import re
import subprocess

REPO = Path(__file__).resolve().parents[1]

# History, prose and tests may name Ansible. Everything else is live.
HISTORY = ("docs/", "talos-k8s/", ".pi/", "tests/")

ALLOWED = re.compile(
    # inventory.yml connection keys, read by the native tools
    r"ansible_(?:host|user|port|connection|ssh_user|ssh_port|group_priority)\b"
    # osquery-fleet.py accepts the long spelling of `local`
    r"|ansible\.builtin\.local\b"
    # placeholders in units/**/*.j2 and unit defaults, filled in by the units
    r"|ansible_facts\['(?:env'\]\['HOME|user_id|user_gid)'\]"
    r"|ansible_env_path\b"
)
ROLE_PATH = r"roles/[^/\s]+/(?:tasks|handlers|meta|defaults|vars|templates)/"
COMMENT = re.compile(r'^\s*(?:#|"""|--|//).*$|\s# .*$')


def tracked():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, check=True,
                         capture_output=True, text=True).stdout
    return [name for name in out.split("\0") if name and (REPO / name).is_file()]


def test_no_live_ansible_reference():
    found = []
    for name in tracked():
        if name.startswith(HISTORY) or name.endswith(".md"):
            continue
        text = (REPO / name).read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), 1):
            if "ansible" in ALLOWED.sub("", COMMENT.sub("", line)).lower():
                found.append(f"{name}:{number}: {line.strip()}")
    assert not found, "\n".join(found)


def test_no_live_file_points_at_a_deleted_role_or_playbook():
    """Unlike the check above, comments count: they end up in installed files."""
    stale = re.compile(rf"{ROLE_PATH}|\bplaybook\b|--skip-tags|^\*\.retry$", re.I)
    found = []
    for name in tracked():
        # The handbook is live too, apart from the archive and the migration page.
        if name.startswith("docs/src/roles/"):
            pass
        elif name.startswith(HISTORY) or name.endswith(".md"):
            continue
        text = (REPO / name).read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), 1):
            if stale.search(line):
                found.append(f"{name}:{number}: {line.strip()}")
    assert not found, "\n".join(found)


def test_every_renovate_manager_matches_a_tracked_file():
    config = json.loads((REPO / "renovate.json").read_text(encoding="utf-8"))
    names = tracked()

    def files(pattern):
        assert pattern.startswith("/") and pattern.endswith("/"), f"not a regex: {pattern}"
        return [name for name in names if re.search(pattern[1:-1], name)]

    dead = [p for p in config["kubernetes"]["managerFilePatterns"] if not files(p)]
    for manager in config["customManagers"]:
        for pattern in manager["managerFilePatterns"]:
            matched = files(pattern)
            if not matched:
                dead.append(pattern)
            # JavaScript spells named groups (?<name>...), Python (?P<name>...).
            for string in manager["matchStrings"]:
                regex = re.compile(re.sub(r"\(\?<(?=\w)", "(?P<", string))
                dead += [f"{name}: {string}" for name in matched
                         if not regex.search((REPO / name).read_text(encoding="utf-8"))]
    assert not dead, "\n".join(dead)


def test_units_download_pinned_releases():
    """The roles pinned these and Renovate bumped the pins; `latest` loses both."""
    floating = re.compile(r"releases/latest/download|\bgo install \S+@latest")
    found = [name for name in tracked() if name.startswith("units/")
             and floating.search((REPO / name).read_text(encoding="utf-8", errors="ignore"))]
    assert found == []


def test_no_ansible_entrypoint_or_role():
    entrypoint = re.compile(
        r"(?:ansible\.cfg|\.ansible-lint|site\.yml|requirements\.yml|playbook[^/]*\.ya?ml"
        rf"|{ROLE_PATH}.*)")
    assert [name for name in tracked() if entrypoint.fullmatch(name)] == []


def test_host_vars_set_no_ansible_only_keys():
    keys = {}
    for path in (REPO / "host_vars").glob("*.yml"):
        for key in re.findall(r"^(ansible_\w+):", path.read_text(encoding="utf-8"), re.M):
            if not ALLOWED.fullmatch(key):
                keys.setdefault(path.name, []).append(key)
    assert keys == {}


def test_overview_describes_the_native_flow():
    for name in ("README.md", "ROADMAP.md", "docs/README.md", "docs/book.toml"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert not re.search(r"Ansible[- ](?:managed|dotfiles|role does|CLI)|playbook", text), name


def test_every_former_role_is_mapped():
    guide = (REPO / "docs/src/ansible-migration.md").read_text(encoding="utf-8")
    former = """apk_packages bitwarden bluefin_common browser_fxa bst_dashboard flatpak
        fleet_facts forgejo_registry git github gnome homebrew kirocrew kube neovim omp osquery
        pi pipewire_audio proxy retired_services server_hardening shell_ai shell_atuin
        shell_dotfiles shell_fonts ssh_keys ssh_mesh sshd sudo syncthing systemd tailscale
        tailscale_cert termux_packages zen_browser""".split()
    assert [role for role in former if f"| `{role}` |" not in guide] == []
    # Native paths the guide points at must exist.
    for path in re.findall(r"`((?:units|scripts|home)/[\w./-]+)`", guide):
        assert (REPO / path).exists(), path
