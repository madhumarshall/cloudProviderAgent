---
name: cloud-incident-response
description: Cloud outage and incident triage - recent changes, audit logs, health events, networking and identity failures, with a timeline.
keywords: [incident, outage, down, unreachable, timeout, 5xx, failing, degraded, root cause, rca, throttling, access denied, forbidden, unauthorized, health]
cloud: any
allowed_tools: []
---

# Cloud incident response

1. Scope: what fails, since when, which account/region. Check service-health events first (AWS Health, Azure Service Health, GCP status).
2. Find recent changes in audit logs (CloudTrail `lookup-events`, Azure Activity Log, GCP `logging read`) around the start time.
3. Walk the path: DNS -> LB/gateway -> network rules/routes -> compute/container health -> dependencies -> quotas/throttling -> IAM (AccessDenied/403 details).
4. Read-only only; propose mitigations (rollback, scale, rule fix) and wait for approval.
5. Output a timeline, probable cause with evidence, impact, mitigation and follow-ups.
