# School canary: stacked-PR handling (hivecommons/hive#22637)

A school-only live test of tuna-os/hive `canary/v6.108.0-stacked-prs`. That branch is v6.108.0, the
fleet's running release, plus #22623 and the #22637 commits; it adds no schema or state migrations.
Reef, hanthor and the hub stay on the stock image that `hive-upgrade` manages.

| File (installed under `/var/srv/hives-host/canary/` on the active host) | Purpose |
|---|---|
| `canary-deploy.sh` | Takes a full copy of `/var/srv/hives/school` and backs up the compose host layer and `hive-upgrade`. Then it writes `pin/school`, installs the pin-aware `hive-upgrade`, points school's binary and dashboard mounts at the fork build (`bin/hive-6.108.0-stacked-<sha>-amd64`), recreates school only, and starts the 30-minute watch. |
| `canary-watch.sh` | Every minute for 30 minutes it checks that the container is up with no restarts, the binary is the canary, `/api/health` returns 200, the agent count has not dropped, pi/Kiro wiring is present, there are no panics, and there is no ERROR spike. At the end it also requires at least one completed governor eval and relay task activity. Any failure runs the rollback. |
| `canary-update.sh <bin> <dash>` | Swaps the pinned canary build for a newer one (staged in `canary/`), updates `canary-env.sh` and restarts the watch. |
| `canary-rollback.sh [--restore-data] [reason]` | Puts school back on `bin/hive-6.108.0-amd64`, removes `pin/school`, recreates school and, with `--restore-data`, restores the pre-canary copy of school's directory. |

The fork binary keeps `hive-upgrade`'s version detection working: its name (`hive-6.108.0-stacked-…`)
does not match `hive-X.Y.Z-amd64`, so the running version is still read from reef's mount. While
`pin/school` exists, the nightly upgrade skips school's compose block and never deletes a binary the
compose still mounts.

Rollback: `sudo /var/srv/hives-host/canary/canary-rollback.sh "reason"`.
