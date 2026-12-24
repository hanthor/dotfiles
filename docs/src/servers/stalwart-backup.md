# Stalwart backup and restore

Stalwart (`id.reilly.asia`, namespace `identity`) holds every account, passkey and
OAuth client. Its data is only on bihar's disk, in the PVCs `stalwart-config` and
`stalwart-data`. [`scripts/backup-stalwart.sh`](https://github.com/hanthor/dotfiles/blob/master/scripts/backup-stalwart.sh)
makes an encrypted copy elsewhere. Issue: [#505](https://github.com/hanthor/dotfiles/issues/505).

> **Status (2026-12-24): not scheduled yet, and no restore has been tested.** Until
> both are done, do not count on this backup. **RTO: not yet measured.**

## What a backup does

1. Scales `deployment/stalwart` to zero. `stalwart --export` needs the store's lock,
   so **sign-in is down** from here until the export ends.
2. Starts the pod `stalwart-backup` with the live server's image, volumes and
   tolerations, copies `config.json` and exports the store.
3. Scales Stalwart back up. This also happens when a step fails or the script is
   terminated. Only `SIGKILL` or a host crash can prevent it.
4. Copies the archive, compares checksums, encrypts it with `age` to a public key and
   uploads it.
5. Only after the upload succeeds, keeps the newest 7 local copies and deletes the rest.

An archive that was not uploaded has the suffix `.not-uploaded`. The staleness check
does not count it.

If Stalwart already has 0 replicas, the script stops and changes nothing. That is the
state after a `SIGKILL` during an export. To start Stalwart again:

```bash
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
| `STALWART_NAMESPACE` | `identity` | |

Keep the age identity (the private key) in Bitwarden only. The machine that makes
backups must not have it. Pre-authenticated requests expire: note the date in the
Bitwarden item.

## Schedule

- **Run it on karnataka, not bihar.** The local copies are then already off bihar, and
  the check still runs when bihar is down.
- Run the backup nightly, and `backup-stalwart.sh --check` as a **separate** job some
  hours later. A backup job that never starts cannot report its own failure.
- It needs `kubectl`, `jq`, `age`, `curl`, `flock`, GNU coreutils and findutils.
- In the cluster, its service account needs these permissions in `identity`:
  `get`, `list` and `watch` on deployments; `get`, `patch` and `update` on
  `deployments/scale`; `get`, `list`, `watch`, `create` and `delete` on pods; `get` and
  `create` on `pods/exec`.
- If Flux manages `replicas`, a reconcile can start Stalwart during the backup. The
  store's lock protects the data, but the export can fail. Remove `replicas` from the
  manifest in git to prevent this.

## Restore into a scratch namespace

Do this as the drill, and write the time from step 1 to step 5 in the table below. The
steps do not touch `identity`. Use a computer that has the archive and a kubeconfig for
the cluster.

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

4. Start the server in this terminal:

   ```bash
   kubectl -n stalwart-drill exec -it stalwart -- stalwart --config /etc/stalwart/config.json
   ```

5. In a second terminal, forward the port, then check that the server is live. Sign in
   at `http://localhost:18080/admin` with the administrator account from Bitwarden. Check
   that the accounts and OAuth clients are there. Passkeys cannot be tested here, because
   they work only on `id.reilly.asia`.

   ```bash
   kubectl -n stalwart-drill port-forward pod/stalwart 18080:8080
   curl -fsS http://localhost:18080/healthz/live     # in a third terminal
   ```

6. Clean up. This deletes the restored copy and the decrypted files:

   ```bash
   kubectl delete namespace stalwart-drill
   cd / && rm -rf "$work"
   ```

| Drill date | Backup used | RTO |
|---|---|---|
| not done yet | | not yet measured |

For a real restore, use the same import with the `identity` manifests: keep
`deployment/stalwart` at 0 replicas, import into **new, empty** PVCs, then scale it to 1.
Keep the old PVCs until sign-in works.
