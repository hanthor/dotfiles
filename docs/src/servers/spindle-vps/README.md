# Spindle VPS (Matrix and the public front door)

The Oracle Cloud VPS in Frankfurt runs the Matrix homeserver that was on the AWS Talos cluster,
terminated 2026-10-25. **Spindle**, standalone **LiveKit** and **lk-jwt-service**
(MatrixRTC; no ESS chart/runtime), **synctap** and **Caddy** run as Docker Compose services under
`/srv/spindle` (state on 2026-11-18). Spindle signs users in itself with its built-in OIDC, which
replaced MAS and its Postgres on 2026-11-16. The issuer is still `https://auth.reilly.asia/`.

**The hives are off since December 2026** ([page](../hives.md)); their routes in Caddy answer 502. History:
they moved off this host on 2026-11-18. School, Reef, Hub and the hub
frontend now run on [bihar](../bihar.md), with [karnataka](../karnataka.md) as a cold
standby. The `hanthor` spoke (`hive.reilly.asia`) joined them on 2026-11-19. Spindle keeps three hive roles:

- **Caddy front door:** `school`, `reef`, `hub.tunaos.org` and `hive.reilly.asia` go to the active host's
  tailnet IP on ports 3100-3104 (`hive.reilly.asia` on 3104). `hive-failover` rewrites these upstreams.
- **Failover coordinator:** the lease in `/var/lib/hive-failover/active`,
  `/usr/local/sbin/hive-failover`, and `hive-failover.timer`.
- **OMP auth broker:** the `omp-auth-broker` user service on `100.113.75.88:8765`. The hives
  connect to it over the tailnet. The `omp-auth-broker-docker-proxy` socket
  (`172.18.0.1:18765`) was used only by the hives when they ran on this host.
  The broker's `~/.omp/agent/config.yml` holds only `retry.usageReservePct: 0` and
  `retry.usageReservePolicy: auto`. Without that file the broker holds a 10% usage
  reserve on every pooled account, including Claude Max. The clients'
  `routing.yml` sets the same 0. Restart the service after editing the file:
  `systemctl --user restart omp-auth-broker`.
  The `omp-broker-update.timer` user timer (03:15 UTC, plus a random delay of up to 30
  minutes) runs `~/.local/bin/omp-broker-update`. The script runs `omp update`,
  rewrites the zero-reserve config if it has drifted, and restarts the broker only
  when the version or config changed. It rolls back to `~/.local/bin/omp.prev` if
  the broker does not answer on `:8765` within 30 seconds. To see the result:
  `journalctl --user -u omp-broker-update`.

See [Hives hosting and failover](../hives.md). The stopped copy in `/srv/hives` is
kept for rollback only (`MOVED-TO-BIHAR.txt`). This removes the 2560 MB per-spoke
memory budget from this host.

| Piece | Source |
|---|---|
| Host | Oracle Cloud Always Free, `VM.Standard.A1.Flex`, Ubuntu 24.04 aarch64, `eu-frankfurt-1` AD-1; public IPv4 `92.5.82.232`, Tailscale `100.113.75.88` |
| Spindle | `ghcr.io/tuna-os/spindle:v0.1.7` in [`compose.yaml`](compose.yaml) (v0.1.6 was running on 2026-11-18; v0.1.1 deployed 2026-11-07; arm64 release images). The upgrade from the `outbox-hotfix-arm64` build and its rehearsal are in [upgrade-to-main.md](upgrade-to-main.md) |
| MatrixRTC | `livekit-server:v1.13.11` + `lk-jwt-service:0.10.0` as standalone containers (versions from `compose.yaml`) |
| Data | the store in `/srv/spindle/data`. Its 2026-10-25 source is in `~/backups/tunaos-aws-2026-10-25` on himachal-1 (see the recovery note below) |
| Config | [`spindle.base.toml`](spindle.base.toml), [`Caddyfile`](Caddyfile) and the LiveKit template; deploy.sh renders the LiveKit secret from cluster-state |

MatrixRTC is enabled by the standalone services above. `element-admin` (`matrixadmin.reilly.asia`)
remains unmigrated.

## 1. Create the instance (Oracle console)

- Shape `VM.Standard.A1.Flex`. `spindle` is in `eu-frankfurt-1`, AD-1, with 2 OCPU / 12 GB; stay
  within that Always Free ceiling. Spindle is capped at 7 GiB, LiveKit at 2 GiB / 1 OCPU.
- Image: Canonical Ubuntu 24.04 (aarch64); 100-GB boot volume.
- Assign and reserve a public IPv4. Paste [`cloud-init.yaml`](cloud-init.yaml); it installs Docker,
  opens direct host 80/443, and authorizes the punjab and himachal-1 SSH keys.
