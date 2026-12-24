# secret-broker

Tailnet identity secret broker for [QR secret onboarding (#49)](https://github.com/hanthor/dotfiles/issues/49).
Design: [`docs/src/qr-onboarding.md`](../../docs/src/qr-onboarding.md).

Delivers a new/re-aligned machine its first secrets over the tailnet, authorized
by the machine's **unforgeable tailnet identity** plus an **operator approval**
that mirrors the Tailscale device-approve you already do on your phone. No master
password on the new box; no secret ever travels in a QR.

## Verification status

- `go build` + `go vet` clean; the security-critical gating logic is **unit-tested**
  (`broker_test.go`, `handler_test.go`, deny-paths) and passing; guarded in CI.
- **Verified live end-to-end** once with `-source=stub`, on the since-retired
  `matrix` VPS: real WhoIs identity gating, `tag:fleet` admission, operator
  approval, secret delivery, and the deny-paths (untagged → 403, non-admin → 403),
  all over the real tailnet.
- The `-source=bw` (regular Bitwarden vault) path is compile + unit tested. **The
  live run with real secrets is pending the owner steps** (runbook steps 1 and 2:
  the collection, the scoped account and the tailnet approval).
- The client is a **manual, opt-in** `just` recipe. It is deliberately **not**
  wired into `just apply`/onboarding, so an untested bug here cannot break fleet
  onboarding.

## How authorization works

Every request is resolved to the caller's *verified* identity via
`LocalClient().WhoIs(remoteAddr)` — the WireGuard-authenticated peer, never
anything the caller asserts. Then:

1. **Admission** — the caller must carry an ACL tag (default `tag:fleet`). Coarse:
   every fleet node has it, so it gates reachability, not which secrets you get.
2. **Authorization by `StableNodeID`** — the coordination-server-assigned, un­forgeable
   node id. We never key on hostname: Phase 0 sets `--hostname=<name>` and it is
   user-settable, so a node could claim to be `bihar`. Hostname is display-only.
3. **Race-free pairing** — an unknown eligible node's request is *queued*
   (`202 pending`) with a fingerprint. The operator approves that **specific
   StableID** (`POST /v1/admin/approve?id=…`, admin-gated). We never auto-approve
   "the next node within a window" — `tag:fleet` is broadly held, so a time-only
   window is a race; identity-bound approval is not.
4. **Least privilege** — an authorized node receives only the secrets its policy
   lists (plus shared defaults), fetched from the regular Bitwarden vault (`bw`).

## Endpoints

| Method | Path | Who | Purpose |
|--------|------|-----|---------|
| GET | `/v1/secrets` | any `tag:fleet` node | request secrets; `200` if approved, `202` if pending, `403` if untagged |
| GET | `/v1/admin/pending` | admin StableID | list queued requests (stableID, hostname, fingerprint) |
| POST | `/v1/admin/approve?id=<stableID>` | admin StableID | approve a specific node |
| GET | `/healthz` | any | liveness |

## Secret source & blast radius

`-source=bw` reads from the **regular Bitwarden vault** via the `bw` CLI (Secrets
Manager is a paid add-on and is intentionally not used). The broker holds a
`BW_SESSION`; if a `bw` command fails while `BW_PASSWORD` is set, it re-unlocks
once and retries, so an expired session self-heals unattended. It runs `bw` with
`BW_NOINTERACTION=true`, so a locked vault fails instead of prompting, and it
never issues an empty value: if it cannot read a secret, the request gets a `502`.
`bw get` reads a
local cache, so the broker runs `bw sync` before serving each request: items
added to the collection and rotated values are picked up with no manual step. If
the sync fails (Bitwarden unreachable), it logs `bw sync failed` and serves the
cached values, which may be old. Each `policy.json` ref names a `bw` item + which
part to read (`notes`/`password`/…).

**Blast radius — stated plainly:** unattended `bw` means a **standing master
password lives on the broker host**, and the broker can read everything its `bw`
account can. Compromising the broker host compromises that. Shrink the *read*
scope (the part that matters) **for free**: put the
onboarding secrets in a dedicated **collection** inside a Bitwarden **free
organization** (2 users, up to 2 collections) and give the broker a **member
account assigned to only that collection**. Then the broker — and a compromise of
it — sees only the onboarding collection, not your whole vault. (Read-only per
collection is nice if your tier offers it, but the guarantee that matters is the
account being scoped to the one collection — true on the free tier regardless.)
Run it on a trusted, minimal, always-on host and treat the host as sensitive.
`-source=stub` returns placeholders for local testing.

### Where to run it

As a systemd unit (`deploy/secret-broker.service.example`) on an always-on host
that has systemd:

- **karnataka (target).** Run it on the Bluefin host itself, not as a pod. k3s
  runs there too, but the unit does not depend on it, so the broker stays up when
  the cluster is down. It does go down with the machine.
- **spindle (fallback).** The Oracle VM, outside the home network. It also serves
  public traffic, so it is a more exposed place for a standing master password.
  The broker itself listens on the tailnet only.

A bootstrap-of-trust broker should not depend on the thing you are often
bootstrapping access *to*. That is why the in-cluster template
(`deploy/secret-broker.k8s.yaml` and `Dockerfile`) is not the recommended path: it
is untested, has no published image, and the image would need the `bw` CLI.

## Build

```bash
cd tools/secret-broker
go build .
# tailscale.com pulls a big dep tree (gvisor, wireguard-go). If /tmp is a small
# tmpfs, point Go's scratch at a bigger disk:  GOTMPDIR=$HOME/.cache/gotmp go build .
go test ./...    # runs the deny-path gating tests
```

## Client recipes (manual, opt-in)

From the repo root (`BROKER_URL` overrides the default `http://secret-broker:8080`):

```bash
# On the NEW node — request secrets (prints your fingerprint + status):
just broker-request

# On your ADMIN node (a StableID in the broker's -admins list) — see & approve:
just broker-pending
just broker-approve <stableID>     # verify the fingerprint matches first

# Print this node's own StableID (to compare against the pending list):
just broker-myid
```

## Operator runbook

Live steps that must be done by hand (they can't be run from an automated
session — they mint credentials and touch your Tailscale/BW tenancy):

1. **Scoped Bitwarden account (owner).** In the web vault, create a Bitwarden
   **free organization** (2 users, up to 2 collections) with a **collection**
   `fleet-onboarding`, and move the onboarding items into it. Create a second
   account that is a **member of only that collection** (it sees nothing else,
   which is the blast-radius guarantee; read-only on top if your tier allows).
   Store its email and master password in your own vault as `secret-broker-bw`.
2. **Broker's own tailnet node (owner approves).** Delete any old offline
   `secret-broker` node in the Tailscale admin first, or the new one gets a
   suffixed name and the default `BROKER_URL` misses it. Add
   `tag:secret-broker` to `tagOwners` in the tailnet ACL. The node must end up
   with that tag (step 6 depends on it); the broker does not request it itself.
   Do one of these:
   - mint an auth key tagged `tag:secret-broker` (not ephemeral) and set it as
     `TS_AUTHKEY`; **or**
   - start the unit with no key, approve the login URL from its journal
     (`journalctl -u secret-broker`) on your phone, then add the tag to the node
     in the admin console. The broker waits 90 seconds for the approval, then
     exits and is restarted, so use the latest URL.

   tsnet saves the identity in the state directory and reuses it. Check in the
   admin console that key expiry is disabled for the node.
3. **Admin identity.** The admin is your phone (`pixel-9a`). Copy its node ID from
   its machine page in the Tailscale admin console and set it as `BROKER_ADMINS`
   (comma-separated for more than one). To make another machine an admin **as
   well**, add the ID that `just broker-myid` prints **on that machine**.
4. **Policy.** Copy `policy.example.json` → `policy.json` and map each node's
   StableID → the `bw` items it may receive (`{name, item, get}`; `just broker-myid`
   on a node prints its StableID). Least-privilege. The file names *which* secrets
   a node gets — no secret material — so it is safe to commit. Parsing is strict.
   The broker reads it only at startup: after an edit, install it again and
   restart the service (step 7 explains what a restart forgets).
5. **Run** on karnataka as a systemd unit:
   ```bash
   cd tools/secret-broker && CGO_ENABLED=0 go build -o secret-broker .
   sudo install -m 755 secret-broker /usr/local/bin/secret-broker
   # Install the native `bw` binary from Bitwarden's CLI releases as
   # /usr/local/bin/bw. The unit hides /home, so a Homebrew or per-user npm
   # install is not visible to it.
   sudo install -D -m 644 policy.json /etc/secret-broker/policy.json
   sudo cp deploy/secret-broker.service.example /etc/systemd/system/secret-broker.service
   ```
   Log `bw` in once **as the service user, into the service's state directory**
   (a login as root or yourself is invisible to the unit). This prints the
   `BW_SESSION`:
   ```bash
   sudo systemd-run --pty -p DynamicUser=yes -p User=secret-broker \
     -p StateDirectory=secret-broker \
     -E BITWARDENCLI_APPDATA_DIR=/var/lib/secret-broker/bw \
     /usr/local/bin/bw login --raw
   ```
   Write `/etc/secret-broker.env` (root-owned, mode `0600`) with `BW_SESSION`,
   `BW_PASSWORD` (so the broker can re-unlock an expired session),
   `BROKER_ADMINS`, `BROKER_CONFIG=/etc/secret-broker/policy.json` and, if you use
   one, `TS_AUTHKEY`. Put the password in single quotes, so systemd takes it
   literally. Then:
   ```bash
   sudo systemctl daemon-reload && sudo systemctl enable --now secret-broker
   ```
6. **ACL defense-in-depth** (optional but recommended): restrict who can reach the
   broker port so the WhoIs tag check is the second layer. Both the new nodes and
   the admin need access. The phone is normally a user device with no tag, so
   name its user's login (if it is tagged, name that tag):
   ```jsonc
   // tailnet ACL
   {"action":"accept","src":["tag:fleet","you@example.com"],"dst":["tag:secret-broker:8080"]}
   ```
   ACL rules only allow. This restricts nothing while another rule, such as the
   default allow-all, also covers `tag:secret-broker`; narrow that rule too.
7. **First enrollment.** On the new node: `just broker-request` → note the
   fingerprint + `202 pending`. Then approve it from an admin. On the phone, with
   Tailscale connected, open `http://secret-broker:8080/v1/admin/pending` in the
   browser, confirm the fingerprint matches, and approve from a terminal such as
   Termux:
   ```bash
   curl -X POST 'http://secret-broker:8080/v1/admin/approve?id=<stableID>'
   ```
   On an admin machine with this repo, use `just broker-pending` and
   `just broker-approve <stableID>` instead. Re-run `just broker-request` on the
   node → `200` with its secrets.

   Approvals are held in memory: after a restart of the broker, a node has to be
   approved again before it can request secrets.

## Not done here (deliberately)

Live provisioning, the real per-node policy values, deploy automation, and ACL
changes are runbook steps, not executed code — they can't be verified from this
environment. Wiring the client into `just onboard`/`apply` waits until the flow
has been run live at least once.
