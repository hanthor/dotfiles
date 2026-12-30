# Stalwart backup and restore

Stalwart (`id.reilly.asia`, namespace `identity`) holds every account, passkey and
OAuth client. Its data is only on bihar's disk, in the PVCs `stalwart-config` and
`stalwart-data`. [`scripts/backup-stalwart.sh`](https://github.com/hanthor/dotfiles/blob/master/scripts/backup-stalwart.sh)
makes an encrypted copy elsewhere. Issue: [#505](https://github.com/hanthor/dotfiles/issues/505).

> **Status (2026-12-30): the schedule is in the repo, but no backup has run and no
> restore has been tested.** Until both are done, do not count on this backup.
> **RTO: not yet measured.** The remaining steps are [below](#remaining-steps).

## What a backup does

1. Waits until the cluster API answers, for at most 15 minutes. Then it scales
   `deployment/stalwart` to zero. `stalwart --export` needs the store's lock,
   so **sign-in is down** from here until the export ends.
2. Starts the pod `stalwart-backup` with the live server's image, volumes and
   tolerations, copies `config.json` and exports the store.
3. Scales Stalwart back up. This also happens when a step fails or the script is
   terminated. Only `SIGKILL` or a host crash can prevent it. If the export did not
   finish, the script first deletes the pod, because an export that still runs there
   keeps the lock and Stalwart cannot start. If the deletion fails, Stalwart is scaled
   up anyway and the alert gives the command to delete the pod.
4. Copies the archive, compares checksums, encrypts it with `age` to a public key and
   uploads it.
5. Only after the upload succeeds, keeps the newest 7 local copies and deletes the rest.

An archive that was not uploaded has the suffix `.not-uploaded`. The staleness check
does not count it.

If Stalwart already has 0 replicas, the script stops and changes nothing. That is the
state after a `SIGKILL` during an export, and the export can still hold the lock. To
start Stalwart again, delete the pod first:

```bash
kubectl -n identity delete pod stalwart-backup --ignore-not-found --grace-period=1
kubectl -n identity scale deployment/stalwart --replicas=1
```

## Settings

| Variable | Default | |
|---|---|---|
| `STALWART_BACKUP_AGE_RECIPIENT` | required | age **public** key |
| `STALWART_BACKUP_UPLOAD_URL` | required, secret | Write-only URL prefix (an Oracle pre-authenticated request that ends in `/o/`). The file name is appended |
| `DISCORD_WEBHOOK_URL` | secret | Failures are posted here. Without it, they are only in the exit status and on stderr |
| `STALWART_BACKUP_DIR` | `~/.local/share/stalwart-backups` | Local copies |
| `STALWART_BACKUP_KEEP` | `7` | Number of local copies |
| `STALWART_BACKUP_MAX_AGE_HOURS` | `26` | Limit for `--check` |
| `STALWART_BACKUP_API_WAIT_SECONDS` | `900` | How long to wait for the cluster API before the run fails |
| `STALWART_NAMESPACE` | `identity` | |

Keep the age identity (the private key) in Bitwarden only, in the item `stalwart-backup age identity`. The machine that makes
backups must not have it. Pre-authenticated requests expire: note the date in the
Bitwarden item.

## Schedule

`stalwart_backup: true` in `host_vars/karnataka.yml` makes the `system-services`
unit install the script as `~/.local/bin/backup-stalwart.sh`, turn on user linger and
enable two user timers. karnataka, not bihar, so that the local copies are already off
bihar and the check still runs when bihar is down.

| Timer | When (host time) | Runs |
|---|---|---|
| `stalwart-backup.timer` | 03:00 | `backup-stalwart.sh` |
| `stalwart-backup-check.timer` | 09:00 | `backup-stalwart.sh --check`, a separate job: a backup that never starts cannot report its own failure |

Both timers are `Persistent=true`, so a run that was missed while karnataka was off
starts at boot. The backup then waits for the cluster API, and a check that is due at
the same time waits for the backup to finish. Both services are **skipped while
`~/.config/stalwart-backup.env` does not exist**: Stalwart is not scaled down and no
alert is sent. They use `~/.kube/config-karnataka-k3s` (from the [kube unit](../roles/kube.md)).
The backup service has `TimeoutStartSec=8h`, and `TimeoutStopSec=360` so that a stopped
job can start Stalwart again.

A secret-enabled apply writes the env file (mode 0600) from the Bitwarden item
`stalwart-backup`. If the vault is locked, secrets are disabled, or the item is missing
or incomplete, the apply leaves the file as it is and does not fail. So to stop the
backup, turn off the timers; to stop it for good, also set the variable to `false`:

```bash
systemctl --user disable --now stalwart-backup.timer stalwart-backup-check.timer
```

The script needs `kubectl`, `jq`, `age`, `curl`, `flock`, GNU coreutils and findutils.
The homebrew unit installs the first three from `core_brews`; the OS has the others.

If Flux manages `replicas`, a reconcile can start Stalwart during the backup. The
store's lock protects the data, but the export can fail. Remove `replicas` from the
manifest in git to prevent this.

### Remaining steps

1. Create the age key pair (`age-keygen`) on a computer that is not karnataka, and the
   write-only upload URL (an Oracle pre-authenticated request that ends in `/o/`).
2. Store them in Bitwarden, with the webhook. Make an item named `stalwart-backup` with
   three custom fields: `STALWART_BACKUP_AGE_RECIPIENT` (the `age1…` **public** key),
   `STALWART_BACKUP_UPLOAD_URL` and `DISCORD_WEBHOOK_URL`. Put the private key in a
   **separate** item, `stalwart-backup age identity`, and note when the URL expires.
3. On karnataka, run a secret-enabled apply: `just apply`. Then
   `ls -l ~/.config/stalwart-backup.env` must show the file with mode `-rw-------`.
4. Start the backup once. **Sign-in is down during the export.** Then confirm that the
   log ends in `ok:` and that the archive is in the bucket:

   ```bash
   systemctl --user start stalwart-backup.service
   journalctl --user -u stalwart-backup.service -n 50
   ```

5. Run the [restore drill](#restore-into-a-scratch-namespace) with that archive and
   record the RTO.

Step 3 turns the services on. From then until the first backup, the 09:00 check reports
that there is no backup.

## Restore into a scratch namespace

Do this as the drill, and write the time from step 1 to step 5 in the table below. The
steps do not touch `identity`. Use a computer that has the archive, a kubeconfig for the
cluster, `age`, `openssl` and [`stalwart-cli`](https://stalw.art/docs/management/cli/).

Steps 3 to 5 were tried on 2026-12-24 with the v1.3.1 binary and `stalwart-cli` 2.0.2 on
one computer, with a small test store. The Kubernetes parts were not tried.

1. Get and decrypt the archive. The archive holds password hashes and keys, so use a
   private directory:

   ```bash
   umask 077; work=$(mktemp -d); cd "$work"
   # copy stalwart-<stamp>.tar.age here, from Oracle or from the local copies
   # put the AGE-SECRET-KEY-… line from Bitwarden in id.txt
   age -d -i id.txt -o stalwart.tar stalwart-*.tar.age
   tar -xf stalwart.tar        # config.json and export/
   ```

2. Create the namespace, empty volumes and an idle pod. The network policy blocks all
   outgoing traffic, so the copy cannot send mail or renew certificates. Use the
   Stalwart version that made the backup:

   ```bash
   kubectl create namespace stalwart-drill
   kubectl -n stalwart-drill apply -f - <<'YAML'
   apiVersion: networking.k8s.io/v1
   kind: NetworkPolicy
   metadata: {name: no-egress}
   spec: {podSelector: {}, policyTypes: [Egress]}
   ---
   apiVersion: v1
   kind: PersistentVolumeClaim
   metadata: {name: config}
   spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Gi}}}
   ---
   apiVersion: v1
   kind: PersistentVolumeClaim
   metadata: {name: data}
   spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 20Gi}}}
   ---
   apiVersion: v1
   kind: Pod
   metadata: {name: stalwart}
   spec:
     securityContext: {runAsUser: 2000, runAsGroup: 2000, fsGroup: 2000}
     containers:
       - name: stalwart
         image: docker.io/stalwartlabs/stalwart:v1.3.1
         command: [sleep, infinity]
         env:
           - {name: STALWART_HOSTNAME, value: id.reilly.asia}
           - {name: STALWART_PUBLIC_URL, value: https://id.reilly.asia}
         volumeMounts:
           - {name: config, mountPath: /etc/stalwart}
           - {name: data, mountPath: /var/lib/stalwart}
           - {name: restore, mountPath: /restore}
     volumes:
       - {name: config, persistentVolumeClaim: {claimName: config}}
       - {name: data, persistentVolumeClaim: {claimName: data}}
       - {name: restore, emptyDir: {}}
   YAML
   kubectl -n stalwart-drill wait --for=condition=Ready pod/stalwart --timeout=300s
   ```

3. Copy the files in and import them. The store must be empty: do not start the server
   before the import. `--import` reads every file in its directory, so `config.json`
   must not be in it:

   ```bash
   kubectl -n stalwart-drill exec -i stalwart -- tar -C /restore -xf - < stalwart.tar
   kubectl -n stalwart-drill exec stalwart -- cp /restore/config.json /etc/stalwart/config.json
   kubectl -n stalwart-drill exec stalwart -- \
     stalwart --config /etc/stalwart/config.json --import /restore/export
   ```

4. Start the server in this terminal, with a temporary administrator `drill`. It exists
   only while this process runs. It is needed because the CLI cannot send a TOTP code,
   and `admin@reilly.asia` has one after the [hardening](stalwart-admin-hardening.md):

   ```bash
   drill_pw=$(openssl rand -hex 16); echo "$drill_pw"
   kubectl -n stalwart-drill exec -it stalwart -- \
     env STALWART_RECOVERY_ADMIN="drill:$drill_pw" stalwart --config /etc/stalwart/config.json
   ```

   Never set this variable on the live server for a drill: this account skips TOTP and
   address limits.

5. In a second terminal, forward the port:

   ```bash
   kubectl -n stalwart-drill port-forward pod/stalwart 18080:8080
   ```

   In a third terminal, check that the server is live and that the data is there. It can
   take half a minute to start. The CLI asks for the password that step 4 printed:

   ```bash
   curl -fsS http://localhost:18080/healthz/live
   export STALWART_URL=http://localhost:18080 STALWART_USER=drill
   unset STALWART_TOKEN STALWART_PASSWORD
   stalwart-cli query Account --fields name,emailAddress,roles
   stalwart-cli query OAuthClient --fields clientId,description
   ```

   **Check:** both lists show the same entries as the live server had when the backup was
   made. The RTO clock stops here.

   Do not use the web UI for this check. Sign-in at `http://localhost:18080/admin` fails
   with `Unknown client id`, unless
   [step 0 of the hardening](stalwart-admin-hardening.md#let-the-web-ui-sign-in-on-the-tailnet-and-rescue-urls)
   was done on the live server **before the backup was made**. If it was, you can also
   sign in there as `admin@reilly.asia`, with the TOTP code if that is on. Passkeys cannot
   be tested here, because they work only on `id.reilly.asia`.

6. Clean up. This deletes the restored copy and the decrypted files:

   ```bash
   kubectl delete namespace stalwart-drill
   cd / && rm -rf "$work"
   ```

| Drill date | Backup used | RTO |
|---|---|---|
| not done yet | | not yet measured |

For a real restore, use the same import with the `identity` manifests: keep
`deployment/stalwart` at 0 replicas, import into **new, empty** PVCs with an idle pod as in
step 2, delete that pod, then scale the deployment to 1. Leave out the network policy and
the `drill` administrator. Check the sign-in at `https://id.reilly.asia/account`. If the
hardening closed that page, sign in to a service that uses Stalwart. Keep the old PVCs until
sign-in works.
