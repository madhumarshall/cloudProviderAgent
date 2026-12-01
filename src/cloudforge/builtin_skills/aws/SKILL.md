---
name: aws
description: Amazon Web Services operations - accounts, IAM, VPC, EC2, EKS, Lambda, S3, RDS, CloudWatch, CloudTrail, Organizations, cost.
keywords: [aws, amazon, s3, ec2, eks, lambda, cloudwatch, cloudtrail, iam, vpc, cloudformation, dynamodb, sqs, sns, rds, kms, route53, ecs, sso, organizations, guardduty]
cloud: aws
allowed_tools: []
---

# AWS

- Start with `cloud_status` (sts get-caller-identity); state account id, profile and region before any change. Use `cloud_cli` with cloud=aws.
- Read-only first: `describe-*`, `list-*`, `get-*`; limit output with `--query`, `--max-items`, `--output json`.
- IAM: least privilege; roles over users; no `*` actions/resources; MFA; avoid long-lived keys. Review with `iam list-attached-role-policies`, `iam simulate-principal-policy`, Access Analyzer (`accessanalyzer list-findings`), credential report (`iam generate-credential-report` then `get-credential-report`). Feed policy JSON to `plugin_iam_policy_analyzer` (cloud=aws).
- Network: security groups minimal, no 0.0.0.0/0 on admin/DB ports, private subnets for data stores, VPC flow logs; feed `ec2 describe-security-groups` output to `plugin_open_ingress_check`.
- Data: S3 Block Public Access (account + bucket), default encryption (KMS), versioning, access logging; RDS not public, encrypted, backups on.
- Detection: CloudTrail multi-region + log validation, Config, GuardDuty, Security Hub.
- Compute: EKS (`eks describe-cluster`, then kubeconfig and the kubernetes skill), Lambda (roles, env vars, timeouts), ECS.
- Cost: `ce get-cost-and-usage`, unattached EBS, idle EIPs/NAT, oversized instances.
- Changes: prefer CloudFormation/Terraform; dry-run / change sets first; destructive calls need explicit user approval.
