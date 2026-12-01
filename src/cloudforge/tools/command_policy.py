"""Command execution policy: classify argv as allow / approval / deny."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath

from cloudforge.config.settings import Settings

_DENY_PATTERNS = [
    r"\brm\s+(-\w*\s+)*-\w*[rR]\w*[fF]|\brm\s+(-\w*\s+)*-\w*[fF]\w*[rR]",
    r"\brm\s+-rf\b", r"\bdel\b.*\s/[sqf]\b", r"\brd\b\s+/s", r"\brmdir\b.*\s/s",
    r"remove-item\b.*-recurse", r"\bformat\s+[a-z]:", r"\bmkfs\b", r"\bdiskpart\b", r"\bdd\s+if=",
    r"\bshutdown\b", r"\breboot\b", r"\bsudo\b", r"\bchmod\s+-R\s+7", r"\bchown\s+-R",
    r"git\s+push\b.*(--force|-f\b)", r"git\s+reset\s+--hard", r"git\s+clean\s+-\w*f",
    r"\|\s*(sh|bash|powershell|pwsh|cmd)\b", r"\breg\s+(add|delete)\b", r"\bnet\s+user\b",
    r":\(\)\s*\{", r"\bcipher\s+/w",
]  # fmt: skip

_NEEDS_APPROVAL_TOKENS = {
    "curl", "wget", "ssh", "scp", "sftp", "ftp", "nc", "ncat", "telnet", "invoke-webrequest", "iwr",
    "docker", "kubectl", "helm", "terraform", "aws", "az", "gcloud", "env", "printenv", "set", "export",
}  # fmt: skip

_NEEDS_APPROVAL_PATTERNS = [
    r"\b(pip3?|python\d?(\.\d+)?\s+-m\s+pip|uv|poetry|pipx|conda)\s+(install|add|remove|uninstall)\b",
    r"\b(npm|yarn|pnpm)\s+(install|i|add|remove|uninstall|publish|ci)\b",
    r"\bgit\s+(push|pull|fetch|clone|remote|checkout|switch|merge|rebase|commit|add|rm|stash|tag|branch)\b",
    r"\b(apt|apt-get|yum|dnf|brew|choco|winget|scoop)\s+(install|remove|uninstall)\b",
    r"\b(mvn|mvnw|gradle|gradlew)\b.*\b(deploy|release)\b",
]  # fmt: skip

_SHELL_OPERATORS = re.compile(r"^(\|\||&&|;|\||&|>>?|<|\d?>&?\d?)$")


@dataclass
class CommandVerdict:
    level: str  # allow | approval | deny
    reason: str


def _base(tok: str) -> str:
    name = PurePath(tok).name.lower()
    for ext in (".exe", ".cmd", ".bat", ".ps1"):
        if name.endswith(ext):
            name = name[: -len(ext)]
    return name


def _matches_allowlist(argv: list[str], allowlist: list[str]) -> bool:
    norm = [_base(argv[0])] + [a.lower() for a in argv[1:]]
    for entry in allowlist:
        parts = entry.lower().split()
        if parts and norm[: len(parts)] == parts:
            return True
    return False


def classify(argv: list[str], settings: Settings) -> CommandVerdict:
    if not argv:
        return CommandVerdict("deny", "empty command")
    joined = " ".join(argv)
    low = joined.lower()
    for a in argv:
        if _SHELL_OPERATORS.match(a):
            return CommandVerdict("deny", f"shell operators are not supported (found {a!r}); run one program with plain arguments")
    for pat in _DENY_PATTERNS + list(settings.command_denylist):
        try:
            if re.search(pat, low, re.I):
                return CommandVerdict("deny", f"matches blocked pattern: {pat}")
        except re.error:
            if pat.lower() in low:
                return CommandVerdict("deny", f"matches blocked text: {pat}")
    base = _base(argv[0])
    if base in ("aws", "az", "gcloud"):
        return CommandVerdict("deny", f"use the cloud_cli tool for '{base}' (it applies cloud-aware policy and your cloud credentials)")
    if base in _NEEDS_APPROVAL_TOKENS:
        return CommandVerdict("approval", f"'{base}' may access the network, secrets, or external systems")
    for pat in _NEEDS_APPROVAL_PATTERNS:
        if re.search(pat, low):
            return CommandVerdict("approval", "installs packages, changes git state, or uses the network")
    if _matches_allowlist(argv, settings.command_allowlist):
        return CommandVerdict("allow", "matches configured allowlist")
    return CommandVerdict("approval", "command is not on the allowlist")
