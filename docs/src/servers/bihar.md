# Bihar

Home server, and an agent in [karnataka's k3s cluster](home-k3s.md). Since
2026-11-17 it runs Bluefin, not Talos. The [Talos page](../archive/talos-home-cluster/bihar/README.md)
is archived.

| | |
|---|---|
| Hardware | ASRock B660M-STX, Intel, 24 threads, 62 GB of RAM |
| Disk | 1.9 TB NVMe (`/var`) |
| OS | Bluefin `ghcr.io/projectbluefin/utah:testing` (bootc: read-only `/usr`, writable `/etc` and `/var`) |
| Network | **WiFi** (`wlp3s0`). Not on the same LAN as karnataka. |
| Tailnet | `bihar` / `100.103.44.48` (`bihar.manatee-basking.ts.net`) |
| Access | `ssh james@bihar` (passwordless sudo through `/etc/sudoers.d/zz-james`) |
| Dotfiles units | Yes: [`host_vars/bihar.yml`](https://github.com/hanthor/dotfiles/blob/master/host_vars/bihar.yml), `skip_pipewire_audio: true` |

## Roles

1. **k3s agent.** Since 2026-12-19 this host runs `k3s-agent.service`, not its own
   k3s server. It has the taint `tuna-os/slow-link=true:NoSchedule`: a pod runs here
   only if it tolerates it. See [Home k3s cluster](home-k3s.md).
2. **Services** (2026-12-22): the Life Hub (`life`), `identity` (Stalwart, see
   [Upgrade Stalwart](stalwart-upgrade.md)), `home-proxy`, the
   image cache (`registry-cache`) and the build cache (`build-cache`). `identity` is
   Stalwart; the runbook to lock down its administrator, not applied yet, is
   [Stalwart administrator hardening](stalwart-admin-hardening.md).
   Which service signs in how: [Single sign-on](bihar-sso.md).
3. **Builds:** most Konflux builds for utah-packages, and pull-request checks.
4. **ERPNext** under rootful podman compose (`erpnext-*`), and `systemd-caddy`.

Copies of karnataka's etcd snapshots are in `/var/backups/etcd-karnataka`. The state
of the former k3s server is in `/var/backups/bihar-pre-join`.

The hives ran here until December 2026. Their stopped containers and data are still
in `/var/srv/hives`. See [Hives hosting](hives.md).

## Host settings (applied 2026-11-17)

- **No sleep:** the sleep, suspend and hibernate targets are masked, the
  `90-nosleep.conf` drop-ins are in `/etc/systemd/{sleep,logind}.conf.d/`, and
  the GDM dconf `sleep-inactive-ac-type='nothing'` is set. Before this change,
  GNOME suspended the host after 15 min idle, and the host went offline.
- **Default target is `multi-user.target`:** no graphical login. Use
  `systemctl isolate graphical.target` to start one.
- **Wake-on-LAN** is set to `magic` on `enp0s31f6`. The host uses WiFi, so
  wake-on-LAN works only if you connect a cable.
- **To do:** in the firmware, set "Restore on AC/Power Loss" to **Power On**.
  This setting is necessary because cluster services depend on this host.
- Dotfiles bootstrap fixes for a new bootc host are in
  [hanthor/dotfiles#385](https://github.com/hanthor/dotfiles/pull/385).
- Bitwarden phase 2 is not done yet. Run `just apply` from an
  interactive terminal (`skip_pipewire_audio` is already set in `host_vars`).

## Disk encryption

Not recorded yet whether `/var` is encrypted. Check on the host: a `crypt` device above the
`/var` file system means LUKS.

```bash
lsblk -o NAME,TYPE,FSTYPE,MOUNTPOINTS
```

It matters here because `/var` holds the Stalwart and Life Hub volumes and copies of
karnataka's etcd snapshots, and [Secrets encryption](home-k3s.md#secrets-encryption-at-rest)
does not protect them if the disk is stolen. If `/var` is not encrypted, add LUKS at the next
reinstall, with TPM2 unlock: this host must start again after a power cut with nobody there.

## Timers

| Unit | Purpose |
|---|---|
| `fleet-osquery-report.timer` | Fleet facts |
| `tailscale-cert-renew.timer` | Tailscale TLS certificate |

## Gotchas

- Do not use `pkill -f <pattern>` over SSH if the pattern also occurs in the SSH
  command line. The command stops your own session.
- `gsettings` over SSH needs `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus`.
- `semanage` cannot write on bootc. Use `chcon` for SELinux labels.
