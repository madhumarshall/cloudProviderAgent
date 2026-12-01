---
name: gcp
description: Google Cloud operations - projects, IAM, VPC firewall, Compute Engine, GKE, Cloud Run, Cloud Storage, BigQuery, logging, org policy, billing.
keywords: [gcp, google cloud, gcloud, gke, gcs, bigquery, cloud run, compute engine, cloud functions, pubsub, service account, firewall, org policy, cloud logging, folder, workload identity]
cloud: gcp
allowed_tools: []
---

# Google Cloud

- Start with `cloud_status` (`gcloud auth list`); state account and project before any change. Use `cloud_cli` with cloud=gcp, pass `--project <id>`, use `--format=json` and `--filter`/`--limit`.
- IAM: `projects get-iam-policy <p> --format=json` -> `plugin_iam_policy_analyzer` (cloud=gcp). Avoid roles/owner, roles/editor, allUsers/allAuthenticatedUsers, user-managed SA keys (`iam service-accounts keys list`), broad serviceAccountUser/TokenCreator. Prefer Workload Identity.
- Network: `compute firewall-rules list --format=json` -> `plugin_open_ingress_check` (cloud=gcp); Private Google Access, Cloud NAT, VPC Service Controls, no external VM IPs.
- Data: GCS uniform bucket-level access + public access prevention; BigQuery dataset ACLs; Cloud SQL private IP/SSL/backups.
- Governance/detection: org policies, Cloud Audit Logs (`logging read`), Security Command Center, asset inventory (`asset search-all-resources`).
- Compute: GKE (`container clusters describe`, `get-credentials` then kubernetes skill), Cloud Run, Functions.
- Cost: billing export in BigQuery, `recommender recommendations list`.
- Changes: prefer Terraform; destructive calls need explicit approval.
