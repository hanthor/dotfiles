# hive-lite in Kubernetes (tuna-os/hive#378) — runbook

Status 2026-12-18: **prepared, not deployed.** Nothing here runs until
the gates below are met. `namespace.yaml` is safe to apply as-is (it
only creates the namespace, quota, limits and PriorityClasses);
`deployment.yaml` ships `replicas: 0`.

## Why

hive-lite runs as systemd user units on karnataka (reef + school),
spawning agent sessions as rootless podman containers on the host.
2026-12-18: 67 pi processes, load 66–115 on 32 cores, node CPU 114%,
Konflux build pods killed by node pressure. No ResourceQuota can
contain host processes; the sessions must become pods (or at minimum
live inside one quota-bounded cgroup).

## Facts that shape the design (verified 2026-12-18)

- Sessions already run in rootless podman sandboxes (crux
  `PodmanLauncher`, `--cap-drop=all`, read-only rootfs, pids limit)
  with `sandbox.memory_mb = 4096` — but **neither spoke config sets
  `sandbox.cpus`**, although the code supports it
  (`lite/config.go` `Sandbox.CPUs` → `spec.CPUs`). Per-session CPU is
  currently unlimited, and aggregate session CPU/memory is unbounded
  because rootless podman cgroups sit under the user slice, outside
  both k8s accounting and the daemon unit's `MemoryMax=4G`.
- The daemon is one Go binary (`~/.local/bin/hive-lite`), state in
  SQLite (`hive.db`, WAL, single writer) plus repo mirrors/worktrees
  under `data_dir`. Config per spoke:
  `~/.config/hive-lite/<spoke>/{hive.toml,env,gh-app-key.pem}` (0600).
- There is no published daemon image, and the sandbox runner image is
  `localhost/hive-lite-runner:poc`. Both must be published and
  digest-pinned before a Deployment can run.
- Governor caps already bound concurrency in software
  (`max_parallel = 2`/spoke, `max_open_prs = 3`/repo) — k8s quota is
  the hard backstop when software caps, retries and reviewer/decider
  overlap add up, not a replacement for them.

## Immediate mitigation (before any k8s move, host-side)

1. Set `cpus = 2` under `[sandbox]` in both live spoke configs
   (`hive.toml.reef`, `hive.toml.school`) and in
   `lite/deploy/hive.toml.{reef,school}` in tuna-os/hive. This is the
   per-session CPU limit the quota design assumes (2 CPU / 4Gi).
2. Verify where session cgroups actually land before trusting any
   unit-level cap: `cat /proc/<pi-pid>/cgroup` on karnataka. If they
   are under `user.slice` (expected for rootless podman), a
   `CPUQuota=` drop-in on `hive-lite@.service` will **not** contain
   them; cap at the slice that actually parents them, or rely on
   (1) plus governor caps until sessions are pods.

## Target design

- Namespace `hive-lite` per cluster; `namespace.yaml` (karnataka
  numbers) or `quota-bihar.yaml` (~50% of node cores, LimitRange
  defaults 2 CPU/4Gi per container, sessions at PriorityClass
  `hive-lite-session` = −100 so Konflux/CI and the daemon preempt
  them, never the reverse).
- One Deployment per spoke (`deployment.yaml` template), `Recreate`,
  state on a local-path PVC, config as ConfigMap, env + GitHub App
  key as a Secret created out of band (never in git).
- Sessions as Jobs/pods launched by the daemon: needs a Kubernetes
  launcher in crux/hive-lite (the real code work of #378) with a
  namespace-scoped Role (jobs/pods create/get/list/watch/delete in
  `hive-lite` only), per-Job requests/limits from `[sandbox]`
  (`cpus`, `memory_mb`), worktree on the state PVC (RWO = same node,
  fine on single-node k3s), proxy reachable from session pods, and
  the existing zero-credentials-in-sandbox invariant preserved.
  Alternative spike: nested rootless podman inside the daemon pod —
  contains aggregate load via the pod cgroup but needs userns/fuse
  plumbing and keeps sessions invisible to the scheduler; only as a
  stopgap if the Job launcher stalls.
- Node accounting: set kubelet `kube-reserved`/`system-reserved` in
  each cluster's k3s config so scheduler math matches reality once
  host workloads are gone.

## Decision gates (owner: James)

1. **Placement**: reef on karnataka + school on bihar (recommended:
   one cluster failure doesn't take both spokes; bihar's flaky
   ~3 Mbps bridge is the cost — school's repos are the big image
   builds), or both on karnataka. PVCs are node-local, so this pins
   each spoke.
2. **Quota numbers**: proposal is per-session 2 CPU/4Gi, namespace
   ~50% of node cores (see manifests). Confirm or adjust.
3. **Cutover operator**: stop unit → copy state → start in k8s needs
   host + cluster access; agents prepare, a person (or Muse with
   SSH) executes.

## Cutover (per spoke, once gates pass)

1. `kubectl apply -f namespace.yaml` (+ `quota-bihar.yaml` on bihar).
2. Create Secret + ConfigMap from the live spoke config; adapt paths
   in `hive.toml` (`data_dir`, `key_file`, sandbox image/engine).
3. Drain: set governor to advisory / let in-flight runs finish;
   `systemctl --user stop hive-lite@<spoke>`.
4. Copy state (`data_dir`: hive.db + mirrors + work) onto the PVC;
   verify `hive-lite status` against the copied DB.
5. Scale Deployment to 1; verify task pickup (one actionable issue
   claimed, session pod Running with limits, PR opened).
6. Watch host load + Konflux under full session load; quota should
   keep sessions Pending rather than the node thrashing.

Rollback: scale Deployment to 0, `systemctl --user start
hive-lite@<spoke>` (host state is untouched until cutover is declared
good; if the k8s daemon claimed work, let it finish or hand beads
back via the DB copy — never run both daemons on one hive.db).

## Acceptance (from hive#378)

- [ ] reef running in k8s, picking up and completing tasks
- [ ] sessions are pods with limits; namespace quota enforced
- [ ] host load bounded under full session load; Konflux no longer
      node-pressure-killed
- [ ] school placed per owner decision
- [ ] rollback documented (above) and tested
