"""Analyze an IAM / RBAC policy document for over-broad access (AWS IAM policy, Azure role definition, GCP IAM policy)."""

import json

DESCRIPTION = ("Offline policy risk check. Paste/pass an AWS IAM policy JSON, an Azure role definition JSON, or a GCP IAM policy JSON "
               "(gcloud ... get-iam-policy --format=json) and get findings for wildcards, public principals and privilege-escalation paths.")
SCHEMA = {
    "type": "object",
    "properties": {
        "cloud": {"type": "string", "enum": ["aws", "azure", "gcp"]},
        "policy": {"type": "string", "description": "The policy document as JSON text."},
        "path": {"type": "string", "description": "Alternative: path to a JSON file inside the workspace."},
    },
    "required": ["cloud"],
}

AWS_ESCALATION = {
    "iam:passrole", "iam:createaccesskey", "iam:createloginprofile", "iam:updateloginprofile", "iam:attachuserpolicy", "iam:attachrolepolicy",
    "iam:attachgrouppolicy", "iam:putuserpolicy", "iam:putrolepolicy", "iam:putgrouppolicy", "iam:createpolicyversion", "iam:setdefaultpolicyversion",
    "iam:updateassumerolepolicy", "iam:addusertogroup", "lambda:updatefunctioncode", "lambda:createfunction", "sts:assumerole",
    "ec2:runinstances", "cloudformation:createstack", "glue:createdevendpoint", "ssm:sendcommand", "ssm:startsession",
}  # fmt: skip
GCP_PRIMITIVE = {"roles/owner", "roles/editor"}
GCP_RISKY = {"roles/iam.serviceaccountuser", "roles/iam.serviceaccounttokencreator", "roles/iam.serviceaccountkeyadmin", "roles/iam.securityadmin",
             "roles/resourcemanager.organizationadmin", "roles/iam.workloadidentityuser"}  # fmt: skip


def _as_list(v):
    return v if isinstance(v, list) else ([] if v is None else [v])


def _aws(doc):
    out = []
    for i, st in enumerate(_as_list(doc.get("Statement"))):
        if st.get("Effect") != "Allow":
            continue
        actions = [str(a).lower() for a in _as_list(st.get("Action"))]
        resources = [str(r) for r in _as_list(st.get("Resource"))]
        where = f"Statement[{i}]" + (f" (Sid={st['Sid']})" if st.get("Sid") else "")
        if "*" in actions and "*" in resources:
            out.append(("critical", where, "Allow * on * (full administrator access)"))
        elif "*" in actions:
            out.append(("high", where, "Allow Action '*' on specific resources"))
        elif any(a.endswith(":*") for a in actions):
            out.append(("medium" if "*" not in resources else "high", where, f"service-wide wildcard actions: {', '.join(a for a in actions if a.endswith(':*'))}"))
        if "NotAction" in st:
            out.append(("high", where, "Allow with NotAction grants everything except the listed actions"))
        esc = sorted(a for a in actions if a in AWS_ESCALATION)
        if esc and ("*" in resources or not resources):
            out.append(("high", where, f"privilege-escalation capable actions on Resource '*': {', '.join(esc)}"))
        principal = st.get("Principal")
        if principal == "*" or (isinstance(principal, dict) and "*" in _as_list(principal.get("AWS"))):
            out.append(("critical" if not st.get("Condition") else "medium", where, "Principal '*' (public) " + ("without any Condition" if not st.get("Condition") else "restricted only by a Condition - verify it")))
        if "*" in resources and not st.get("Condition") and "*" not in actions and not esc and any(a.split(":")[-1].startswith(("delete", "terminate", "put", "create")) for a in actions):
            out.append(("medium", where, "write/delete actions on Resource '*' with no Condition"))
    return out


def _azure(doc):
    out = []
    for p in _as_list(doc.get("permissions")) or [doc]:
        actions = [str(a).lower() for a in _as_list(p.get("actions"))]
        data = [str(a).lower() for a in _as_list(p.get("dataActions"))]
        if "*" in actions:
            out.append(("critical" if not p.get("notActions") else "high", "permissions", "actions '*' (all control-plane operations)" + (f" except {p['notActions']}" if p.get("notActions") else "")))
        if "*" in data:
            out.append(("high", "permissions", "dataActions '*' (all data-plane operations)"))
        if any(a.startswith("microsoft.authorization/") and (a.endswith("/write") or a.endswith("/*")) for a in actions):
            out.append(("high", "permissions", "can modify role assignments/definitions (Microsoft.Authorization/*): privilege-escalation path"))
    scopes = [str(s) for s in _as_list(doc.get("assignableScopes"))]
    if "/" in scopes:
        out.append(("high", "assignableScopes", "assignable at root scope '/' (all subscriptions)"))
    return out


def _gcp(doc):
    out = []
    for b in _as_list(doc.get("bindings")):
        role = str(b.get("role", "")).lower()
        members = [str(m) for m in _as_list(b.get("members"))]
        where = f"binding {b.get('role')}"
        if any(m in ("allUsers", "allAuthenticatedUsers") for m in members):
            out.append(("critical", where, "granted to allUsers/allAuthenticatedUsers (public)"))
        if role in GCP_PRIMITIVE:
            out.append(("high", where, "primitive role (too broad); use a predefined/custom role"))
        if role in GCP_RISKY or role.endswith("admin"):
            out.append(("medium", where, "powerful role (impersonation/admin); confirm it is required"))
        if b.get("condition") is None and any(m.startswith("user:") for m in members) and role in GCP_PRIMITIVE | GCP_RISKY:
            out.append(("medium", where, "individual users hold a powerful role without an IAM condition; prefer groups"))
    return out


def run(args):
    text = args.get("policy")
    if not text and args.get("path"):
        with open(args["path"], encoding="utf-8") as f:
            text = f.read()
    if not text:
        return {"error": "provide 'policy' (JSON text) or 'path'"}
    doc = json.loads(text) if isinstance(text, str) else text
    findings = {"aws": _aws, "azure": _azure, "gcp": _gcp}[args["cloud"]](doc)
    order = {"critical": 0, "high": 1, "medium": 2}
    findings.sort(key=lambda f: order[f[0]])
    return {"cloud": args["cloud"], "findings": [{"severity": s, "where": w, "issue": m} for s, w, m in findings],
            "summary": f"{len(findings)} finding(s)" if findings else "no obvious over-broad access found (not a proof of least privilege)"}
