---
name: cloud-login-help
description: Help the user authenticate to AWS, Azure or Google Cloud - SSO, device code, service principals, ADC, managed identity, assume-role.
keywords: [login, authenticate, credentials, sso, expired token, not logged in, unable to locate credentials, az login, gcloud auth, assume role, profile, mfa]
cloud: any
allowed_tools: []
---

# Cloud login help

- Diagnose with `cloud_status`; usual causes: expired SSO, wrong profile/subscription/project, missing env credentials.
- You cannot log in for the user and must never ask for secrets in chat. Tell them to run `/cloud login <aws|azure|gcp> [method]` (REPL) or `cloudforge cloud login <cloud>`.
- Methods: AWS sso-login/sso-device/keys/env/assume-role/instance-role; Azure browser/device/service-principal/managed-identity; GCP browser/headless/adc/service-account/impersonate/workload.
- Prefer short-lived credentials (SSO, device code, managed identity, workload identity) over static keys.
