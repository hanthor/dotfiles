#!/bin/sh
# Tekton TaskRun pods (PaC and Konflux) tolerate bihar's taint and prefer
# bihar (24 cores, 1.7 TB free), leaving karnataka to hive-lite sessions, VMs
# and Konflux's controllers. Preferred, not required: a run whose PVC is bound
# on karnataka still schedules there.
kubectl -n tekton-pipelines patch cm config-defaults --type merge -p '{"data":{"default-pod-template":"tolerations:\n  - {key: tuna-os/slow-link, operator: Exists, effect: NoSchedule}\naffinity:\n  nodeAffinity:\n    preferredDuringSchedulingIgnoredDuringExecution:\n      - weight: 100\n        preference:\n          matchExpressions:\n            - {key: kubernetes.io/hostname, operator: In, values: [bihar]}\n"}}'
