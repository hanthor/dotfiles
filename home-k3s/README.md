# home-k3s/ — host kits for the home k3s cluster

karnataka is the server and bihar an agent of one k3s cluster since 2026-12-19. This
directory holds host files. What runs on the cluster is in
[tuna-os/cluster](https://github.com/tuna-os/cluster) and the private
`hanthor/home-cluster`, applied by Flux: change it there.

`karnataka/config.yaml` matches the host (2026-12-22), except `secrets-encryption`: that
needs the [manual activation](../docs/src/servers/home-k3s.md#secrets-encryption-at-rest).

- `bihar/`: the **former separate server**: k3s, firewall, `reset-k3s.sh`, KubeStellar notes.
  Do not run its `install-host.sh` or `reset-k3s.sh` on bihar now.
- `karnataka/`: k3s, `apply-stack.sh` (KubeVirt, CDI, corral-web, AMD GPU plugin,
  Lemonade), front-door, and Frappe LMS (removed from the cluster). Secrets (for example `Secret/lms-secrets`)
  are created out of band and are never stored here.
- `karnataka/konflux-prod/`: Konflux production wiring (Cloudflare Tunnel webhook
  ingress, dex GitHub OIDC for maintainers, tenant quotas, succeeded-pod janitor).
  Partly in use, partly replaced; see its README.
- `hive-lite/`: the first design for hive-lite in Kubernetes, replaced by tuna-os/cluster
  `apps/hive-lite-reef/`.

Handbook: [docs/src/servers/home-k3s.md](../docs/src/servers/home-k3s.md),
[bihar](../docs/src/servers/bihar.md), [karnataka](../docs/src/servers/karnataka.md).
