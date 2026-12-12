"""CLI contract of scripts/register-machine.py and scripts/purge-machine.py.

The inventory_parser functions are covered in test_inventory_scripts.py; these
tests pin what the wrappers add: argument handling, exit codes and messages.
"""
import subprocess
import sys

from conftest import REPO

INVENTORY = """all:
  hosts:
    laptop1:
      ansible_host: localhost
  children:
    desktop:
      hosts:
        laptop1:
    server:
      hosts:
"""


def run(script, *args):
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / script), *map(str, args)],
        capture_output=True, text=True, timeout=30,
    )


def inventory(tmp_path):
    path = tmp_path / "inventory.yml"
    path.write_text(INVENTORY)
    return path


def test_register_adds_host_and_reports_group(tmp_path):
    inv = inventory(tmp_path)
    r = run("register-machine.py", "newbox", "server", inv)
    assert r.returncode == 0, r.stderr
    assert f"Added newbox to server group in {inv}" in r.stdout
    assert "newbox" in inv.read_text()


def test_register_existing_host_is_a_noop(tmp_path):
    inv = inventory(tmp_path)
    r = run("register-machine.py", "laptop1", "desktop", inv)
    assert r.returncode == 0
    assert "laptop1 is already in inventory." in r.stdout
    assert inv.read_text() == INVENTORY


def test_register_without_arguments_prints_usage(tmp_path):
    r = run("register-machine.py")
    assert r.returncode == 2
    assert "usage: register-machine.py" in r.stderr


def test_register_rejects_invalid_name_without_writing(tmp_path):
    inv = inventory(tmp_path)
    r = run("register-machine.py", "Bad_Name", "desktop", inv)
    assert r.returncode == 2
    assert "registration failed: machine name must be a lowercase DNS hostname" in r.stderr
    assert inv.read_text() == INVENTORY


def test_register_unknown_group_fails_without_writing(tmp_path):
    inv = inventory(tmp_path)
    r = run("register-machine.py", "newbox", "nonesuch", inv)
    assert r.returncode == 2
    assert "registration failed" in r.stderr
    assert inv.read_text() == INVENTORY


def test_register_missing_inventory_file_fails(tmp_path):
    r = run("register-machine.py", "newbox", "desktop", tmp_path / "absent.yml")
    assert r.returncode == 2
    assert "registration failed" in r.stderr


def test_check_exit_codes_for_member_unregistered_and_wrong_group(tmp_path):
    inv = inventory(tmp_path)
    assert run("register-machine.py", "--check", "laptop1", "desktop", inv).returncode == 0
    assert run("register-machine.py", "--check", "ghost", "desktop", inv).returncode == 3
    wrong = run("register-machine.py", "--check", "laptop1", "server", inv)
    assert wrong.returncode == 2
    assert "laptop1 is not in the server group" in wrong.stderr


def test_check_rejects_unsupported_machine_type(tmp_path):
    inv = inventory(tmp_path)
    r = run("register-machine.py", "--check", "laptop1", "mainframe", inv)
    assert r.returncode == 2
    assert "machine type must be desktop, server, vps, or termux_hosts" in r.stderr


def test_check_never_modifies_the_inventory(tmp_path):
    inv = inventory(tmp_path)
    run("register-machine.py", "--check", "ghost", "desktop", inv)
    assert inv.read_text() == INVENTORY


def test_purge_removes_host_and_its_host_vars(tmp_path):
    inv = inventory(tmp_path)
    hostvars = tmp_path / "host_vars"
    hostvars.mkdir()
    (hostvars / "laptop1.yml").write_text("x: 1\n")
    r = run("purge-machine.py", "laptop1", inv)
    assert r.returncode == 0, r.stderr
    assert f"Removed laptop1 from {inv}" in r.stdout
    assert "laptop1" not in inv.read_text()
    assert not (hostvars / "laptop1.yml").exists()


def test_purge_unknown_host_exits_1_and_leaves_inventory(tmp_path):
    inv = inventory(tmp_path)
    r = run("purge-machine.py", "ghost", inv)
    assert r.returncode == 1
    assert f"ghost not found in {inv}" in r.stdout
    assert inv.read_text() == INVENTORY


def test_purge_group_name_does_not_delete_the_group(tmp_path):
    inv = inventory(tmp_path)
    r = run("purge-machine.py", "desktop", inv)
    assert r.returncode == 1
    assert inv.read_text() == INVENTORY