- In the OCI security list allow TCP **80, 443, 30001** and UDP **32700–32767** from
  `0.0.0.0/0`. Remove the default public SSH rule after tailnet access works.
- Oracle may reclaim idle Always Free instances. We accept that risk and will not upgrade this
  tenancy to a paid account. Cloud-init package installation failed on the existing instance and
  required manual installation; check `cloud-init status --long` and installed packages before deploy.

A1 capacity is often "out of host capacity"; retry another availability domain or region later.

## 2. Deploy (on himachal-1)

```bash
cd ~/.local/share/dotfiles/docs/src/servers/spindle-vps   # a checkout of this branch
./deploy.sh <vps-tailnet-ip-or-host>  # SSH destination; use the tailnet address after lockdown
./deploy.sh --render-only /tmp/r   # just render the configs (contains secrets; delete after)
```

It renders the LiveKit secret from `cluster-state.himachal.tar.gz.age`, backs up the host's
`compose.yaml`, `caddy-etc/Caddyfile` and `spindle.toml` as `<name>.bak-<UTC time>`, copies the kit to
`/srv/spindle` and starts the stack. It stops before changing anything on a host without
`/srv/spindle/data/.restored`. It restarts Spindle and Caddy, causing an interruption. Nothing secret
is printed or committed.

Caddy mounts the directory `/srv/spindle/caddy-etc` at `/etc/caddy`, so the live Caddyfile is
`caddy-etc/Caddyfile`. The script links `/srv/spindle/Caddyfile` to it, keeps a regular file that was
there as `Caddyfile.bak-<time>`, and fails if the container does not see the host file.

**Compare before a full deploy.** The live `Caddyfile` and `spindle.toml` may hold settings that the
kit lacks, and the deploy replaces both. Render with `--render-only`, compare with the files on the
host, and add to the kit what must stay. The supplied Caddyfile includes the Hive routes. Do not
deploy a Matrix-only Caddyfile over the shared live configuration: doing so removes Hive TLS sites
and causes Cloudflare 525 errors.

Any old `mas` and `postgres` containers, their data (`mas/`, `pg/`, `pg_superuser.secret`) and the
dumps (`import/`) are left in place. The script does not remove them.

### Recovery from the pre-switch snapshot

