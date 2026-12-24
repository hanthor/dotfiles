# Upgrading the life image

`build.sh` pins frappe (`FRAPPE_BRANCH`), erpnext (`ERPNEXT_TAG`), frappe_docker
(`FRAPPE_DOCKER_COMMIT`) and the other apps (`apps.json`, in the script). The `frappe/build` and
`frappe/base` images are pinned by tag (`FRAPPE_BRANCH`), not by digest. No Renovate rule covers
these pins on this branch, so bump them by hand.

**Before the first build with these pins**, compare them with what the live site runs:

```sh
kubectl --context bihar -n life exec deploy/frappe -c backend -- bench version
```

Never go to an older version than the one the live site has migrated to, for any app. Raise the
pin instead.

For each upgrade:

1. Back up the Frappe database and the sites volume. The `life-backup` CronJob
   (`../life-backup.yaml`) dumps the database, public and private files and site config:
   `kubectl --context bihar -n life create job backup-$(date +%s) --from=cronjob/life-backup`.
   Wait for the job to succeed.
2. Read the release notes of frappe, erpnext and each app between the old and new pins.
3. Change the pins, run `build.sh` on bihar, and put the printed image tag in `../frappe-life.yaml`
   and `../life-backup.yaml`.
4. After the rollout, run `bench migrate`. The `configure` init container runs it on every start;
   check its log, or run it again:
   `kubectl --context bihar -n life exec deploy/frappe -c backend -- bench --site life migrate`.

**Rollback:** restore the backup, not only the image tag, because a migration changes the database.
Put the old image tag back and follow **Restore** in
[`docs/src/servers/life-hub.md`](../../../docs/src/servers/life-hub.md#backups-505).
