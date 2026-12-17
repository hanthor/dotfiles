# Self-hosted CI runners for tuna-os — plan

Status: **plan, not yet executed** (2026-12-17). James approved writing this
down in dotfiles so the work can proceed in phases. Nothing here is deployed
by this document.

## Problem

tuna-os CI on GitHub-hosted runners clogs in bursts:

- Real waiting runs peaked at **97 (2026-12-13)** and **96 (2026-12-16)**,
  and hit **66 on 2026-12-17 11:22 EST**. Peaks clear overnight; the pain is
  daytime latency, not a permanent backlog.
- The waiting runs are **mostly fresh** (84 of 96 under 1 h old at the
  2026-12-16 peak) and a sweep that day found **zero superseded PR runs**.
  This is genuine demand, not stale-run cruft; killing stale runs cannot
  fix it (a verified-dead sweep cancelled exactly 1 run).
- Only **~11–21 runs execute at once** org-wide in queue-watch surveys —
  the hosted concurrency ceiling. Everything else queues behind it.
- tunaOS scheduled image builds routinely wait **12–19 h** before starting.
- The org has **zero self-hosted runners registered** (checked 2026-12-17);
  almost every workflow is `ubuntu-latest` / `ubuntu-24.04` / `ubuntu-26.04`
  / `ubuntu-slim` (4-core hosted runners with slow disks).

Meanwhile karnataka is a 32-thread / ~128 GB Framework Desktop running k3s,
and bihar is a 24-thread / 64 GB box. One karnataka is worth roughly eight
hosted runners on CPU alone, before local cache and disk speed. James's
direction (2026-12-17): self-host and rip through it, in phases, with the
plan written down here.

Note: [Karnataka](../servers/karnataka.md) records ARC scale sets
(`tuna-ci-24.04`, `tuna-ci-26.04`, `tuna-iso-gpu`) in namespaces
`arc-systems` / `tuna-ci` as of 2026-11-18, yet the org shows no registered
runners on 2026-12-17. Phase 0 must reconcile this: are those scale sets
dead, repo-scoped, or registered under a different account/org? Reviving a
working install beats a fresh one; assuming either way without checking
would be a mistake.

## What we measure today, and the retrospective baseline

**Already measuring:** the CI queue watch (every 30 min since 2026-12-10)
logs active / real-waiting / phantom counts and the oldest real wait, with
per-check survey JSON. That is how the peaks above are known. The 9 phantom
runs from 2026-12-07 hold no runners and are excluded from real counts.

**Not measuring:** runner-minutes or queue wait per workflow. James requires
before/after measurements for CI-velocity claims, so this plan treats
instrumentation as phase 0, not an afterthought.

**Retrospective baseline (2026-12-17, GitHub API):** completed runs created
since 2026-12-10 for the 8 heaviest repos, capped at the 300 most recent
completed runs per repo (2,335 runs sampled; Tavern 291, tuna-mail 244 —
the rest hit the cap, so this is a recent-window sample, not a full week
for busy repos). Duration = `updated_at − run_started_at` (wall time of the
run, including any in-run queueing and parallelism; it is **not**
runner-minutes). Run-level queue wait (`run_started_at − created_at`) is
near-useless: median and p90 are both 0 min because GitHub stamps
`run_started_at` when the run is created/accepted in most cases; only 15 of
2,335 runs show >1 min, max 455 min (tuna-desktop `ci`). **Queue wait must
be measured per job** (`jobs[].started_at − jobs[].created_at`), which the
current watch does not collect.

| Repo | Runs sampled | Sum of run wall time | Heaviest workflows (median / p90 wall) |
|---|---|---|---|
| tuna-desktop | 300 | ~16,147 min | `ci` n=232, 45 / 128 min |
| tunaos-packages | 300 | ~9,331 min | Package Factory PR n=34, 3 / 83 min; Lint n=63, 11 / 17 min |
| tuna-mail | 244 | ~7,091 min | Build - Android n=54, 42 / 121 min; Quality n=55, 17 / 81 min |
| escape-hatch | 300 | ~5,584 min | E2E nightly n=41, 53 / 88 min; PR n=51, 9 / 58 min |
| gtk-office-suite | 300 | ~3,657 min | (waiting-heavy: Render parity, CI, Mandelbrot, GUI Tests) |
| spindle | 300 | ~3,206 min | CI n=47, 34 / 51 min; Matrix compliance n=52, 20 / 53 min |
| tunaOS | 300 | ~2,473 min | (waiting-heavy: Image installer, Ratchet, Live Overlay) |
| Tavern | 291 | ~630 min | small; actions-security is the waiting-visible one |

