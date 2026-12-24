# Home k3s cluster

karnataka and bihar form **one k3s cluster** (v1.36.5+k3s1) since 2026-12-19:

| | karnataka | bihar |
|---|---|---|
| Role | the only server, embedded etcd | agent |
| Service | `k3s.service` | `k3s-agent.service` |
| Taint | none | `tuna-os/slow-link=true:NoSchedule` |
| Config | `/etc/rancher/k3s/config.yaml`, copy in `home-k3s/karnataka/` | `/etc/rancher/k3s/config.yaml` on the host only |

The hosts are not on the same LAN, so all cluster traffic uses the tailnet. bihar's
Wi-Fi uplink is slow, hence the taint.

**What runs on the cluster is in git.** Flux applies
[tuna-os/cluster](https://github.com/tuna-os/cluster) (CI, caches, hive-lite) and the
private `hanthor/home-cluster` (personal services). etcd, snapshots and the restore
steps are in tuna-os/cluster
[`docs/control-plane.md`](https://github.com/tuna-os/cluster/blob/main/docs/control-plane.md).

> **Do not run `home-k3s/bihar/install-host.sh` or `reset-k3s.sh`.** They belong to
> the separate k3s server that bihar ran before 2026-12-19.

## Shared design

- The k3s binary is in `/var/usrlocal/bin/k3s`. `/usr` is read-only on bootc.
  `k3s.service` waits for the tailnet (`k3s-wait-tailnet`).
- The API server, kubelet and node IP bind to the **tailnet IP only**.
  Flannel uses `tailscale0`.
- traefik and servicelb are disabled. Services are exposed with `tailscale serve`
  on karnataka.
- Pod DNS uses `resolv.conf` (1.1.1.1 and 1.0.0.1).
- SELinux on the host stays enforcing. The k3s SELinux module cannot be installed
  on bootc.

### firewalld (required: without these rules metrics-server fails and pods cannot resolve DNS)

```bash
# cni0 goes in the internal zone; pods can reach the kubelet
firewall-cmd --permanent --zone=internal --change-interface=cni0
firewall-cmd --permanent --zone=internal --add-rich-rule='rule family=ipv4 source address=10.42.0.0/16 destination address=<tailnet-ip>/32 port port=10250 protocol=tcp accept'
# pods can reach the internet
firewall-cmd --permanent --new-policy k3s-pod-egress
firewall-cmd --permanent --policy k3s-pod-egress --set-target CONTINUE
firewall-cmd --permanent --policy k3s-pod-egress --add-ingress-zone internal
firewall-cmd --permanent --policy k3s-pod-egress --add-egress-zone public
firewall-cmd --permanent --policy k3s-pod-egress --add-rich-rule='rule family=ipv4 source address=10.42.0.0/16 accept'
# karnataka only: API from the tailnet
firewall-cmd --permanent --zone=public --add-rich-rule='rule family=ipv4 source address=100.64.0.0/10 destination address=<tailnet-ip>/32 port port=6443 protocol=tcp accept'
```

On karnataka, [`home-k3s/firewall.sh`](https://github.com/hanthor/dotfiles/blob/master/home-k3s/firewall.sh)
manages these rules. `--check` is read-only. `--apply` never reloads firewalld.

#### Activate and roll back pod egress on karnataka

firewalld creates policies only in the permanent configuration, so `k3s-pod-egress`
starts to work at the next reload or boot. **Do this only with a working console on
karnataka**, not over SSH alone. Run the commands as root from `home-k3s/`.

1. Look at the current state:

   ```bash
   ./firewall.sh --check                # success: the policy is already loaded
   ./firewall-egress-bridge.sh --status # is the temporary bridge in use?
   grep FirewallBackend /etc/firewalld/firewalld.conf # stop if this is iptables
   diff <(firewall-cmd --list-all-zones) <(firewall-cmd --permanent --list-all-zones)
   ```

   A reload drops every setting that is only in the runtime configuration, including
   the bridge. Understand each difference before you continue. If `--check` succeeds,
   a reload or boot has already loaded the policy: skip step 2, but still test the
   rollback.
2. Stage the policy with `./firewall.sh --apply`. Exit status 1 with "Permanent
   k3s-pod-egress staged; runtime policy is absent" is expected here. Stop on any
   other error.
3. Arm the rollback, then reload:

   ```bash
   systemd-run --unit=k3s-pod-egress-rollback --on-active=10m /bin/sh -c \
     'firewall-cmd --permanent --delete-policy=k3s-pod-egress && firewall-cmd --reload'
   systemctl is-active k3s-pod-egress-rollback.timer && firewall-cmd --reload
   ```

4. Run the checks below. The first time, let the timer fire: this tests the rollback.
   Make sure that the policy is gone and that a new SSH session works, then do steps
   2 and 3 again. When the checks pass, keep the policy:

   ```bash
   systemctl stop k3s-pod-egress-rollback.timer
   ./firewall-egress-bridge.sh --cleanup # only if --status showed a managed bridge
   ```

5. Reboot with the console open, and run the checks again. The timer does not survive a
   reboot, so recovery from here is by hand.

Checks:

- Open a **new** SSH session from another machine.
- `./firewall.sh --check` succeeds.
- `firewall-cmd --info-policy=gateway-lan-to-world` shows `disable: yes`. If not, that
  wider policy can hide a fault in `k3s-pod-egress`.
- A pod gets HTTP status 200 (the taint keeps it off bihar):

  ```bash
  kubectl run egress-check --rm -i --restart=Never --image=docker.io/curlimages/curl -- \
    -sSL -m 20 -o /dev/null -w '%{http_code}\n' https://cloud-images.ubuntu.com/
  ```

To recover from the console at any time (pods lose internet access again):

```bash
firewall-cmd --permanent --delete-policy=k3s-pod-egress && firewall-cmd --reload
# if firewalld does not start:
firewall-offline-cmd --delete-policy=k3s-pod-egress && systemctl restart firewalld
```

## Secrets encryption at rest

`secrets-encryption: true` in `home-k3s/karnataka/config.yaml` makes the API server encrypt
Secrets before it writes them to etcd. It is set **only on karnataka**. bihar is an agent:
it has no datastore, and `secrets-encryption` is a server option.

What it does not protect:

- The key is on karnataka's own disk
  (`/var/lib/rancher/k3s/server/cred/encryption-config.json`).
- Each etcd snapshot also holds the key, encrypted with the server token. bihar has both the
  snapshot copies and that token (`/etc/rancher/k3s/join-token`), so a person who takes
  bihar's disk can still read the Secrets.
- Application data in volumes (Stalwart, MariaDB) is not encrypted.

Only [disk encryption](bihar.md#disk-encryption) covers these cases.

### Activate on karnataka

Merging the config does not change the host. The order is important: `enable` comes
**before** the restart ([k3s procedure](https://docs.k3s.io/cli/secrets-encrypt#enable-secrets-encryption-on-an-existing-cluster)).
The API is unavailable during each restart; pods keep running. Run as root:

1. Take a snapshot and look at the current state:

   ```bash
   k3s etcd-snapshot save --name pre-secrets-encryption
   k3s secrets-encrypt status   # Disabled, no configuration file found
   ```

2. Run `k3s secrets-encrypt enable`.
3. Add `secrets-encryption: true` to `/etc/rancher/k3s/config.yaml`. Edit the file on the
   host; do not run `home-k3s/install-host.sh`, whose older config has no etcd settings.
4. Restart, and check the state:

   ```bash
   systemctl restart k3s
   k3s secrets-encrypt status   # Disabled, stage "start", all hashes match
   ```

5. Create the key and encrypt all existing Secrets:

   ```bash
   k3s secrets-encrypt rotate-keys
   k3s secrets-encrypt status   # repeat until stage "reencrypt_finished"
   ```

   **Then wait 15 minutes before you restart.** etcd still has the old plain-text revisions
   until the API server compacts them (every 5 minutes, one interval behind). k3s
   defragments etcd when it starts, and that removes only revisions that are already
   compacted.

   ```bash
   systemctl restart k3s
   k3s secrets-encrypt status   # Enabled, reencrypt_finished, all hashes match
   ls /var/lib/rancher/k3s/server/db/etcd/member/wal   # keep this list for step 6
   ```

6. `status` says nothing about older copies on disk. When the cluster is healthy, remove
   the plain-text copies that are left:

   - **Snapshots from before the restart in step 5.** Delete `pre-secrets-encryption`
     (`k3s etcd-snapshot ls`, then `k3s etcd-snapshot delete <name>`). The scheduled ones
     expire after two days on karnataka and three on bihar.
   - **The old SQLite datastore.** The change to etcd on 2026-12-19 renamed it to
     `state.db.migrated`. Nothing uses it and it does not expire:

     ```bash
     ls -la /var/lib/rancher/k3s/server/db/
     rm -f /var/lib/rancher/k3s/server/db/state.db{.migrated,-wal,-shm}
     ```

   - **Old etcd directories.** A snapshot restore leaves `etcd-old-<timestamp>`. Look in the
     list above and in `/var/lib/tuna-ci-scratch/`, and delete each one you find. Do **not**
     delete `/var/lib/tuna-ci-scratch/k3s-etcd`: that is the live data.
   - **Data hidden under the etcd mount.** The live directory is a bind mount, so files from
     before the move to that disk can still be below it. Look without unmounting:

     ```bash
     mountpoint /var/lib/rancher/k3s/server/db/etcd &&
       mkdir -p /run/var-below && mount --bind /var /run/var-below &&
       ls -la /run/var-below/lib/rancher/k3s/server/db/etcd/
     ```

     If it says "is not a mountpoint", stop: that directory is the live data. If the list
     shows a `member` directory, delete it, only through the `/run/var-below` path:

     ```bash
     rm -r /run/var-below/lib/rancher/k3s/server/db/etcd/member
     ```

     Then run `umount /run/var-below`.

   - **etcd's write-ahead log.** It holds recent writes, also the plain-text ones. Do not
     delete it: etcd replaces the files itself. This is complete when no `.wal` file from the
     list in step 5 is left.
   - **bihar.** `/var/backups/bihar-pre-join` has the state of its former server and does not
     expire. Also look for `/var/lib/rancher/k3s/server/db`, which an agent does not need. The
     owner decides when to delete them.

   Deleted data can stay readable on the disk blocks for some time. Only disk encryption
   covers that.

To rotate the key later, do step 5 only.

To turn encryption off, do **not** just remove the option: the API server then cannot read
the Secrets. Run `k3s secrets-encrypt disable`, restart, and run
`k3s secrets-encrypt reencrypt --force --skip`.

## History: two clusters and KubeStellar (until 2026-12-19)

> bihar was a separate cluster and the KubeStellar hub. The hub is gone. Its agents
> (`open-cluster-management*` namespaces) still run on karnataka with nothing to
> connect to. The rest of this section describes the old setup.

KubeStellar 0.30.2 core chart (`oci://ghcr.io/kubestellar/kubestellar/core-chart`):

- **ITS `its1`:** vcluster with the OCM cluster-manager.
- **WDS `wds1`:** where you apply workloads.
- Both are served at `https://<name>.100.103.44.48.sslip.io:9443`. Port 9443 is open
  to the tailnet only.
- kubectl contexts on bihar: `bihar`, `its1`, `wds1` (in `~/.kube/config`).
- The join command is in `bihar:~/.kube/its1-join.cmd`. **It is a secret.**

Workload execution clusters (joined with `clusteradm` 1.0.0 `--singleton`):

| Cluster | Labels |
|---|---|
| bihar | `location-group=home name=bihar cpu=intel role=hub` |
| karnataka | `location-group=home name=karnataka cpu=amd gpu=amd kubevirt=true` |

Use it like this: apply manifests with `kubectl --context wds1`, and add a
`BindingPolicy` with a `clusterSelectors` label match. Set
`wantSingletonReportedState: true` to get status back from one cluster. Notes are
in [`home-k3s/bihar/KUBESTELLAR.md`](https://github.com/hanthor/dotfiles/blob/master/home-k3s/bihar/KUBESTELLAR.md).

### Problems found during installation (2026-11-17)
- If metrics-server is not ready, the KubeFlex hooks fail with "stale GroupVersion
  discovery". Correct the firewall, then restart `kubeflex-controller-manager`.
- A failed `ks-core` release stopped on the uninstall-postgresql hook. To recover,
  run `helm uninstall ks-core --no-hooks`, delete the `kubeflex-system`,
  `its1-system` and `wds1-system` namespaces, then install again.
