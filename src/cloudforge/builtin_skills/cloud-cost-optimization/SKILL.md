---
name: cloud-cost-optimization
description: FinOps - find cloud cost drivers and savings (idle resources, rightsizing, commitments, storage tiers, tagging) on AWS, Azure or GCP.
keywords: [cost, finops, billing, savings, spend, budget, rightsizing, idle, reserved, savings plan, cheaper, optimize cost, expensive]
cloud: any
allowed_tools: []
---

# Cloud cost optimization

- Measure first: AWS `ce get-cost-and-usage` (group by SERVICE), Azure Cost Management/`consumption usage list`, GCP billing export in BigQuery. Bound the date range.
- Look for: idle/stopped compute still billed, unattached disks/IPs, oversized instances, NAT/data transfer, old snapshots, hot storage that could be cold, dev environments running 24x7, missing tags.
- Commitments only after rightsizing and 30+ days of steady usage.
- Present estimated monthly savings with assumptions and risk; never delete or resize without explicit approval.
