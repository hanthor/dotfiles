#!/bin/sh
# Tekton TaskRun pods prefer bihar (24 cores, 1.7 TB free) so CI leaves
# karnataka to hive-lite sessions, VMs and Konflux. Preferred, not required:
# a run whose PVC is bound on karnataka still schedules there.
kubectl -n tekton-pipelines patch cm config-defaults --type merge -p '{"data":{"default-pod-template":"affinity:\n  nodeAffinity:\n    preferredDuringSchedulingIgnoredDuringExecution:\n      - weight: 100\n        preference:\n          matchExpressions:\n            - {key: kubernetes.io/hostname, operator: In, values: [bihar]}\n"}}'