Raw sampled data (all 2,335 runs with timestamps) is saved alongside this
plan in `ci-runners-baseline-2026-12-17.json` so it never has to be
re-gathered; methodology and limits are recorded in that file too.

Caveats, honestly: the 300-run cap biases toward the last few days; wall
time double-counts parallel jobs and includes queueing inside a run;
cancelled runs are included in "completed". Treat these as orders of
magnitude for migration order, not as the before/after yardstick. The
yardstick is phase 0 instrumentation: per-job queue wait and duration,
aggregated daily by repo/workflow/event, kept for at least a week before
each phase's gate is judged.

## Goals / non-goals

Goals:

- Trusted tuna-os CI starts in minutes, not hours, during daytime bursts.
- Image builds stop waiting 12–19 h for a runner.
- CI capacity is capped and pausable so it never crowds out James's work,
  the Hives, or Konflux on karnataka.
- Every phase proves itself with before/after queue-wait and wall-time
  numbers before the next phase starts.

Non-goals:

- Replacing GitHub Actions as the CI system (workflows stay; only
  `runs-on` changes).
- Running untrusted fork-PR code on home hardware in containers (see the
  security line — that is a later, VM-isolated phase or never).
- Moving Konflux or the Hives; CI shares karnataka under quota, it does
  not displace them.
- Punjab: killed 2026-12-16, not coming back, not part of this plan.

## Architecture

- **Actions Runner Controller (ARC)** on karnataka's existing k3s, in the
  existing `arc-systems` / `tuna-ci` namespaces if the recorded install is
  revivable, otherwise a fresh Helm install pinned by version in dotfiles
  (`home-k3s/karnataka/`), same as the rest of the stack.
- **Ephemeral runners only**: one job per runner pod, pod deleted after.
  No long-lived runner accumulating state, caches, or credentials.
- **Scale sets by class**, label-routed, e.g.:
  - `tuna-ci-small` — lint/unit/docs, 2 CPU / 4 GiB requests, high max.
  - `tuna-ci-large` — builds/tests, 8 CPU / 16 GiB, low max.
  - `tuna-ci-image` — image/installer builds, biggest requests, max 1–2,
    scheduled-window friendly.
  (Exact sizes are a phase-1 tuning decision, measured, not guessed here.)
- **Runner groups** in the tuna-os org restrict which repos may use which
  scale set; default group stays GitHub-hosted. A repo opts in explicitly.
- **Storage on scratch, never root.** karnataka root was last read at 90%
  full; runner workspaces, image layers, and caches go on the scratch NVMe
  (`tuna-ci-storage` / tuna-ci-scratch) with a size cap and GC. Disk
  pressure must evict CI first, never the Hives.
- **Local cache/registry**: a pull-through cache and the existing internal
  registry pattern (as Konflux uses) so image builds stop re-pulling the
  world over the home link; `actions/cache` can stay for small stuff, but
  big layers belong in the local registry.
- **Auth**: ARC authenticates to GitHub with a GitHub App (org-level,
  least privilege: Actions + administration for runner registration only),
  key stored in Bitwarden and delivered like other fleet secrets — never
  in git, never pasted in chat. A PAT is the fallback, not the plan.
- **Kill switch**: scale-to-zero per scale set (`kubectl scale` / ARC
  `minRunners: 0, maxRunners: 0`) plus a documented "CI off" procedure.
  James can always reclaim the box in one command; workflows then queue on
  GitHub or fall back per the label variable below.

## The security line (non-negotiable)

tuna-os repos are public. A self-hosted runner executing a fork PR runs a
stranger's code. On karnataka that code would sit next to the Hives and
Konflux. Therefore:

