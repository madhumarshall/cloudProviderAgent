"""Find firewall/security-group rules open to the internet (AWS security groups, Azure NSGs, GCP firewall rules)."""

import json

DESCRIPTION = ("Parse CLI JSON output and list rules open to the whole internet: AWS 'ec2 describe-security-groups', Azure "
               "'network nsg list', GCP 'compute firewall-rules list --format=json'. Offline analysis of output you already fetched.")
SCHEMA = {
    "type": "object",
    "properties": {
        "cloud": {"type": "string", "enum": ["aws", "azure", "gcp"]},
        "json": {"type": "string", "description": "The CLI JSON output text."},
        "path": {"type": "string", "description": "Alternative: a file in the workspace holding that JSON."},
    },
    "required": ["cloud"],
}

SENSITIVE = {22: "SSH", 23: "Telnet", 445: "SMB", 1433: "SQL Server", 3306: "MySQL", 3389: "RDP", 5432: "PostgreSQL", 5900: "VNC",
             6379: "Redis", 9200: "Elasticsearch", 27017: "MongoDB"}  # fmt: skip
OPEN = {"0.0.0.0/0", "::/0", "*", "internet", "any"}


def _label(lo, hi):
    if lo is None:
        return "ALL ports", True
    exposed = [f"{p}/{n}" for p, n in SENSITIVE.items() if lo <= p <= hi]
    return (f"{lo}-{hi}" if lo != hi else str(lo)) + (f" ({', '.join(exposed)})" if exposed else ""), bool(exposed) or hi - lo > 1000


def _range(spec):
    spec = str(spec)
    if spec in ("*", "all"):
        return None, None
    if "-" in spec:
        a, b = spec.split("-", 1)
        return int(a), int(b)
    return int(spec), int(spec)


def _aws(doc):
    out = []
    for sg in doc.get("SecurityGroups", []):
        for perm in sg.get("IpPermissions", []):
            cidrs = [r.get("CidrIp") for r in perm.get("IpRanges", [])] + [r.get("CidrIpv6") for r in perm.get("Ipv6Ranges", [])]
            if not any(c in OPEN for c in cidrs):
                continue
            lo, hi = (None, None) if perm.get("IpProtocol") == "-1" else (perm.get("FromPort"), perm.get("ToPort"))
            label, risky = _label(lo, hi)
            out.append({"resource": f"{sg.get('GroupId')} ({sg.get('GroupName')})", "open_to": "internet", "ports": label, "severity": "high" if risky else "medium"})
    return out


def _azure(doc):
    out = []
    for nsg in doc if isinstance(doc, list) else doc.get("value", [doc]):
        for r in nsg.get("securityRules", []):
            if r.get("direction") != "Inbound" or r.get("access") != "Allow":
                continue
            srcs = [r.get("sourceAddressPrefix")] + list(r.get("sourceAddressPrefixes") or [])
            if not any(str(s).lower() in OPEN for s in srcs if s):
                continue
            ports = [r.get("destinationPortRange")] + list(r.get("destinationPortRanges") or [])
            for p in [p for p in ports if p]:
                label, risky = _label(*_range(p))
                out.append({"resource": f"{nsg.get('name')}/{r.get('name')}", "open_to": "internet", "ports": label, "severity": "high" if risky else "medium"})
    return out


def _gcp(doc):
    out = []
    for fw in doc:
        if fw.get("direction", "INGRESS") != "INGRESS" or fw.get("disabled") or not any(s in OPEN for s in fw.get("sourceRanges", [])):
            continue
        for a in fw.get("allowed", []):
            ports = a.get("ports") or ["all"]
            for p in ports:
                label, risky = _label(*_range(p)) if a.get("IPProtocol") in ("tcp", "udp", "all") else (a.get("IPProtocol"), False)
                out.append({"resource": f"{fw.get('name')} (network {str(fw.get('network', '')).split('/')[-1]})", "open_to": "internet", "ports": label, "severity": "high" if risky else "medium"})
    return out


def run(args):
    text = args.get("json")
    if not text and args.get("path"):
        with open(args["path"], encoding="utf-8") as f:
            text = f.read()
    if not text:
        return {"error": "provide 'json' or 'path'"}
    findings = {"aws": _aws, "azure": _azure, "gcp": _gcp}[args["cloud"]](json.loads(text))
    findings.sort(key=lambda f: f["severity"])
    return {"count": len(findings), "findings": findings[:100], "note": "rules open to 0.0.0.0/0 or '*'; confirm whether each is intended (e.g. public HTTP/HTTPS)"}
