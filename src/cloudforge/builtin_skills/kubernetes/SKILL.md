---
name: kubernetes
description: Kubernetes deployments - manifests, Helm charts, rollout and pod debugging, resources, probes, config and secrets.
keywords: [kubernetes, k8s, kubectl, pod, pods, deployment, helm, namespace, ingress, rancher, rollout, manifest, configmap, crashloopbackoff]
allowed_tools: []
---

# Kubernetes

- Diagnose read-only first: `kubectl get`, `describe`, `logs`, `get events`; confirm the current context and namespace before anything else.
- Pod problems: check status/reason (CrashLoopBackOff, ImagePullBackOff, OOMKilled, Pending), events, previous logs (`--previous`), probes and resource limits.
- Review manifests for: resource requests/limits, liveness/readiness probes, replicas/PDB, securityContext (non-root), image tags (no `latest`), ConfigMap/Secret usage (never print secret values).
- Helm: `helm template`/`--dry-run` and `helm diff` before upgrade; keep environment values in separate values files.
- Never apply, delete, scale or restart without explicit approval and stating the target cluster/namespace.
