"""server-images/test-vm.py `install --multiboot-iso`: boot menu selection and media binding.

No QEMU and no ISO: the serial console is scripted, so this says nothing about
whether systemd-boot's menu reaches a real serial line.
"""
import json
import re
import sys
import types

import pytest

from test_server_images_test_vm import load

UP, DOWN = "\x1b[A", "\x1b[B"
TIMEOUT, EOF = object(), object()


@pytest.fixture
def vm_mod(monkeypatch):
    mod = load()
    monkeypatch.setattr(mod, "pexpect", types.SimpleNamespace(TIMEOUT=TIMEOUT, EOF=EOF, spawn=None))
    return mod


def titles(vm_mod):
    recipe = json.loads((vm_mod.RECIPE).read_text())
    return {env["id"]: env["title"] + " (live)" for env in recipe["bootable_environments"]}


class MenuVM:
    """Console that renders boot menu lines, then reports a timeout."""

    def __init__(self, screen):
        self.screen = screen
        self.keys = []
        self.child = self

    def expect(self, patterns, timeout):
        match = re.search(patterns[0], self.screen)
        if match is None:
            return 1
        self.match = match
        self.screen = self.screen[match.end():]
        return 0

    def send(self, key):
        self.keys.append(key)


def screen(vm_mod, order):
    return "".join(f"\x1b[{row};20H  {titles(vm_mod)[node]}  " for row, node in enumerate(order, 10))


# systemd-boot sorts by sort-key, so the drawn order differs from recipe.json.
@pytest.mark.parametrize("order", [("bihar", "karnataka", "starter"), ("starter", "bihar", "karnataka")])
@pytest.mark.parametrize("node", ["starter", "bihar", "karnataka"])
def test_selects_the_entry_by_its_drawn_position(vm_mod, order, node):
    vm = MenuVM(screen(vm_mod, order))
    vm_mod.select_boot_entry(vm, node)
    # Up to the top from anywhere (no wrap), then down to the entry.
    assert vm.keys == [UP] * 3 + [DOWN] * order.index(node) + ["\r"]


@pytest.mark.parametrize("drawn", [(), ("starter",), ("bihar", "karnataka")])
def test_missing_menu_fails_without_booting_anything(vm_mod, drawn):
    vm = MenuVM("BdsDxe: starting Boot0001\r\n" + screen(vm_mod, drawn))
    with pytest.raises(RuntimeError, match="boot menu"):
        vm_mod.select_boot_entry(vm, "bihar")
    assert vm.keys == []


class Launched(Exception):
    pass


class LiveVM:
    """Booted live media up to the point where install() starts the TUI."""

    def __init__(self, target):
        self.target = target
        self.calls = []
        self.closed = False
        self.child = self

    def __call__(self, args, node, *, live=False, iso=None):
        self.iso = iso
        return self

    def expect(self, pattern, timeout=None):
        self.calls.append(pattern)

    def root_prompt(self):
        pass

    def run(self, script):
        media = {"image": "oci:/usr/share/home-k8s/payload", "targetImgref": self.target}
        return f"MEDIA_BEGIN\n{json.dumps(media)}\nMEDIA_END\n"

    def sendline(self, line):
        assert "bootc-installer-tui" in line
        raise Launched

    def close(self):
        self.closed = True


def run_install(vm_mod, monkeypatch, tmp_path, node, target, multiboot):
    (tmp_path / f"{node}-installer.iso").touch()
    all_iso = tmp_path / "all.iso"
    all_iso.touch()
    live = LiveVM(target)
    selected = []
    monkeypatch.setattr(vm_mod, "VM", live)
    monkeypatch.setattr(vm_mod, "select_boot_entry", lambda vm, chosen: selected.append(chosen))
    args = types.SimpleNamespace(artifacts=tmp_path, node=node, multiboot_iso=all_iso if multiboot else None)
    vm_mod.install(args)
    return live, selected


@pytest.mark.parametrize("node,other", [("bihar", "karnataka"), ("karnataka", "starter"), ("starter", "bihar")])
def test_refuses_media_of_another_profile(vm_mod, monkeypatch, tmp_path, node, other):
    with pytest.raises(RuntimeError, match=f"not the {node} profile"):
        run_install(vm_mod, monkeypatch, tmp_path, node, f"ghcr.io/hanthor/home-k8s-{other}:testing", True)


def test_multiboot_selects_the_entry_and_installs_the_matching_profile(vm_mod, monkeypatch, tmp_path):
    chosen = []
    monkeypatch.setattr(vm_mod, "select_boot_entry", lambda vm, node: chosen.append(node))
    (tmp_path / "all.iso").touch()
    live = LiveVM("ghcr.io/hanthor/home-k8s-bihar:testing")
    monkeypatch.setattr(vm_mod, "VM", live)
    args = types.SimpleNamespace(artifacts=tmp_path, node="bihar", multiboot_iso=tmp_path / "all.iso")
    with pytest.raises(Launched):
        vm_mod.install(args)
    assert chosen == ["bihar"] and live.iso == tmp_path / "all.iso" and live.closed


def test_default_path_uses_the_profile_iso_without_a_menu(vm_mod, monkeypatch, tmp_path):
    # --target-ref lets per-profile media track any name; only multi-boot checks it.
    with pytest.raises(Launched):
        run_install(vm_mod, monkeypatch, tmp_path, "bihar", "registry.example.com/custom:1", False)
    live = vm_mod.VM
    assert live.iso is None
    assert live.calls[0] == "Run: bootc-installer-tui"


@pytest.mark.parametrize("iso,expected", [(None, "bihar-installer.iso"), ("all.iso", "all.iso")])
def test_vm_attaches_the_requested_cdrom(vm_mod, monkeypatch, tmp_path, iso, expected):
    spawned = []
    monkeypatch.setattr(vm_mod.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(vm_mod.shutil, "copyfile", lambda *a: None)
    vm_mod.pexpect.spawn = lambda command, qemu, **k: spawned.append(qemu) or types.SimpleNamespace()
    args = types.SimpleNamespace(artifacts=tmp_path, accel="tcg")
    vm_mod.VM(args, "bihar", live=True, iso=iso and tmp_path / iso).log.close()
    assert spawned[0][spawned[0].index("-cdrom") + 1] == str(tmp_path / expected)


@pytest.mark.parametrize("extra,expected", [([], None), (["--multiboot-iso", "all.iso"], "all.iso")])
def test_cli_passes_the_multiboot_iso(vm_mod, monkeypatch, tmp_path, extra, expected):
    seen = []
    monkeypatch.setattr(vm_mod, "install", seen.append)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["test-vm.py", "--artifacts", "a", "--accel", "tcg", "install", "bihar", *extra])
    vm_mod.main()
    assert seen[0].multiboot_iso == (expected and tmp_path / expected)
