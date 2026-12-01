---
name: cloud-security-audit
description: Security posture review of a cloud account - IAM, public exposure, encryption, logging, CIS-style checks and prioritized findings.
keywords: [security audit, cis benchmark, posture, hardening, misconfiguration, public exposure, compliance, least privilege, security review, vulnerabilities, audit]
cloud: any
allowed_tools: []
---

# Cloud security audit

1. Confirm scope (cloud, account/subscription/project, region) with `cloud_status`.
2. Check: identity (root/admin use, MFA, old keys, wildcard policies, public principals), network exposure (open ingress, public IPs/endpoints), data (public buckets/blobs, unencrypted storage/DBs, public snapshots), logging (audit trail on, retention), secrets, Defender/GuardDuty/SCC enabled.
3. Read-only calls plus offline plugins `plugin_iam_policy_analyzer` and `plugin_open_ingress_check` on fetched JSON.
4. Report a table: severity, resource id, finding, evidence (command), fix (least privilege, IaC snippet). Separate observed from inferred; list what you could not check.
5. Never apply fixes unless asked.
