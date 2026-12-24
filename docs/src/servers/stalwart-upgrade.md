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
`home-k3s/`, each in its own PR, and never merges them. It does not cover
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
suspend Flux first. Run this from a computer with the `karnataka-k3s` context and the
`flux` command, and keep the shell open: steps 3 and 4 use its variables.

```bash
set -u
k() { kubectl --context karnataka-k3s "$@"; }
f() { flux --context karnataka-k3s "$@"; }

# The Flux Kustomization that owns the Deployment
ks=$(k -n identity get deploy stalwart -o jsonpath='{.metadata.labels.kustomize\.toolkit\.fluxcd\.io/name}')
echo "Kustomization: ${ks:?not found}"

# The host directories of the two PVCs, and the node that holds them
pvdir() { k get pv "$(k -n identity get pvc "$1" -o jsonpath='{.spec.volumeName}')" \
  -o jsonpath='{.spec.local.path}{.spec.hostPath.path}'; }
data=$(pvdir stalwart-data); config=$(pvdir stalwart-config)
echo "data: ${data:?not found}"; echo "config: ${config:?not found}"
k -n identity get pod -l app=stalwart -o wide # NODE must be bihar

f suspend kustomization "$ks"
k -n identity scale deploy/stalwart --replicas=0
k -n identity wait --for=delete pod -l app=stalwart --timeout=120s

stamp=$(date -u +%Y%m%dT%H%M%SZ); dir=/var/backups/stalwart/$stamp
ssh james@bihar "sudo sh -euc '
  umask 077; mkdir -p $dir
  tar --numeric-owner --acls --xattrs --selinux -C / -czf $dir/pvcs.tar.gz ${data#/} ${config#/}
  tar -tzf $dir/pvcs.tar.gz >/dev/null; ls -l $dir'"
k -n identity get deploy stalwart -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}' # note the old image
```

Stop if a command fails or the archive is much smaller than the data directory. To
cancel here, run the last block of step 3 without a merge.

The archive contains password hashes, signing keys and client secrets. Keep it readable by
root only, and never put it in git.

## 3. Upgrade

Merge the change of the image in `hanthor/home-cluster`, with any manifest change from the
release notes. Then:

```bash
f reconcile source git home-cluster
f resume kustomization "$ks"
k -n identity scale deploy/stalwart --replicas=1
k -n identity rollout status deploy/stalwart --timeout=10m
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

## 4. Roll back

This loses every change made in Stalwart after the backup. Use the same shell. In a new
one, set `k`, `f`, `ks`, `data` and `config` as in step 2, and `dir` to the backup directory.

1. Stop Stalwart:

   ```bash
   f suspend kustomization "$ks"
   k -n identity scale deploy/stalwart --replicas=0
   k -n identity wait --for=delete pod -l app=stalwart --timeout=120s
   ```

2. Restore **both** PVCs. The failed state is moved aside, not deleted:

   ```bash
   failed=failed-$(date -u +%Y%m%dT%H%M%SZ)
   ssh james@bihar "sudo sh -euc '
     tar -tzf $dir/pvcs.tar.gz >/dev/null
     mv $data $data.$failed; mv $config $config.$failed
     tar --numeric-owner --acls --xattrs --selinux -C / -xpzf $dir/pvcs.tar.gz
     ls -ldZ $data $config'"
   ```

3. Revert the image change in `hanthor/home-cluster` and merge the revert. **Do not resume
   Flux before this**: it would start the new version on the restored data.
4. Run the first command block of step 3, then its checks. The image must be the old one.

When sign-in has worked for some days, delete the `*.failed-*` directories and old
backups on bihar by hand.
