# Upgrading the life image

`build.sh` pins frappe (`FRAPPE_BRANCH`), erpnext (`ERPNEXT_TAG`), frappe_docker
(`FRAPPE_DOCKER_COMMIT`) and the other apps (`apps.json`, in the script). The `frappe/build` and
`frappe/base` images are pinned by tag (`FRAPPE_BRANCH`), not by digest. No Renovate rule covers
these pins on this branch, so bump them by hand.

`build.sh` compares the pins with what the live site runs, before it builds anything. It runs:

```sh
kubectl --context bihar -n life exec deploy/frappe -c backend -- bench version
```

It stops if a pin is older than the live version, if a live app has no pin (`life_hub`, built from
this repo, is ignored), or if it cannot read the versions. Never go to an older version than the one
the live site has migrated to, for any app. Raise the pin instead.

`build.sh` runs on bihar and uses the `bihar` context from bihar's `~/.kube/config`. bihar holds its
own `bihar`, `its1` and `wds1` contexts there and opts out of the fleet `kube` unit with
`skip_kube: true`, so the user running the build needs a kubeconfig that can exec into
`deploy/frappe` in namespace `life`. To read the live site through another context:

- `LIFE_KUBE_CONTEXT=<context> ./build.sh` reads the live site through another context.
- `SKIP_VERSION_CHECK=1 ./build.sh` skips the check. Use it only for a fresh install with no live
  site, or when an app's reported version is known to differ from its tag. It skips every app, so
  compare the others by hand.

Run the commands below on bihar, from this directory.

## Upgrade

1. Read the release notes of frappe, erpnext and each app between the old and new pins.
2. Change the pins and run `build.sh`. It prints the new image tag.
3. Note the running image tag, and stop the kubelet from garbage-collecting that image. A rollback
   needs it.

   ```sh
   OLD=$(kubectl --context bihar -n life get deploy frappe \
     -o jsonpath='{.spec.template.spec.containers[?(@.name=="backend")].image}')
   echo "$OLD"
   sudo /usr/local/bin/k3s ctr -n k8s.io images label "$OLD" io.cri-containerd.pinned=pinned
   ```

4. Back up the Frappe database and the sites volume's files. The `life-backup` CronJob
   (`../life-backup.yaml`) dumps the database, public and private files and site config. Note the
   archive name in the log (`uploaded life-<stamp>.tar.age`). A rollback restores this archive, not
   a later nightly one.

   ```sh
   job=backup-$(date +%s)
   kubectl --context bihar -n life create job "$job" --from=cronjob/life-backup
   kubectl --context bihar -n life wait --for=condition=complete "job/$job" --timeout=1h
   kubectl --context bihar -n life logs "job/$job" -c ship
   ```

5. Put the new tag in `../frappe-life.yaml` and `../life-backup.yaml`, and apply both:

   ```sh
   kubectl --context bihar apply -f ../frappe-life.yaml -f ../life-backup.yaml
   kubectl --context bihar -n life rollout status deploy/frappe --timeout=30m
   ```

6. The `configure` init container runs `bench migrate` on every start. Check its log, or run the
   migration again:

   ```sh
   kubectl --context bihar -n life logs deploy/frappe -c configure
   kubectl --context bihar -n life exec deploy/frappe -c backend -- bench --site life migrate
   ```

## Rollback

A migration changes the database, so restore the backup as well as the image tag. **Restore first.**
The old `frappe` deployment runs `bench migrate` when it starts, so applying the old tag before the
restore runs old code against the new database. Anything written after the backup is lost.

1. Stop the site and the nightly backup, and clear the Redis cache:

   ```sh
   kubectl --context bihar -n life patch cronjob life-backup -p '{"spec":{"suspend":true}}'
   kubectl --context bihar -n life scale deploy/frappe --replicas=0
   kubectl --context bihar -n life wait --for=delete pod -l app=life-frappe --timeout=5m
   kubectl --context bihar -n life rollout restart deploy/redis
   ```

2. Start a temporary pod on the old image. It has no init container, so nothing migrates. Set `OLD`
   to the tag noted in upgrade step 3.

   ```sh
   kubectl --context bihar -n life create -f - <<EOF
   apiVersion: v1
   kind: Pod
   metadata:
     name: life-restore
   spec:
     securityContext:
       fsGroup: 1000
     containers:
       - name: restore
         image: $OLD
         imagePullPolicy: Never
         args: [sleep, infinity]
         env:
           - name: DB_ROOT_PASSWORD
             valueFrom:
               secretKeyRef:
                 name: life-secrets
                 key: db-root-password
         volumeMounts:
           - name: sites
             mountPath: /home/frappe/frappe-bench/sites
     volumes:
       - name: sites
         persistentVolumeClaim:
           claimName: life-sites
   EOF
   kubectl --context bihar -n life wait --for=condition=Ready pod/life-restore --timeout=5m
   ```

3. Download and decrypt the archive noted in upgrade step 4. **This repo is public**, and the
   decrypted backup and the age key must not land in its checkout, so work in a private directory
   from `mktemp -d`. Only its `restore/` subdirectory is copied into the pod; the key and the
   encrypted archive stay outside it.

   ```sh
   d=$(mktemp -d)
   mkdir "$d/restore"
   oci os object get --bucket-name life-backups --name life-<stamp>.tar.age --file "$d/b.tar.age"
   bw get item 'life-backups (bihar Frappe → Oracle)' | jq -r .notes | grep '^AGE-SECRET-KEY-' > "$d/id.txt"
   age -d -i "$d/id.txt" "$d/b.tar.age" | tar x -C "$d/restore"
   kubectl --context bihar -n life cp "$d/restore" life-restore:/tmp/restore
   ```

   Restore. The temporary pod and `$d` are removed only if the restore succeeds, so a failed one
   can be retried. If you give up, run `rm -rf "$d"` yourself.

   ```sh
   kubectl --context bihar -n life exec -it life-restore -- bash -c '
     set -e
     ls -1 apps > sites/apps.txt
     private=$(ls /tmp/restore/*-private-files.tar)
     public=$(ls /tmp/restore/*-files.tar | grep -v -- -private-files)
     bench --site life restore /tmp/restore/*-database.sql.gz --db-root-password "$DB_ROOT_PASSWORD" \
       --with-public-files "$public" --with-private-files "$private"' &&
     kubectl --context bihar -n life delete pod life-restore &&
     rm -rf "$d"
   ```

4. Only when the restore has succeeded, put the old tag back in `../frappe-life.yaml` and
   `../life-backup.yaml`, apply both, and resume the nightly backup:

   ```sh
   kubectl --context bihar apply -f ../frappe-life.yaml -f ../life-backup.yaml
   kubectl --context bihar -n life rollout status deploy/frappe --timeout=30m
   kubectl --context bihar -n life patch cronjob life-backup -p '{"spec":{"suspend":false}}'
   ```
