"""Summarize a Terraform plan (terraform show -json plan.out) and flag risky changes."""

import json

DESCRIPTION = ("Summarize a Terraform plan JSON: counts of create/update/delete/replace and flags for deletions, replacements and "
               "IAM/network/security resources. Create the JSON with: terraform show -json <planfile> > plan.json")
SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Path to the plan JSON inside the workspace."},
        "json": {"type": "string", "description": "Alternative: the plan JSON text."},
    },
}

SENSITIVE_HINTS = ("iam", "role", "policy", "security_group", "firewall", "nsg", "network_acl", "kms", "key_vault", "secret", "public",
                   "bucket_policy", "route", "role_assignment", "service_account")  # fmt: skip


def run(args):
    text = args.get("json")
    if not text and args.get("path"):
        with open(args["path"], encoding="utf-8") as f:
            text = f.read()
    if not text:
        return {"error": "provide 'path' or 'json'"}
    plan = json.loads(text)
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0, "no-op": 0, "read": 0}
    destructive, sensitive = [], []
    for rc in plan.get("resource_changes", []):
        acts = rc.get("change", {}).get("actions", [])
        if acts == ["no-op"]:
            counts["no-op"] += 1
            continue
        if acts == ["read"]:
            counts["read"] += 1
            continue
        kind = "replace" if set(acts) == {"create", "delete"} else ("delete" if "delete" in acts else ("create" if "create" in acts else "update"))
        counts[kind] += 1
        addr = rc.get("address", "?")
        if kind in ("delete", "replace"):
            destructive.append(f"{kind}: {addr}")
        if any(h in rc.get("type", "") for h in SENSITIVE_HINTS):
            sensitive.append(f"{kind}: {addr} ({rc.get('type')})")
    return {"counts": counts, "destroys_or_replaces": destructive[:50], "security_relevant_changes": sensitive[:50],
            "warning": "plan destroys or replaces resources - review before apply" if destructive else None}
