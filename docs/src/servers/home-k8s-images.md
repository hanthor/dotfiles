# Home Kubernetes Server Images

These are proposed bootable K3s images, not the current OS or workloads of either machine. bihar and karnataka run stock Bluefin (`ghcr.io/projectbluefin/utah:testing`) with k3s installed on the host from [`home-k3s/`](https://github.com/hanthor/dotfiles/tree/master/home-k3s); the `server-images` CI still builds these images. Treat this page as a design for a future rebuild, and verify image provenance and physical recovery before any future installation or switch.

The Utah-based images built in CI; the starter ISO was about 5.94 GiB.
Acceptance and export allow media up to 8 GiB. The publication workflow splits
larger files into parts below 2 GiB with `server-images/split-release.py` (see
[Large release media](#large-release-media)). No publication run has used this
step yet. No Utah build has been published: do not treat the existing dated
releases as accepted Utah builds.
In [CI](https://github.com/hanthor/dotfiles/actions/runs/40605226540), the
starter installer completed, but its installed VM never presented a serial
login within ten minutes; installation and cluster acceptance did not pass.
Utah's installed image retained a masked serial getty even though live media
unmasked it. A subsequent [CI run](https://github.com/hanthor/dotfiles/actions/runs/40622083319)
blocked the live serial getty while probing `/proc/tty/driver/serial`. The
image now guards the authenticated serial getty using the kernel's sysfs UART
type. A subsequent [CI run](https://github.com/hanthor/dotfiles/actions/runs/40623765935)
passed installer acceptance, including authenticated serial login, bootc switch
and a two-node K3s check. Physical serial recovery remains unverified.
Later runs, including [51408987065](https://github.com/hanthor/dotfiles/actions/runs/51408987065),
stopped at the starter's sudo step. The test driver now also accepts the prompt
of sudo-rs, which Utah ships. Run
[51418641218](https://github.com/hanthor/dotfiles/actions/runs/51418641218)
passed the sudo step and stopped at the iSCSI identity check; the driver now
accepts an initiator name file with a comment header. Installer acceptance must
pass again before any publication.

## Image Variants

| Variant | Role | CPU/GPU | Image URI | Installer ISO |
|---------|------|---------|-----------|----------------|
| **bihar** | Proposed K3s control plane | Intel | `ghcr.io/hanthor/home-k8s-bihar:testing` | [Release](https://github.com/hanthor/dotfiles/releases) |
| **karnataka** | Proposed K3s worker | AMD Strix Halo | `ghcr.io/hanthor/home-k8s-karnataka:testing` | [Release](https://github.com/hanthor/dotfiles/releases) |
| **starter** | Disposable test/staging node | Any | `ghcr.io/hanthor/home-k8s-starter:testing` | [Release](https://github.com/hanthor/dotfiles/releases) |

## Image Composition

The intended images include the following; existing published tags may contain older builds, so inspect their provenance first:

- **Base:** `projectbluefin/utah` (Hummingbird + GNOME 51 desktop + Bluefin theming)
- **K3s:** Kubernetes v1.36.1 + SELinux policy
- **Storage:** iSCSI and NFS utilities
- **Networking:** NetworkManager, Tailscale, iptables-nft
- **GPU:** AMD firmware + amdgpu kernel driver included by the image build
- **Filesystems:** ext4, xfs, btrfs (all tools included)
- **Default state:** Multi-user target (text console), GDM masked
- **Serial recovery:** `serial-getty@ttyS0` uses normal authentication and
  starts only when the kernel reports a detected UART. Root autologin is
  restricted to the live installer, not the installed system. Physical serial
  recovery remains unverified.

## Obtaining Images

### Released artifacts

Download dated ISO releases from [GitHub Releases](https://github.com/hanthor/dotfiles/releases):
- `{bihar,karnataka,starter}-installer.iso` — offline bootc-installer-tui ISOs
- `{bihar,karnataka,starter}.oci.tar` — OCI archives for `bootc switch`
- `SHA256SUMS` — checksums for all artifacts
- `provenance.json` — builder details (source commits, acceptance proofs)

### Large release media

GitHub limits each release asset to less than 2 GiB. Publication stays on GitHub
Releases, and the workflow splits larger files with
`server-images/split-release.py`. No publication run has used this step yet.

- `SHA256SUMS` keeps the checksum of each whole, accepted file. The script
  refuses a file that does not match it, and checks that the parts restore it.
- `SHA256SUMS.parts` lists the checksums of the parts (1900 MiB each at most).
- Files are split in place, so CI needs free space for one part, not for a
  second copy of the media. The split must come after the registry push, which
  needs the whole OCI archives.

To restore a split file, download all its parts and `SHA256SUMS`, then:

```bash
cat bihar-installer.iso.part-* > bihar-installer.iso
sha256sum --check --ignore-missing SHA256SUMS
```

### Development/Testing

Build locally:
```bash
just server-images          # Builds all three variants to localhost/home-k8s-*:testing
just server-installer bihar ghcr.io/hanthor/home-k8s-bihar:testing artifacts/bihar.iso
```

### Tacklebox installer media

`just server-installer`, and so CI, now builds with
[Tacklebox](https://github.com/tuna-os/tacklebox)
([issue #318](https://github.com/hanthor/dotfiles/issues/318)). The
`installer-acceptance` job boots and installs that media in KVM. **The published
release still holds the old media.**

**Do not dispatch a new release** until Corral/noVNC acceptance has passed on
Tacklebox media and the release `provenance.json` records the Tacklebox pin.
Today the publication workflow records only Fisherman and Utah there; the pin is
only in the `<iso>.provenance.json` that a build writes beside each ISO. So a
dispatch with `publish` set now fails at its first installer build, and nothing
is published. Lifting that block in `build-tacklebox-installer.sh` goes together
with recording the pin in the workflow. A dispatch without `publish` still runs
acceptance.

[server-images.yml run 51732655627](https://github.com/hanthor/dotfiles/actions/runs/51732655627)
on `master` passed `installer-acceptance` on the per-profile Tacklebox media.
Corral/noVNC acceptance on Tacklebox media is still outstanding.

The old path is still there while acceptance is incomplete:
`just server-installer-legacy NODE TARGET_REF OUTPUT [TAG]` (it also needs a
Utah checkout in `UTAH_SRC`). Multi-boot media has not been booted.

```bash
just server-images                                  # the payloads, in your rootless store
just server-tacklebox-installer --dry-run all       # list the choices and the recipe
just server-tacklebox-installer bihar artifacts/tacklebox/bihar-installer.iso
just server-tacklebox-installer all artifacts/tacklebox/home-k8s.iso
```

The dry run needs no root. It exports each image as an OCI layout, checks every
blob, refuses a payload of another profile or architecture, and lists the
tracking reference and manifest digest of `starter`, `bihar` and `karnataka`.
`--payloads DIR` uses the layouts `DIR/<profile>` instead of exporting them. A
build copies them first, following symlinks, and verifies and embeds that copy.

**What is on the media.** Each profile has its own live root, made from its node
image, with the pinned Fisherman backend and `bootc-installer-tui`. It also
embeds that same image unmodified at `/usr/share/home-k8s/payload`, bound by
digest in `/etc/bootc-installer/media-input.json`. The installer steps are the
ones [below](#from-installer-iso). The payload does not use Tacklebox's
`offline_payloads`: the pinned Fisherman binds only an OCI layout to a digest,
not an image store. The build adds no desktop or Flatpaks and turns off the
desktop session Tacklebox sets up. The node images still contain Utah's
GNOME packages, with GDM masked.

**Multi-boot.** `all` makes one ISO with a boot menu entry per profile. The
installed images stay separate; the ISO stores files they share once. The menu
starts `starter` after five seconds, which installs nothing by itself. Use the
ISO for a USB stick too: Tacklebox's writable-disk mode ignores the live
customization, so it would carry no installer.

`just server-installer NODE TARGET_REF OUTPUT [TAG]` builds one profile whose
installed system updates from `TARGET_REF`. `server-tacklebox-installer`
defaults to `ghcr.io/$REGISTRY_OWNER/home-k8s-<profile>:testing`.

**Build requirements.**

- Linux x86_64 with `podman`, `skopeo`, `go`, `git`, `python3` 3.11 or later, and `sudo`.
- A clean Fisherman checkout in `FISHERMAN_SRC` at the revision pinned in
  `server-images/build-tacklebox-installer.sh`.
- Root. The digest-pinned Tacklebox container runs `--privileged` with the
  host's `/dev` and root's container storage, so use a build host you trust it
  with. No physical disk is a build target.
- Free space in `/var/tmp` and `/var/lib/containers` for several copies of each
  image. After each build, failed or not, the script removes the images that
  build added to root's storage, including its `localhost/tbox-live-custom`
  ones. The pulled Tacklebox container stays for the next build. Run one build
  at a time: a `tbox-live-custom` image that another Tacklebox run creates
  during this one is removed too.

**Boot requirements.** UEFI only, with Secure Boot disabled: Tacklebox writes an
unsigned systemd-boot chain. Live media runs with SELinux permissive, as the
released ISOs do; the payload keeps enforcing mode.

**Multi-boot acceptance.** On an x86_64 host with KVM (`/dev/kvm`), QEMU,
`qemu-img`, OVMF (`/usr/share/OVMF/OVMF_{CODE,VARS}_4M.fd`, as on Ubuntu) and
`uv`, plus the build requirements above, build the `all` ISO and install each
profile from it. Use an artifacts directory that does not exist yet: the driver
refuses to overwrite an installed disk.

```bash
just server-images
just server-tacklebox-installer all artifacts/multiboot/home-k8s.iso
uv run server-images/test-vm.py --artifacts artifacts/multiboot/vm \
  install starter --multiboot-iso artifacts/multiboot/home-k8s.iso
uv run server-images/test-vm.py --artifacts artifacts/multiboot/vm \
  install bihar --multiboot-iso artifacts/multiboot/home-k8s.iso
uv run server-images/test-vm.py --artifacts artifacts/multiboot/vm \
  install karnataka --multiboot-iso artifacts/multiboot/home-k8s.iso
```

The driver reads the menu from the serial console, selects the entry of the
requested profile by its title, and requires that the booted media tracks
`home-k8s-<profile>` before it installs. It stops the VM if the menu does not
appear, so the default entry is never installed by mistake. **This has not been
run against a real ISO**, including whether the menu reaches the serial console.

Each ISO gets a `.provenance.json` file with its SHA-256, the source pins and the
payload digests. Still to do: multi-boot and noVNC acceptance, then removal of
the old scripts.

### Container Registry

- **Tracking tags (mutable):** `ghcr.io/hanthor/home-k8s-{bihar,karnataka,starter}:testing`
- **Immutable tags (dated):** `ghcr.io/hanthor/home-k8s-{bihar,karnataka,starter}:YYYYMMDD`

Both are public (no login required).

## Proposed Installation (Not for Current Hosts)

The following is retained for planning and disposable testing, not a rollout instruction. Do not install, switch, reboot, or activate these profiles on Karnataka or other existing hosts: installation can wipe disks, and the proposed Karnataka agent conflicts with its current K3s server. Any future change requires a separately approved plan and independently verified backups. Preserve the historical Talos and AWS recovery material.

### Writing the Installer ISO to a USB Stick

The warning above covers this section too. **Writing to a physical USB stick and
booting from it have not been validated, multi-boot media has not been booted,
and the published releases still hold the older per-profile media.** A
per-profile ISO is named `<profile>-installer.iso`. The commands use
`bihar-installer.iso`; put your file's name in its place, and run them on a Linux
machine from the directory that holds the ISO.

1. **Verify the whole ISO** before writing it.
   - For a release, download the ISO and `SHA256SUMS` from the same
     [release](https://github.com/hanthor/dotfiles/releases), then run:

     ```bash
     sha256sum --check --ignore-missing SHA256SUMS
     ```

   - For a split release, download all the parts and `SHA256SUMS.parts` too.
     Check the parts first, then reassemble and check the whole file as in
     [Large release media](#large-release-media):

     ```bash
     sha256sum --check --ignore-missing SHA256SUMS.parts
     ```

   - For an ISO built locally with `just server-installer` or
     `just server-tacklebox-installer`, compare it with the `sha256` in the
     `<iso>.provenance.json` beside it:

     ```bash
     echo "$(jq -r .sha256 bihar-installer.iso.provenance.json)  bihar-installer.iso" | sha256sum --check
     ```

   Continue only if the whole ISO reports `OK`. `just server-installer-legacy`
   writes no checksum file, so there is nothing to compare its ISOs against.

2. **Identify the stick.** Run these before you plug it in and again after. The
   stick is the entry that is new. Check its model, serial, size and transport
   (`usb`):

   ```bash
   lsblk -d -o NAME,MODEL,SERIAL,SIZE,TRAN
   ls -l /dev/disk/by-id/usb-*
   ```

3. **Write to the whole device.** **This destroys everything on the target.**
   Use the stick's `/dev/disk/by-id/usb-*` name for the whole device, never a
   partition (a name ending in `-partN`). Replace `<your-usb-stick>` first; the
   line fails as written.

   ```bash
   usb=/dev/disk/by-id/<your-usb-stick>
   ```

   Unmount the stick's partitions. The last command must show no mount points:

   ```bash
   lsblk -lnpo MOUNTPOINTS "${usb:?}" | sed '/^$/d' | xargs -r -d '\n' sudo umount
   lsblk -o NAME,SIZE,MODEL,SERIAL,MOUNTPOINTS "${usb:?}"
   ```

   Then write:

   ```bash
   test -b "${usb:?}" && sudo dd if=bihar-installer.iso of="$usb" bs=4M status=progress conv=fsync
   ```

4. **Read it back.** This drops cached data and compares exactly the ISO's
   length from the device. `USB matches` must appear:

   ```bash
   sudo blockdev --flushbufs "${usb:?}" &&
     sudo cmp -n "$(stat -c %s bihar-installer.iso)" bihar-installer.iso "$usb" &&
     echo 'USB matches'
   ```

5. **Set the firmware** of the machine you boot to UEFI, with Secure Boot
   disabled.

6. **Select the profile** on multi-boot media. The boot menu titles are:
   - `Install starter (no Kubernetes role)`
   - `Install bihar (K3s server)`
   - `Install karnataka (K3s agent)`

   `starter` is selected when the countdown ends, and installs nothing by itself.
   The entry you choose, or the per-profile ISO, fixes the installed K3s role.
   Per-profile media holds only its own profile. The hostname you type in the
   installer only names the machine and cannot change the role; set it to match
   the profile.

7. **Install** by following [From Installer ISO](#from-installer-iso). Identify
   the target disk by its serial before you start the installer, which does not
   show serial numbers. **Never select Karnataka's failing WD Black secondary
   disk.**

### From Installer ISO

1. **Boot the ISO** from [the USB stick](#writing-the-installer-iso-to-a-usb-stick) (UEFI, Secure Boot must be disabled)
2. **At the root console, identify the target disk** before you start the
   installer:

   ```bash
   lsblk -d -o NAME,MODEL,SERIAL,SIZE,TRAN
   ```

   Find the intended disk by its serial and note its `/dev` name (`/dev/` plus
   `NAME`). The installer shows only the `/dev` name, size and model, so two
   disks of the same model and size look alike in it. Run this again after every
   boot, because `/dev` names can change. **Never select Karnataka's failing WD
   Black secondary disk.**
3. **Start the installer** and press Enter on the welcome screen:

   ```bash
   bootc-installer-tui
   ```

4. **Network:** keep `Skip (use DHCP automatically)`; the image is on the media
5. **OS image:** `Custom URL...` → `oci:/usr/share/home-k8s/payload`
6. **Target disk:** pick the `/dev` name noted in step 2. The first disk in the
   list is preselected, and the list can include the USB stick you booted from
7. **Filesystem and hostname:** ext4 (default), xfs, or btrfs; set the hostname
   to match the profile on the media: `bihar`, `karnataka`, or `starter`. It
   only names the machine; the K3s role comes from the image
8. **Disk encryption:** choose whether to enable LUKS. With it, you must enter
   the passphrase at every boot
9. **User account:** create the admin user, `nodeadmin` (or any name)
10. **SSH keys:** keep `Skip`; this installer does not pass them to the
    installed system, so add keys after installation
11. **Confirm:** check that `Disk` in the summary is the `/dev` name from step 2,
    then choose `Install now`. This erases that disk. If it is another disk, quit
    with Ctrl+C and start again
12. **Finish:** at `Reboot now?`, choose `Stay in installer`, run
    `systemctl poweroff`, remove the installation media, then power on

The intended installed configuration includes:
- Disk partitioning (EFI + /boot + root)
- The K3s role of the installed profile (gated until explicit activation;
  `starter` has none)
- Tailscale daemon (unenrolled at install time)
- SELinux enforcing mode

Verify these against the specific installer and artifact; the proposed image's
SELinux policy is not the current Utah/K3s configuration.

After reboot, the node boots to **text console** (multi-user.target). K3s is gated until you [activate it](#k3s-enablement).

### From OCI Archive (bootc switch)

To upgrade an existing machine from a previous image:

```bash
# Download the OCI archive
wget https://github.com/hanthor/dotfiles/releases/download/home-k8s-20261021/home-k8s-bihar.oci.tar

# Extract locally
podman load -i home-k8s-bihar.oci.tar
# → Loads as ghcr.io/hanthor/home-k8s-bihar:testing

# Switch to new image
sudo bootc switch ghcr.io/hanthor/home-k8s-bihar:testing

# Reboot to apply
sudo systemctl reboot
```

## Filesystem Options

All three mkfs tools are included. Choose at install time or format a custom layout:

| Filesystem | Use case | Performance | Notes |
|-----------|----------|-------------|-------|
| **ext4** | Default, safe | Stable, widely supported | Verity-enabled for composefs |
| **xfs** | High-throughput, servers | Fast journal | Requires `mkfs.xfs` (included) |
| **btrfs** | Snapshots, COW | Modern, complex | Requires `mkfs.btrfs` + `btrfs` CLI |

The intended images include all three tools; verify the actual artifact. If a filesystem option fails to appear in the TUI, verify the mkfs tool exists: `which mkfs.xfs` etc.

## Graphical Target (Desktop)

Utah ships with GNOME desktop, but the images disable it by default (multi-user.target) for server use.

### Enable Graphical Target

```bash
# Simple toggle script (on the machine)
sudo toggle-graphical --reboot

# Or manually
sudo systemctl set-default graphical.target
sudo systemctl reboot
```

**What happens:**
- GDM (GNOME Display Manager) starts
- Full GNOME 51 desktop available
- Tailscale MagicDNS in system tray
- K3s still running (if enabled)

### Disable Graphical Target

```bash
sudo toggle-graphical --reboot
```

## K3s Enablement

In the proposed images, K3s is **installed but gated**. Each profile's image
fixes its role: the `bihar` and `karnataka` images carry their own K3s
`config.yaml` and enable the role's service, but the service does not start
until `/etc/rancher/k3s/activate` exists. The hostname does not select the role,
and the K3s node name is set in `config.yaml`. These profiles do not describe the
current Karnataka server:

| Image profile | K3s Role | Service | Starts before activation |
|---------------|----------|---------|--------------------------|
| `bihar` | server (control plane) | `k3s@server.service` | No (gated) |
| `karnataka` | agent (worker) | `k3s@agent.service` | No (gated) |
| `starter` | (none) | — | — |

To activate K3s on a `bihar` install (control plane):

```bash
sudo touch /etc/rancher/k3s/activate
sudo systemctl start k3s@server.service

# Wait for API server
sudo systemctl status k3s@server.service
```

A `karnataka` install expects the server at `https://192.168.0.5:6443` and reads
the cluster token from `/etc/rancher/k3s/token`. Copy the server's
`/var/lib/rancher/k3s/server/node-token` to that file, readable by root only,
then activate:

```bash
sudo touch /etc/rancher/k3s/activate
sudo systemctl start k3s@agent.service
```

Check that nodes joined the cluster:

```bash
kubectl get nodes -o wide
```

## Networking & Access

- **SSH:** `nodeadmin@{hostname}.manatee-basking.ts.net` (via Tailscale)
- **Kubeconfig:** At `/etc/rancher/k3s/k3s.yaml` (after K3s start)
- **Tailscale:** Daemon running, identity unenrolled (register via web UI or `sudo tailscale up`)

## Storage & Persistence

### iSCSI (Longhorn)

The proposed images intend to support Longhorn iSCSI workloads. Verify actual service, package and storage configuration on any target; do not assume a second Karnataka NVMe is usable (historically the WD Black was failing).

### Temporary Disks

```bash
# View all mounts
findmnt /

# Root filesystem type
lsblk -f /dev/sda3    # or appropriate root partition
```

## Image History & Migration

### Changes in Latest Release

**home-k8s-20261024:**
- Base switched from `os-minimal` to `utah` (added GNOME desktop)
- Filesystem detection in TUI (only shows available mkfs tools)
- `toggle-graphical` script for easy desktop on/off
- xfsprogs + btrfs-progs included (all filesystem tools)

**Previous release (home-k8s-20261021):**
- Hummingbird base (minimal, no desktop)
- ext4 only (xfs/btrfs not available)
- No toggle script

### Upgrading from Old Images

If you're running `home-k8s-20261021` or earlier, you can upgrade:

```bash
# Get the new OCI archive
wget https://github.com/hanthor/dotfiles/releases/download/home-k8s-20261024/home-k8s-bihar.oci.tar

podman load -i home-k8s-bihar.oci.tar
sudo bootc switch ghcr.io/hanthor/home-k8s-bihar:testing
sudo systemctl reboot
```

**Note:** Old images do not have `toggle-graphical`. Update to get the script.

## Troubleshooting

### TUI Filesystem Option Missing

If xfs or btrfs don't appear in the installer TUI filesystem picker:

```bash
# On the live ISO (at root console)
which mkfs.xfs    # Check if tool exists
which mkfs.btrfs
```

If missing, the image was built without those packages. Rebuild or wait for next release.

### K3s Won't Start

```bash
# The service is skipped until this file exists
ls /etc/rancher/k3s/activate

# Check service status (k3s@agent.service on karnataka)
sudo systemctl status k3s@server.service
sudo journalctl -u k3s@server.service -n 50

# Verify kubeconfig exists
sudo kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml get nodes
```

### Can't SSH After Graphical Enable

If you SSH while the system is switching targets, the SSH session may hang:

```bash
# On local machine, from another terminal
ssh nodeadmin@karnataka.manatee-basking.ts.net "sudo systemctl is-active graphical.target"

# Or just reboot the graphical machine and reconnect
```

### Tailscale Not Enrolled

Machines boot with Tailscale daemon running but unenrolled:

```bash
sudo tailscale up
# or web UI at: https://login.tailscale.com/admin/machines
```

## See Also

- [Talos K8s Cluster Handbook](../archive/talos-home-cluster/cluster.md) — historical hardware, networking and recovery reference
- [AWS K8s Cluster Handbook](./aws-k8s/cluster.md) — historical cluster and recovery material
- [Roles Documentation](../roles/) — Individual role configurations
- [GitHub Releases](https://github.com/hanthor/dotfiles/releases) — Download ISOs and archives
