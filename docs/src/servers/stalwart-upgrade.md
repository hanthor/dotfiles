# Upgrade Stalwart

Stalwart (`identity` namespace, on bihar) is the sign-in service at
`https://id.reilly.asia`. Its settings, accounts and OAuth clients are in its own
registry, in the PVC `stalwart-data`. The PVC `stalwart-config` holds `config.json`. A new
version can convert the registry on its first start, and an older version may not be able
to read the result. **The backup is the only way back**: changing the image tag back is
not a rollback.

Flux deploys Stalwart from the private `hanthor/home-cluster` repository, so a merge
there starts the upgrade. Do steps 1 and 2 **before** you merge. Sign-in is down from
step 2 to the end of step 3.

Pin the image as `docker.io/stalwartlabs/stalwart:vX.Y.Z@sha256:…`, never `latest` or `v1`.
`renovate.json` in this repository proposes the pin and later bumps for manifests in
`home-k3s/`, each in its own PR, and never merges them. That directory has no Stalwart
manifest on the default branch, so the rule matches nothing today, and it does not cover
`hanthor/home-cluster`.

## 1. Read the release notes

Read **every** [release](https://github.com/stalwartlabs/stalwart/releases) between the
running version and the new one. Look for:

- **"This release has been withdrawn"**: do not install it. Go to the version it names.
- **"Upgrade instructions"** at the top of a release: write down each action. Examples are
  new permissions for the default roles (one start with
  `STALWART_UPDATE_ROLE_PERMISSIONS=true`), a minimum WebUI version, or credentials that
  you must enter again.
- **Registry, settings or database changes**: "migrated on first start", renamed or
  removed settings.
- **A new major version**: it needs a data migration with its own procedure. Follow that
  procedure, not this page. See [Stalwart's upgrade guide](https://stalw.art/docs/install/upgrade).

## 2. Back up the PVCs

The database (RocksDB) must be stopped for a file copy. Flux would start it again, so
suspend Flux first. Use **bash** on a computer with the `karnataka-k3s` context and the
`flux` command, and keep the shell open: steps 3 and 4 use its variables and functions.

First look up the names and paths. This block changes nothing:

```bash
k() { kubectl --context karnataka-k3s "$@"; }
f() { flux --context karnataka-k3s "$@"; }

# The host directory of a PVC
pvdir() {
  local pv
  pv=$(k -n identity get pvc "$1" -o jsonpath='{.spec.volumeName}') && [ -n "$pv" ] &&
    k get pv "$pv" -o jsonpath='{.spec.local.path}{.spec.hostPath.path}'
}

# Succeeds only when Flux is suspended and no Stalwart pod is left
stop_stalwart() {
  local pods
  [ -n "$ks" ] && [ -n "$data" ] && [ -n "$config" ] &&
    f suspend kustomization "$ks" &&
    k -n identity scale deploy/stalwart --replicas=0 &&
    k -n identity wait --for=delete pod -l app=stalwart --timeout=120s &&
    pods=$(k -n identity get pod -l app=stalwart -o name) && [ -z "$pods" ] ||
    { echo "NOT STOPPED: do not touch the data"; return 1; }
}

# Applies what is merged in home-cluster and starts Stalwart
start_stalwart() {
  [ -n "$ks" ] &&
    f reconcile source git home-cluster &&
    f resume kustomization "$ks" &&
    k -n identity scale deploy/stalwart --replicas=1 &&
    k -n identity rollout status deploy/stalwart --timeout=10m ||
    { echo "NOT STARTED"; return 1; }
}

# The Flux Kustomization that owns the Deployment
ks=$(k -n identity get deploy stalwart -o jsonpath='{.metadata.labels.kustomize\.toolkit\.fluxcd\.io/name}')
data=$(pvdir stalwart-data)
config=$(pvdir stalwart-config)
node=$(k -n identity get pod -l app=stalwart -o jsonpath='{.items[*].spec.nodeName}')
image=$(k -n identity get deploy stalwart -o jsonpath='{.spec.template.spec.containers[0].image}')
printf '%s\n' "Kustomization: $ks" "data: $data" "config: $config" "node: $node" "old image: $image"
```

**Do not continue unless** all five values are there, `data` and `config` are two different
directories, and the node is `bihar`. Write down the old image.

Then stop Stalwart and copy the data. Sign-in is down from here. The commands are one
chain, so the copy does not start when the stop fails:

```bash
dir=/var/backups/stalwart/$(date -u +%Y%m%dT%H%M%SZ)
[ "$node" = bihar ] && stop_stalwart && ssh -n james@bihar "sudo sh -euc '
  umask 077; mkdir -p $dir
  tar --numeric-owner --acls --xattrs --selinux -C / -czf $dir/pvcs.tar.gz ${data#/} ${config#/}
  tar -tzf $dir/pvcs.tar.gz ${data#/} ${config#/} >/dev/null
  du -sh $data $config $dir/pvcs.tar.gz'" && echo "BACKUP OK: $dir"
```

**Do not continue unless** the last line is `BACKUP OK` and the archive is not much smaller
than the data directory. Without that line there is no backup to go back to: cancel. To
cancel here, merge nothing, run `start_stalwart`, then do the checks in step 3. If it prints
`NOT STARTED`, sign-in stays down and Flux can still be suspended: fix the error above that
line and run it again.

The archive contains password hashes, signing keys and client secrets. Keep it readable by
root only, and never put it in git.

## 3. Upgrade

Merge the change of the image in `hanthor/home-cluster`, with any manifest change from the
release notes. Then:

```bash
start_stalwart
```

Do the actions from the release notes, then check:

```bash
k -n identity get deploy stalwart -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}' # the new version
k -n identity logs deploy/stalwart | tail -50 # no migration or registry errors
curl -fsS https://id.reilly.asia/.well-known/openid-configuration | jq -r .issuer # https://id.reilly.asia
```

- Sign in to the admin page on the tailnet: the domain, the listeners `http` and
  `http-proxy`, and the OAuth clients are still there.
- Sign in to an application (the Life Hub) in a private window, with a passkey.

If the new version does not start or a check fails, and the release notes do not help, roll
back.

## 4. Roll back

This loses every change made in Stalwart after the backup. Use the same shell. In a new
one, run the first block of step 2 again (the node is empty when no pod runs) and set `dir`
to the directory that `BACKUP OK` printed.

1. Stop Stalwart and restore **both** PVCs. The failed state is moved aside, not deleted.
   Again this is one chain: nothing moves when the stop fails.

   ```bash
   failed=failed-$(date -u +%Y%m%dT%H%M%SZ)
   [ -n "$dir" ] && stop_stalwart && ssh -n james@bihar "sudo sh -euc '
     tar -tzf $dir/pvcs.tar.gz ${data#/} ${config#/} >/dev/null
     test -d $data; test -d $config
     mv $data $data.$failed; mv $config $config.$failed
     tar --numeric-owner --acls --xattrs --selinux -C / -xpzf $dir/pvcs.tar.gz
     ls -ldZ $data $config'" && echo "RESTORE OK"
   ```

   **Do not continue unless** the last line is `RESTORE OK`. If the restore failed after the
   directories moved, remove a partly restored `data` or `config` directory, move the
   `*.failed-*` directories back to their old names, and run the block again.
2. Revert the image change in `hanthor/home-cluster` and merge the revert. **Do not resume
   Flux before this**: it would start the new version on the restored data.
3. Run `f reconcile source git home-cluster`. **Do not continue unless** the revision that it
   prints is the commit of the revert.
4. Run `start_stalwart`, then the checks in step 3. The image must be the old one.

When sign-in has worked for some days, delete the `*.failed-*` directories and old
backups on bihar by hand.
