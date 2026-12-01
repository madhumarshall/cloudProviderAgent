---
name: release-deployment
description: Release and deployment - versioning, build artifacts, environment promotion, rollout, rollback, post-deploy verification.
keywords: [release, releasing, rollout, rollback, promote, promotion, hotfix, versioning, tag, changelog, canary, blue-green, go-live]
allowed_tools: []
---

# Release and deployment

- Confirm target environment, version and artifact; promote the same artifact through dev -> qa -> uat -> prod.
- Pre-checks: green pipeline, migrations reviewed and backward compatible, config/secrets present in the target, feature flags set.
- Prefer rolling/canary/blue-green; define the rollback command before deploying.
- Post-deploy: health endpoints, error rate and latency in the logs/metrics backend, smoke tests.
- Never deploy, restart, scale or run migrations without explicit approval naming the environment.
