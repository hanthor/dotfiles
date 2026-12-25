# hive-lite in Kubernetes (tuna-os/hive#378) — runbook

> **Replaced (2026-12-22).** hive-lite's `reef` spoke runs in karnataka's k3s from
> tuna-os/cluster [`apps/hive-lite-reef/`](https://github.com/tuna-os/cluster/tree/main/apps/hive-lite-reef),
> not from the manifests here. `school` still runs as a user unit on karnataka. Do not
> apply these files; the text below is the design from 2026-12-18.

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

1. Set `cpus = 2` under `[sandbox]` in both live spoke configs.
   There is no checked-in copy to edit (code search of tuna-os/hive
   found no `lite/deploy/hive.toml.*`, 2026-12-18; the live configs
   are only on karnataka), so `set-sandbox-cpus.py` in this directory
   is the checked-in, tested form of the change. Merging it applies
   nothing; run it on karnataka as the config owner:

   ```bash
   home-k3s/hive-lite/set-sandbox-cpus.py --check   # report; exit 1 if unset
   home-k3s/hive-lite/set-sandbox-cpus.py           # reef + school, cpus = 2
   home-k3s/hive-lite/set-sandbox-cpus.py --remove  # rollback to unlimited
   ```

   Idempotent, timestamped backup before any write, atomic rename,
   original mode (0600) preserved, ambiguous configs refused rather
   than guessed at; tests in `tests/test_hive_lite_sandbox_cpus.py`.
   This is the per-session CPU limit the quota design assumes
   (2 CPU / 4Gi). It bounds each session, not the aggregate: with
   `max_parallel = 2`/spoke plus reviewer/decider overlap the ceiling
   is roughly 6 sessions × 2 CPU = 12 of karnataka's 32 cores, vs
   unbounded today. The cap applies to sessions started after the
   daemon next reads its config — do not assume hot reload; restart
   the spoke unit at a quiet moment (or let the next restart pick it
   up) and verify a new session container actually carries the limit
   (`podman inspect`) before calling the mitigation live.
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

Nothing below is decided by merging this directory: the manifests
encode the recommended option (P1 + Q2) at `replicas: 0`, so picking
a different option is a small manifest edit before cutover, not a
redo. Per-session 2 CPU / 4Gi is common to every option — it matches
`sandbox.cpus = 2` / `memory_mb = 4096` above.

### 1. Placement

| Option | reef | school | Trade-off |
|---|---|---|---|
| **P1 (recommended)** | karnataka (32c/128Gi) | bihar (16c/64Gi) | One cluster/host failure doesn't take both spokes; load spread. Cost: school's big image-build repos cross bihar's flaky ~3 Mbps bridge for clone/fetch/push, and bihar also hosts the Life Hub. |
| P2 | karnataka | karnataka | No bridge in the loop, one cluster to operate, full 32 cores shared. Cost: single point of failure for both spokes, and hive-lite competes head-on with Konflux/CI on the same node — quota is the only thing between them. |
| P3 | bihar | bihar | Frees karnataka entirely for Konflux/CI. Not recommended: 16 cores for both spokes plus the Life Hub, everything crosses the bridge. |

PVCs are local-path/node-local, so placement pins each spoke's state;
moving later means copying `data_dir`, not rescheduling.

### 2. Quota numbers (namespace totals; sessions stay Pending past this)

| Option | karnataka limits.cpu / requests.cpu | karnataka limits.mem / requests.mem | bihar limits.cpu / requests.cpu | bihar limits.mem / requests.mem | pods (karnataka / bihar) |
|---|---|---|---|---|---|
| Q1 conservative (~⅜ of node) | 12 / 8 | 48Gi / 24Gi | 6 / 4 | 24Gi / 12Gi | 6 / 5 |
| **Q2 proposed (~½ of node, in manifests)** | **16 / 12** | **64Gi / 32Gi** | **8 / 6** | **32Gi / 16Gi** | **8 / 6** |
| Q3 generous (~⅝ of node) | 20 / 16 | 80Gi / 48Gi | 10 / 8 | 40Gi / 24Gi | 10 / 8 |

Reading the numbers: at 2 CPU/session, Q2 on karnataka admits the
daemon plus ~6 concurrent sessions at their limit (2 spokes ×
`max_parallel = 2`, plus reviewer/decider overlap) and leaves the
other half of the node to Konflux/CI, which also outranks sessions
via PriorityClass (`hive-lite-session` = −100). Q1 buys Konflux more
headroom at the cost of sessions queueing Pending during bursts;
Q3 does the reverse and re-creates the 2026-12-18 contention risk in
quota form. Requests are set below limits on purpose: sessions are
bursty (clone/build spikes, idle while the model thinks), so
scheduling on requests packs them while limits cap the blast radius.
All options are reversible after cutover (`kubectl apply` of an
edited quota; no restart, takes effect for new pods).

### 3. Cutover operator

Stop unit → copy state → start in k8s needs host + cluster access;
agents prepare, a person (or Muse with SSH) executes. Also still
open before any cutover, independent of P/Q choice: published,
digest-pinned daemon + runner images, and the session Job launcher
(see `deployment.yaml` header).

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
