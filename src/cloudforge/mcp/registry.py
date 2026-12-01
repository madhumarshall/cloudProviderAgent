"""Search the official MCP registry (https://registry.modelcontextprotocol.io) for installable servers.

A read-only metadata request. Results are *unverified third-party listings*: CloudForge converts them into a
``ServerConfig`` for the user to review and approve, and never runs anything during the search.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from cloudforge.mcp.store import FieldSpec, ServerConfig

REGISTRY_URL = "https://registry.modelcontextprotocol.io/v0/servers"
Fetch = Callable[[str], dict[str, Any]]


def _fetch(url: str) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "cloudforge"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed https registry URL
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.split("/")[-1].lower()).strip("-")[:40] or "server"


def _fields(env_vars: list[dict[str, Any]]) -> list[FieldSpec]:
    return [
        FieldSpec(name=v["name"], label=v.get("description", v["name"])[:120], secret=bool(v.get("isSecret")),
                  required=bool(v.get("isRequired")), default=str(v.get("default", "") or ""))
        for v in env_vars if v.get("name")
    ]  # fmt: skip


def to_server_config(entry: dict[str, Any]) -> ServerConfig | None:
    """Convert one registry record to a ServerConfig, or None if it has no launchable npm/pypi package or remote."""
    s = entry.get("server", entry)
    name, desc = s.get("name", ""), s.get("description", "")
    if not name:
        return None
    base = {"id": _slug(name), "name": name, "description": desc[:300], "source": "registry",
            "notes": f"From the MCP registry ({name} {s.get('version', '')}). Unverified third-party listing - review before enabling."}  # fmt: skip
    for pkg in s.get("packages", []):
        kind, ident, ver = pkg.get("registryType"), pkg.get("identifier"), pkg.get("version")
        if (pkg.get("transport") or {}).get("type", "stdio") != "stdio" or not ident:
            continue
        pinned = f"{ident}@{ver}" if ver else ident
        if kind == "npm":
            return ServerConfig(**base, command="npx", args=["-y", pinned], fields=_fields(pkg.get("environmentVariables", [])))
        if kind == "pypi":
            return ServerConfig(**base, command="uvx", args=[ident], fields=_fields(pkg.get("environmentVariables", [])))
    for remote in s.get("remotes", []):
        url = remote.get("url", "")
        if remote.get("type") in ("streamable-http", "http") and url.startswith("https://") and "{" not in url:
            slug = base["id"].upper().replace("-", "_")
            fields, header_envs = [], {}
            for h in remote.get("headers", []):
                var = f"{slug}_{re.sub(r'[^A-Za-z0-9]+', '_', h['name']).upper()}"
                header_envs[h["name"]] = var
                fields.append(FieldSpec(name=var, label=h.get("description", h["name"])[:120], secret=bool(h.get("isSecret")), required=bool(h.get("isRequired", True))))
            return ServerConfig(**base, transport="http", url=url, header_envs=header_envs, fields=fields)
    return None


def search_registry(query: str, limit: int = 8, fetch: Fetch = _fetch) -> list[ServerConfig]:
    url = f"{REGISTRY_URL}?{urllib.parse.urlencode({'search': query, 'limit': max(1, min(limit * 3, 50))})}"
    try:
        data = fetch(url)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ConnectionError(f"Could not reach the MCP registry: {exc}") from exc
    out: list[ServerConfig] = []
    seen: set[str] = set()
    for item in data.get("servers", []):
        meta = (item.get("_meta") or {}).get("io.modelcontextprotocol.registry/official", {})
        if meta.get("isLatest") is False:
            continue
        cfg = to_server_config(item)
        if cfg and cfg.id not in seen:
            seen.add(cfg.id)
            out.append(cfg)
        if len(out) >= limit:
            break
    return out
