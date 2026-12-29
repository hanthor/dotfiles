# Karnataka

The main home workload server and the only server of the home k3s cluster: KubeVirt,
CI, Konflux, Corral and hive-lite. Since late 2026-10 it runs Bluefin, not Talos. The
[Talos page](../archive/talos-home-cluster/karnataka/README.md) is archived.

| | |
|---|---|
| Hardware | AMD Strix Halo APU (32 threads, integrated GPU), 125 GB of RAM |
| Disks | Root NVMe, 912 GB (`/var`): 88% used, 105 GB free on 2026-12-22. Second NVMe, 916 GB (`/var/lib/tuna-ci-scratch`): 42% used |
| OS | Bluefin `ghcr.io/projectbluefin/utah:testing` |
| Tailnet | `karnataka` / `100.66.158.127` |
| Access | `ssh james@karnataka` (passwordless sudo). |
| Dotfiles units | Yes: [`host_vars/karnataka.yml`](https://github.com/hanthor/dotfiles/blob/master/host_vars/karnataka.yml) |

## k3s

k3s v1.36.5+k3s1 is the cluster's only server, with embedded etcd. It runs as a binary in `/var/usrlocal/bin`. It binds to the tailnet IP
only, uses flannel on `tailscale0`, and has traefik and servicelb disabled. The kit is in
[`home-k3s/karnataka/`](https://github.com/hanthor/dotfiles/tree/master/home-k3s/karnataka):
- `install-host.sh` installs k3s.
- `apply-stack.sh` installs KubeVirt v1.9.1, CDI v1.66.1, corral-web, the AMD GPU
  device plugin and Lemonade.

See [Home k3s cluster](home-k3s.md) for the design and the firewalld rules. etcd, snapshots
and the restore steps: tuna-os/cluster
[`docs/control-plane.md`](https://github.com/tuna-os/cluster/blob/main/docs/control-plane.md).

### Workloads (2026-12-22)

"In git" names the repository Flux applies. Change those there, not with `kubectl`.

| Namespace | What | In git |
|---|---|---|
| `corral-vms` | KubeVirt VMs: `messages` (running), `mandelbrot-visual` and `try-tuna-bootc-builder` (stopped), and the `macos-beeper*` disks. **punjab** is gone from here | no |
| `corral` | `corral-web` (VM manager UI) and its Tailscale sidecar | home-cluster |
| `beeper-bridges`, `beeper-mcp` | `rustpush` (iMessage bridge) and the Beeper MCP server | `beeper-mcp`: home-cluster |
| `front-door`, `beale`, `lemonade` | Link page and redirects, course site, AMD LLM server (1 replica wanted, none ready) | no |
| `hive-lite` | hive-lite's `reef` spoke and its agent sessions | tuna-os/cluster |
| `pac-tuna-os`, `pipelines-as-code` | Pull-request checks | `pac-tuna-os`: tuna-os/cluster |
| `default-tenant`, `konflux-*`, `*-service`, `tekton-*` | Konflux builds for utah-packages | placement and admission only: tuna-os/cluster |
| `kueue-system`, `tekton-kueue` | Admission queue for builds and checks | tuna-os/cluster |
| `arc-systems`, `tuna-ci`, `tuna-ci-storage` | GitHub Actions runner scale sets `tuna-ci-24.04`, `tuna-ci-26.04` (max 2 each), `tuna-ci-bihar` (4), `tuna-iso-gpu` (1) | described in tuna-os/cluster, not applied by Flux |
| `flux-system`, `cluster-observer` | Flux, and the health checks | tuna-os/cluster |

Frappe LMS (`lms`) is gone: the namespace no longer exists.

`tailscale serve` (tailnet only):
- `:80` goes to front-door.
- `:443` goes to corral-web.
- `:8443` still points at the removed LMS service.
- `:8444` goes to `127.0.0.1:8080` (RaveBSD books).
- `:13305` goes to Lemonade.
- `:23373` goes to the Beeper MCP server.

## hive-lite

[hive-lite](https://github.com/tuna-os/hive-lite) maintains the `tuna-os` repositories.
- **school** runs as the user unit `hive-lite@school`, configured in
  `~/.config/hive-lite/school/hive.toml`. Its agent sessions are podman containers.
- **reef** runs in the cluster (namespace `hive-lite`); its sessions are Jobs.

The [hives](hives.md) it replaced do not run here any more.

## Notes

- **Disk:** `/var` is the tight disk; keep at least 100 GB free. The kubelet, container
  images and new local volumes use the second NVMe, so Kubernetes does not notice when
  `/var` fills up. Host timers do (`hive-lite-headroom`, `hive-lite-trim-cargo`).
- The second NVMe also holds etcd. Heavy writes there have restarted k3s.
- **Tailscale DNS warning** ([#354](https://github.com/hanthor/dotfiles/issues/354)): the
  symptoms match a false positive in Tailscale before 1.100; confirm on the host with the
  [read-only checks](../roles/tailscale.md#cant-reach-the-configured-dns-servers) before
  changing tailnet DNS or restarting `tailscaled`.
