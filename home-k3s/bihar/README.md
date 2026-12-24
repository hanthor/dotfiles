# bihar: agent node of karnataka's k3s cluster (since 2026-12-19)

James, 2026-12-19: "We can backup bihar and then join it to cluster and re add
the workloads" and "Bihar has a lot of storage let's make use of it".

- **Joined** as a k3s agent (v1.36.5+k3s1) over Tailscale: `/etc/rancher/k3s/config.yaml`
  has `server: https://100.66.158.127:6443`, `token-file`, `node-ip`, `flannel-iface: tailscale0`.
  The unit is `/etc/systemd/system/k3s-agent.service`. The kubelet binds all addresses: k3s's
  agent tunnel reaches it on loopback (`kubectl logs/exec` got EOF when it bound the tailnet IP only).
- **Firewall on bihar:** `tailscale0` is in zone `tailnet` (ssh, 8472/udp VXLAN, 10250/tcp kubelet);
  `trusted` has sources 10.42.0.0/16, 10.43.0.0/16, 10.88.0.0/16. The LAN zone (`public`) has none of these ports.
- **tailscaled** runs with `TS_DEBUG_FIREWALL_MODE=iptables` (drop-in copied from karnataka). In `auto`
  mode it wrote nft-only rules that `iptables-save` cannot parse, which broke k3s's network-policy sync.
- **Re-added workloads**, pinned to bihar with static local PVs over `/var/lib/bihar-volumes/<ns>_<pvc>`:
  `life` (Life Hub: frappe, db, redis, fern, mcp-public, backup CronJob), `identity` (Stalwart),
  `home-proxy`. Their Tailscale state volumes were restored as-is, so they kept their tailnet identities.
  Downtime 12:56-13:05 UTC.
- **Not re-added:** KubeStellar (its1/wds1, kubeflex, OCM hub). Its control planes hard-code the
  10.96.0.0/12 service range and this cluster uses 10.43.0.0/16; it had no BindingPolicies.
  `corral-vms/mandelbrot-visual` was a duplicate of karnataka's stopped VM. The ARC runner set
  `tuna-ci-bihar` is still to re-add (karnataka's ARC controller).
- **Backups:** `/var/backups/bihar-pre-join` on bihar (old server state `rancher-k3s-server-state`,
  `/etc/rancher/k3s`, volumes, images.tar, MariaDB dumps, k3s binary, manifests); an off-host copy
  without the VM disk is in `~/backups/bihar-pre-join-20261219` on karnataka.
- **Rollback to a standalone bihar:** stop and disable `k3s-agent`, move `rancher-k3s-server-state` back to
  `/var/lib/rancher/k3s` and `etc-rancher-k3s-live` back to `/etc/rancher/k3s`, `systemctl enable --now k3s`.
- **Storage use:** `../registry-cache/` (pull-through image cache, 800Gi on bihar) and Tekton pods
  prefer bihar (`../pac-tuna-os/tekton-prefer-bihar.sh`).
- **Taint** `tuna-os/slow-link=true:NoSchedule` on bihar (2026-12-19 13:30): only workloads meant for
  bihar land there: life/identity/home-proxy, registry-cache zot, the tuna-ci-bihar runners and Tekton
  pods (via config-defaults). Without it, karnataka workloads drifted to bihar on restart, where their
  `localhost/` images do not exist. Remove with `kubectl taint node bihar tuna-os/slow-link-`.
- **karnataka's datastore is embedded etcd** since 2026-12-19 13:38 (`cluster-init: true` in
  karnataka's /etc/rancher/k3s/config.yaml). kine/SQLite crashed k3s twice in 10 minutes under the
  CI write load ("Transaction commit failed"). The old SQLite file is `state.db.migrated`; a
  consistent copy and the server TLS/token are in `/var/backups/k3s-karnataka/`. etcd snapshots go
  to `/var/lib/rancher/k3s/server/db/snapshots` (k3s default: every 12 h, keep 5).
