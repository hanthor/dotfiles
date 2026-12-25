# Self-improving repo: bots, agents and guardrails

This repo is edited by bots. Machines with the fleet update timer enabled pull
`master` and apply configuration with sudo. A bad merge can therefore reach
those machines unattended. Executable fleet changes require owner review.

## Who changes what

| Actor | What it does | Merges by itself? |
|---|---|---|
| **Renovate** | minor/patch/digest bumps (pi npm deps, Go, GitHub Actions), weekly lockfile maintenance | yes, once CI is green |
| **Renovate** (cluster) | image/chart bumps in `talos-k8s/`, grouped weekly, label `deploy-needed` | **no** — manifests are applied by hand, so a merge would only make git lie about the cluster |
| **Renovate** (units) | the pinned `ccleft` commit in `units/omp.sh` and the font releases in `units/fonts.sh` and `units/bluefin.sh`, weekly | **no**, `units/` needs the owner's review |
| **Hive** | **Off since December 2026**, see [Hives hosting](servers/hives.md). Its workflow and labels below still exist but no Hive opens PRs here | n/a |
| **You** | review onboarding and other owned changes | admin bypass is available, but onboarding uses a PR |

## The gate

Three pieces, and none of them trusts the PR itself:

1. **Branch protection on `master`**: required checks `lint`, `python`,
   `tests`, `justfile`, `broker`, `deps-guard`,
   `osquery-smoke (ubuntu-24.04)` and `osquery-smoke (ubuntu-24.04-arm)`, plus
   **code-owner review**. Admins can bypass, so your own pushes still work. The
   obsolete AWS `tofu` check was removed with the AWS retirement; its
   configuration is archived at
   [`dcbbfbc`](https://github.com/hanthor/dotfiles/tree/dcbbfbc/aws).
2. **[`.github/CODEOWNERS`](https://github.com/hanthor/dotfiles/blob/master/.github/CODEOWNERS)**
   is deny-by-default (`* @hanthor`). The paths carved out are the ones that
   never run on a fleet machine: `docs/`, `*.md`, `tests/`, `talos-k8s/`, pi
   skill text, and dependency manifests. `.github/` is always owned, so nobody
   can loosen the gate from inside a PR.
3. **[`agent-automerge.yml`](https://github.com/hanthor/dotfiles/blob/master/.github/workflows/agent-automerge.yml)**
   queues GitHub auto-merge on every Hive PR. It runs from `master`'s copy
   (`pull_request_target`), never checks out PR code, and labels PRs that touch
   owned paths `needs-human`, with a comment listing the paths.

`deps-guard` lets Renovate change **versions** in `roles/pi/files/package.json`
but fails if a PR adds or removes a dependency. The manifest is tracked by
repository automation; the `omp` unit copies `roles/pi/files/skills/` and
installs OMP plugins separately. It does not run `npm install` from this
manifest on fleet machines.

Secret scanning and push protection are enabled on the repository, so GitHub
blocks pushes that contain a recognised credential.

## Day to day

- Nothing to do for docs, tests or dependency bumps. They merge once green.
- Review anything labelled `needs-human` (Hive) or `deploy-needed` (Renovate,
  cluster). Nothing sends a digest of them; check the labels on GitHub.
- To let the Hive merge more, carve the path out in CODEOWNERS (and mirror it
  in `agent-automerge.yml`'s comment logic). Only do that for paths that never
  execute on the fleet.

## Hive configuration

The Hives are off. For their old files and edit procedure, see the
[Hive operations guide](cluster/hive.md).