The 2026-10-25 snapshot (`ess_ess-spindle-data.tar.gz`) predates the switch, so its accounts need
`spindle import-mas`. That needs `postgres/2026-10-25/mas.dump`, restored into a scratch Postgres,
and the MAS configuration from cluster-state. Use `import-mas`, not `set-password-hash`: it also
reads the password schemes and peppers from that configuration. Follow the upstream guide,
[Moving from MAS to the built-in provider](https://github.com/tuna-os/spindle/blob/v0.1.7/docs/delegated-auth.md#moving-from-mas-to-the-built-in-provider-797).
Commit `aacffe6` is the last one whose `deploy.sh` renders the MAS configuration. Use its
`--render-only` only; its full deploy brings MAS back.

After the store is restored to `/srv/spindle/data`, owned by uid 1000, and the accounts are imported,
create `/srv/spindle/data/.restored` and run `deploy.sh`. Do not restore old data over live data.

### Stalwart sign-in (prototype, #501)

```bash
./deploy.sh --render-only /tmp/r --stalwart
```

This renders a `spindle.toml` in which Spindle is the issuer (`https://auth.reilly.asia/`) and offers
sign-in through Stalwart (`https://id.reilly.asia`), from [`spindle.stalwart.toml`](spindle.stalwart.toml).
Password login stays on. The client secret comes from the password of the Bitwarden login
`spindle-stalwart-oidc` and goes to `stalwart-client.secret`, not into the TOML.
The flag works only with `--render-only`. The other rendered files are the same as without it.

Rollout, by an operator:

1. Copy the secret of the Stalwart OAuth client `spindle` (Kubernetes Secret `identity/oidc-spindle`) into
   the Bitwarden login `spindle-stalwart-oidc`, then run `bw sync` and the command above.
2. Upgrade Spindle to v0.1.12 or later, which has the admin `external_ids`
   ([tuna-os/spindle#1243](https://github.com/tuna-os/spindle/pull/1243)).
3. Copy `stalwart-client.secret` to `/srv/spindle/`, readable by uid 1000, and mount it read-only at
   `/etc/spindle/stalwart-client.secret` in the live `compose.yaml`. Add the `[[auth.upstream_oidc]]`
   block to the live `spindle.toml`, and compare its `[auth]` table with the rendered one. Recreate the
   `spindle` container.
4. Before anyone uses the new button, link the owner's account. `<sub>` is Stalwart's numeric account
   id, not the email address. The list replaces all upstream links of the account:

   ```bash
   curl -X PUT -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
     https://matrix.reilly.asia/_synapse/admin/v2/users/@james:reilly.asia \
     -d '{"external_ids":[{"auth_provider":"stalwart","external_id":"<sub>"}]}'
   ```

5. Test a throwaway Stalwart account first. Its description in Stalwart becomes the Matrix localpart, so
   use a valid one, such as `sso-test`. Then test `@james`, and then a password login.
6. Delete the rendered directory.

## 2b. Join the tailnet and lock down

```bash
ssh ubuntu@<ip> 'sudo tailscale up --hostname=spindle --ssh=false'   # prints a login URL; approve it
ssh ubuntu@spindle true                                              # confirm SSH over the tailnet
scp lockdown.sh ubuntu@spindle: && ssh ubuntu@spindle 'sudo ./lockdown.sh'
```

Then delete the public SSH rule from the OCI security list. Docker publishes the listed LiveKit
ports; keep the OCI ingress list in sync with all public ports in `compose.yaml`.

## 3. DNS cutover

Cloudflare DNS-only A records for `matrix.reilly.asia`, `auth.reilly.asia`, and
`call.reilly.asia` point to the VPS at `92.5.82.232` with a 60-second TTL. `call` must remain
DNS-only: its UDP media ports do not pass through Cloudflare's HTTP proxy.

Keep the `auth.reilly.asia` record: it is Spindle's OIDC issuer, which clients remember.

Verify the public endpoints:

```bash
curl https://matrix.reilly.asia/_matrix/client/versions
curl https://auth.reilly.asia/.well-known/openid-configuration
curl https://reilly.asia/.well-known/matrix/client
curl -i https://call.reilly.asia/sfu/get  # GET should return 405
curl https://school.tunaos.org/api/health
curl https://reef.tunaos.org/api/health
curl https://hub.tunaos.org/api/fleet-stats
```

The apex `reilly.asia` is a Cloudflare Worker custom domain (`reilly-asia`) serving the personal
portfolio and active Matrix client `.well-known` document. Keep it on the Worker; pointing the apex
at this VPS or removing the Worker domain would take the homepage offline. The Worker advertises the
same `https://call.reilly.asia` MatrixRTC service as this deployment.

`call.reilly.asia` routes JWT requests to the standalone `lk-jwt-service` and LiveKit signaling to
the standalone SFU. Since `v0.1.1` Spindle's built-in minter also serves federated participants;
moving to it is the consolidation step, not yet applied here.

This is manual DNS cutover, not automatic failover. The zone is on Cloudflare Free; health-checked
Load Balancing is an add-on, and no second Matrix origin is available. A 60-second TTL only limits
resolver caching; it does not detect failures or switch records automatically.

The authorizer resolves `matrix.reilly.asia` and `call.reilly.asia` through Docker's host gateway
to avoid public-IP hairpin routing; `reilly.asia` remains on the portfolio Worker.

## Incidents

- [2026-11-16/17: slow sync, missing avatars, Element X image errors](incident-2026-11-17-media.md):
  causes, fixes, the live state left behind, and how to diagnose on this host.

## Caveats

- At the October 25 migration, the MAS dump was from 15:22 UTC. The Spindle
  store's last write was 15:25 UTC and its archive was taken at 15:33 UTC; the
  old cluster continued until 17:16 UTC. Writes after the store archive were
  only in the encrypted cluster-state backup, not this VPS store. A real login
  and joined-room read passed against the VPS, but did not prove those later
  writes were restored. The cloud copy of that backup was deleted on October 29;
  availability of those writes in any existing off-AWS copy is not established here.
- The AWS cluster was terminated on October 25. The S3 backups retained at that
  shutdown were deleted in the **2026-10-29 final AWS retirement**, along with
  AWS volumes and owned snapshots; see the [deletion evidence](../aws/README.md).
  Existing himachal-1 migration data was not deleted, but it is not proof of a
  complete replacement for the deleted cloud history. Stopping the VPS stack
  is an outage, not a rollback; recovery requires an independently verified
  off-AWS backup and a provisioned target.
- `v0.1.1` contains #723, #736 and #794, so the `ops/arm64-perf-723`, `ops/legacy-media-compat`
  and `ops/outbox-hotfix` branches can be deleted once production has run it for a week.
- LiveKit is capped at 2 GiB and 1 OCPU to leave room for Spindle and the Hives on this 2-OCPU host;
  suitable for light personal calls, not high-concurrency conferencing. No TURN relay is configured,
  so clients on networks that block UDP may fail to connect.
