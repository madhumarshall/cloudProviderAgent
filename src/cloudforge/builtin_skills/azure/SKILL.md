---
name: azure
description: Microsoft Azure operations - subscriptions, Entra ID, RBAC, VNets, VMs, AKS, App Service, Storage, Key Vault, Monitor, Policy, cost.
keywords: [azure, az, entra, aad, rbac, subscription, vnet, nsg, aks, key vault, keyvault, app service, bicep, arm, azure monitor, defender, management group, resource group, blob]
cloud: azure
allowed_tools: []
---

# Azure

- Start with `cloud_status` (`az account show`); state tenant, subscription and resource group before any change. Use `cloud_cli` with cloud=azure and pass `--subscription <id>` explicitly when several exist.
- Read-only first: `list`, `show`, `graph query` (Resource Graph); use `--query` (JMESPath) and `-o json`.
- RBAC: least privilege, narrowest scope, groups and managed identities. Review `role assignment list --all --include-inherited`; flag Owner/Contributor/User Access Administrator at subscription or management-group scope; custom roles via `plugin_iam_policy_analyzer` (cloud=azure).
- Entra ID: `ad user/group/sp/app list`; conditional access/MFA state may need Graph/portal - report gaps, do not guess.
- Network: `network nsg list` -> `plugin_open_ingress_check` (cloud=azure); private endpoints, no public IPs on data services, Bastion/Firewall.
- Data/secrets: Storage (no public blob access, HTTPS only, TLS 1.2), Key Vault (RBAC, purge protection, soft delete). Never reveal secret values.
- Security/governance: Defender for Cloud (`security assessment list`), Azure Policy (`policy state list`), Activity Log, diagnostic settings.
- Compute: AKS (`aks show`, `aks get-credentials` then kubernetes skill), VMs, App Service/Functions.
- Changes: prefer Bicep/Terraform; `az deployment ... what-if` first; destructive calls need explicit approval.
