---
name: cloud-iac
description: Infrastructure as code and cloud - Terraform, AWS basics, networking, IAM, environment configuration.
keywords: [terraform, aws, cloud, iac, infrastructure, s3, ec2, iam, vpc, cloudformation, eks, lambda, azure, gcp]
allowed_tools: []
---

# Cloud / Infrastructure as code

- Read-only first: `terraform validate`, `terraform plan`; never `apply`/`destroy` without explicit approval and a reviewed plan.
- Least-privilege IAM; no wildcard actions/resources without justification; no credentials in code or state files committed to git.
- Keep environments (dev/qa/uat/prod) in separate variable files/workspaces; tag resources.
- Prefer managed services and private networking; call out cost and blast-radius of every change.
