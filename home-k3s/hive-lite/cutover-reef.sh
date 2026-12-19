#!/bin/bash
# Move the reef spoke between its systemd unit and Kubernetes (tuna-os/hive#378).
#   cutover-reef.sh to-k8s     stop the unit, final sync into the PVC, start the pod
#   cutover-reef.sh to-host    stop the pod, sync state back, start the unit
# Never two daemons on one hive.db: each direction stops one side first.
set -euo pipefail
NS=hive-lite
HOSTDATA=/var/home/james/.local/share/hive-lite/reef
HOSTLOG=/home/james/.local/state/hive-lite/reef.log
PODLOG=/var/lib/hive-lite/logs/reef.log
pvdir() { kubectl get pv "$(kubectl -n $NS get pvc "$1" -o jsonpath='{.spec.volumeName}')" -o jsonpath='{.spec.hostPath.path}{.spec.local.path}'; }
DATA=$(pvdir reef-data)
dropin=$HOME/.config/systemd/user/hive-lite-deploy.service.d/spokes.conf

case "${1:-}" in
to-k8s)
	mkdir -p "$(dirname "$dropin")"
	printf '[Service]\nEnvironment=HIVE_LITE_SPOKES=school\n' >"$dropin" # the deployer leaves reef alone
	systemctl --user daemon-reload
	systemctl --user stop hive-lite@reef
	systemctl --user disable hive-lite@reef 2>/dev/null || true
	sudo rsync -a --delete "$HOSTDATA/" "$DATA/"
	sudo chown -R 1000:1000 "$DATA"
	if [ ! -L "$HOSTLOG" ]; then
		sudo install -o 1000 -g 1000 -m 0644 /dev/null "$PODLOG.tmp"
		sudo sh -c "cat '$HOSTLOG' >> '$PODLOG.tmp' && mv '$PODLOG.tmp' '$PODLOG'"
		mv "$HOSTLOG" "$HOSTLOG.host"
		ln -s "$PODLOG" "$HOSTLOG"
	fi
	kubectl -n $NS scale deployment/hive-lite-reef --replicas=1
	kubectl -n $NS rollout status deployment/hive-lite-reef --timeout=180s
	;;
to-host)
	kubectl -n $NS scale deployment/hive-lite-reef --replicas=0
	kubectl -n $NS wait --for=delete pod -l hive-lite/spoke=reef,app.kubernetes.io/component=daemon --timeout=120s || true
	sudo rsync -a --delete "$DATA/" "$HOSTDATA/"
	sudo chown -R james:james "$HOSTDATA"
	if [ -L "$HOSTLOG" ]; then
		rm "$HOSTLOG"
		cp "$PODLOG" "$HOSTLOG"
	fi
	rm -f "$dropin"
	systemctl --user daemon-reload
	systemctl --user enable --now hive-lite@reef
	;;
*)
	echo "usage: $0 to-k8s | to-host" >&2
	exit 2
	;;
esac
