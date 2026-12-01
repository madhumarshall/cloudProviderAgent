"""Network planning helper (stdlib ipaddress): info, overlap check, split, contains."""

import ipaddress

DESCRIPTION = "CIDR/subnet planner for VPC/VNet design: op=info|overlap|split|contains. Offline, no cloud access."
SCHEMA = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": ["info", "overlap", "split", "contains"]},
        "cidrs": {"type": "array", "items": {"type": "string"}, "description": "CIDRs (info/overlap use all; split/contains use the first)."},
        "new_prefix": {"type": "integer", "description": "split: prefix length of the subnets to create (e.g. 24)."},
        "ip": {"type": "string", "description": "contains: IP address to test."},
    },
    "required": ["op", "cidrs"],
}

RESERVED = {"aws": 5, "azure": 5, "gcp": 4}  # addresses each cloud reserves per subnet


def run(args):
    nets = [ipaddress.ip_network(c, strict=False) for c in args["cidrs"]]
    op = args["op"]
    if op == "info":
        return [{"cidr": str(n), "addresses": n.num_addresses, "first": str(n[0]), "last": str(n[-1]), "private": n.is_private,
                 "usable_aws_azure": max(n.num_addresses - RESERVED["aws"], 0), "usable_gcp": max(n.num_addresses - RESERVED["gcp"], 0)} for n in nets]
    if op == "overlap":
        pairs = [(str(a), str(b)) for i, a in enumerate(nets) for b in nets[i + 1:] if a.version == b.version and a.overlaps(b)]
        return {"overlaps": pairs, "ok": not pairs}
    if op == "split":
        new = int(args["new_prefix"])
        if new <= nets[0].prefixlen:
            return {"error": "new_prefix must be longer than the network's prefix"}
        subs = list(nets[0].subnets(new_prefix=new))
        return {"count": len(subs), "subnets": [str(s) for s in subs[:64]], "truncated": len(subs) > 64}
    if op == "contains":
        ip = ipaddress.ip_address(args["ip"])
        return {"contains": ip in nets[0]}
    return {"error": f"unknown op {op}"}