- **Phase 1 is trusted code only**: pushes to `main`, merge-queue runs,
  internal-branch PRs (same-repo branches), and scheduled workflows.
  **Fork PRs stay on GitHub-hosted runners.** Workflow routing must key on
  event + head-repo, not just repo, so a fork PR can never land on
  `tuna-ci-*` even in an opted-in repo.
- **No secrets on self-hosted jobs beyond what the job needs**, and
  signing/publishing jobs stay hosted until separately reviewed. Ephemeral
  pods, no host mounts, no privileged containers, no docker socket, network
  policy denying access to tailnet/cluster-internal services except the
  cache/registry endpoints.
- **Root/KVM/kernel tests never get karnataka container host access.**
  Those belong to the tuna-desktop throwaway-VM runners
  (kubevirt-actions-runner, fresh VM per job, max 2–3 concurrent) — that
  isolation line already exists and this plan does not weaken it.
- **Phase 2 (fork PRs) only behind VM isolation**: fresh throwaway VM per
  job, no credentials, egress-restricted. If that cannot be proven, fork
  PRs stay hosted permanently — that is an acceptable end state, since
  trusted work is most of the runner-minutes.

## Resource caps — don't crowd the box

- Namespace ResourceQuota + LimitRange on `tuna-ci`: total CPU/memory cap
  for CI as a whole, so scale sets cannot collectively eat the machine.
  Starting proposal to tune with James: CI capped at ~16 of 32 threads and
  ~64 GiB, leaving half the box for his work, Hives, and Konflux; image
  scale set additionally time-boxed if needed.
- PriorityClasses: Hives/Konflux/James's work above CI; CI pods are
  preemptible and first to evict under disk/memory pressure.
- Konflux coordination: Konflux restarts gently and resource-capped per
  James (2026-12-17); CI and Konflux quotas must be set together so their
  sum leaves headroom. One of them pausing must not require reconfiguring
  the other.
- Bihar: 24 threads / 64 GB, currently behind a ~3 Mbps point-to-point
  link, which makes it compute-only today. **That constraint is
  temporary**: James will be back at the machines' physical location next
  week (week of 2026-12-21) and can move bihar onto the same link as
  karnataka. Once relocated and the link re-measured, bihar becomes a
  full second runner host — same ARC scale sets, quotas, and security
  line — roughly doubling self-hosted capacity (56 threads total) and
  giving CI somewhere to go when karnataka is busy or down. Until the
  move is proven, keep bihar to checkout-light jobs or out entirely.

## Phases, with measurement gates

Each phase: entry criteria → work → exit gate measured against the phase-0
baseline (per-job queue wait median/p90, run wall time, runner-minutes,
peak waiting count from the queue watch). No gate, no next phase.

### Phase 0 — measure and reconcile (no runners yet)

- Add per-job timing collection to the queue watch (or a sibling daily
  job): for completed runs in the top repos, record job queue wait and
  duration by repo/workflow/event. Keep API use economical (sample or
  incremental by run id).
- Reconcile the recorded ARC install vs zero registered runners; document
  what actually exists on karnataka (needs SSH access, see blockers).
- Disk: confirm scratch headroom and root cleanup plan before adding CI
  storage consumers.
- Exit gate: ≥7 days of per-job baseline for top workflows; ARC state
  known; disk headroom proven.

### Phase 1 — trusted CI on karnataka

- ARC (revived or fresh) with `tuna-ci-small` + `tuna-ci-large`, quotas,
  PriorityClasses, kill switch, GitHub App auth.
- Migrate in waiting/wall-time order, label opt-in per workflow, trusted
  events only: tuna-desktop `ci` (internal/merge-queue), spindle CI +
  Matrix compliance, gtk-office-suite CI/Render parity, escape-hatch PR,
  tunaos-packages Lint/Package Factory, Tavern actions-security.
  Use the existing `vars.ACTIONS_RUNNER_LABEL` pattern where present so a
  repo can fall back to hosted by flipping one variable.
- Exit gate: ≥1 week with median queue wait for migrated workflows in
  single-digit minutes during bursts, no Hives/Konflux/James-work
  degradation reported, peak org waiting count materially down vs
  baseline, kill switch exercised once for real.

### Phase 2 — image builds + demand cuts

- `tuna-ci-image` scale set; tunaOS Image installer / Live Overlay /
  Build workflows (trusted/scheduled) move over; local registry/cache
  proven by pull-time measurements.
- Demand cuts as complement, not substitute: `concurrency` groups with
  cancel-in-progress on PR workflows, path filters (docs don't build
  images), fast required checks vs slow on-merge/nightly suites,
  merge-queue batching so ten Hive PRs test as a batch, staggered
  schedules so nightly builds don't collide.
- Exit gate: image builds start within ~1 h of schedule (from 12–19 h),
  measured over ≥1 week; demand-cut workflows show reduced runner-minutes
  at equal coverage.

### Phase 3 — fork PRs behind VM isolation (optional)

- Only via throwaway-VM runners, egress-restricted, no secrets; security
  review of the isolation before any fork code runs.
- Exit gate: isolation proven (escape/network tests), then a canary repo.
  Skipping this phase forever is fine.

### Phase 4 — bihar as full second runner host

- Entry: bihar physically moved onto karnataka's link (James, week of
  2026-12-21) and link throughput/latency re-measured and recorded here.
- Same ARC install, scale sets, quotas, PriorityClasses, kill switch, and
  trusted-only security line as karnataka; runner groups span both hosts
  so jobs land wherever capacity is free. Image scale set may prefer
  karnataka (local registry/cache) until bihar has its own cache.
- Exit gate: ≥1 week with bihar taking a material share of trusted jobs
  at queue waits no worse than karnataka-only, no link saturation
  affecting the household/Hives.

## Risks

- **Disk pressure**: root at 90% last reading; CI layers/caches are
  exactly the kind of growth that filled Punjab. Scratch-only storage,
  caps, GC, evict-CI-first are requirements, not tuning.
- **Noisy neighbor**: CI vs Hives/Konflux/James's desktop work on one box.
  Quotas + priorities + kill switch mitigate; phase gates check for
  degradation explicitly.
- **Runner image maintenance**: `ubuntu-24.04`-equivalent images must be
  built, patched, and kept close enough to hosted that workflows don't
  break subtly (tool versions, KVM availability, docker/buildah presence).
  Pin and renovate like everything else.
- **Auth/secrets**: ARC's GitHub App key is a high-value credential;
  Bitwarden delivery, least privilege, rotation procedure documented.
  Job-level secrets exposure is bounded by the trusted-only line.
- **Home link / power**: self-hosted CI inherits home uptime. The
  `ACTIONS_RUNNER_LABEL` fallback to hosted runners is the escape hatch;
  required checks must not hard-depend on karnataka being up until phase
  1 proves reliability.
- **GitHub terms**: self-hosted runners on public repos are allowed;
  using them for anything but the repo's own CI is not. Keep it clean.

## Open decisions for James

1. **Core cap**: is ~16 threads / ~64 GiB for CI the right starting
   ceiling, given his current karnataka workload + Konflux?
2. **Bihar timing**: phase 4 assumes the relocation next week; confirm
   after the move whether bihar joins immediately or after karnataka
   proves out.
3. **Fork-PR phase**: pursue VM-isolated fork CI (phase 3) or leave fork
   PRs hosted permanently?
4. **Image-build window**: any hours CI should stay off the box entirely?

## Blockers

- **SSH access**: Muse's key is not yet on karnataka (Punjab, which held
  it, was killed 2026-12-16; password login was rejected 2026-12-17).
  Phase 0 reconciliation and all on-host work wait on James adding the key
  to `james@karnataka` `~/.ssh/authorized_keys`. **The physical-access
  window next week is the moment to do this** — install the key on
  karnataka and bihar, move bihar onto the good link, and check both
  disks in the same visit.
- **Disk cleanup** on karnataka root before CI storage lands.
- **GitHub App creation** for ARC (James creates; Muse wires) — same
  pattern as the Konflux app, key via secure handoff/file, not chat.
