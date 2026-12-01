"""Classify cloud CLI calls (aws / az / gcloud) into read, change, secret or deny.

Heuristic, deliberately conservative: anything not recognised as a read is treated as a change and needs approval.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CloudVerdict:
    kind: str  # read | change | secret | deny
    reason: str


READ_PREFIXES = ("describe", "list", "get", "lookup", "search", "batch-get", "head", "show", "read", "analyze", "check", "validate", "query", "scan", "tail", "filter", "simulate")
CHANGE_WORDS = ("create", "delete", "remove", "terminate", "destroy", "deregister", "purge", "revoke", "detach", "disable", "stop", "reboot",
                "put", "update", "modify", "set", "add", "attach", "enable", "start", "reset", "resize", "deploy", "run", "invoke", "import",
                "export", "copy", "cp", "mv", "rm", "sync", "restore", "rollback", "cancel", "patch", "replace", "apply", "assume", "grant",
                "register", "tag", "untag", "release", "associate", "disassociate", "authorize", "reject", "approve", "send", "publish", "write")  # fmt: skip
DESTRUCTIVE_WORDS = ("delete", "remove", "terminate", "destroy", "deregister", "purge", "revoke", "detach", "disable", "rm", "rb", "reset", "release")

_AWS_VALUE_FLAGS = {"--profile", "--region", "--output", "--query", "--endpoint-url", "--ca-bundle", "--color", "--cli-read-timeout",
                    "--cli-connect-timeout", "--cli-binary-format", "--cli-auto-prompt"}  # fmt: skip
_GCLOUD_VALUE_FLAGS = {"--project", "--format", "--filter", "--zone", "--region", "--limit", "--sort-by", "--account", "--billing-project",
                       "--impersonate-service-account", "--configuration", "--verbosity", "--page-size", "--location", "--folder",
                       "--organization", "--scope", "--flatten", "--uri"}  # fmt: skip

_AWS_DENY = {("organizations", "close-account"), ("organizations", "delete-organization"), ("organizations", "leave-organization"),
             ("organizations", "remove-account-from-organization"), ("iam", "delete-account-password-policy"),
             ("kms", "schedule-key-deletion"), ("account", "close-account")}  # fmt: skip
_AWS_SECRET = {("secretsmanager", "get-secret-value"), ("kms", "decrypt"), ("sts", "assume-role"), ("sts", "get-session-token"),
               ("sts", "get-federation-token"), ("iam", "create-access-key"), ("iam", "create-login-profile"), ("ecr", "get-login-password"),
               ("ecr", "get-authorization-token"), ("rds", "generate-db-auth-token"), ("eks", "get-token"), ("codeartifact", "get-authorization-token"),
               ("secretsmanager", "batch-get-secret-value"), ("lambda", "get-function")}  # fmt: skip
_AWS_INTERACTIVE = {("sso", "login"), ("configure", "sso"), ("login", "")}


def _split_positionals(args: list[str], value_flags: set[str]) -> tuple[list[str], set[str]]:
    pos: list[str] = []
    flags: set[str] = set()
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a.startswith("-"):
            name = a.split("=", 1)[0]
            flags.add(name)
            if "=" not in a and name in value_flags:
                skip = True
            continue
        pos.append(a)
    return pos, flags


def _is_read_word(w: str) -> bool:
    return any(w == p or w.startswith(p + "-") for p in READ_PREFIXES)


def _change_reason(words: list[str]) -> str:
    destructive = any(w in DESTRUCTIVE_WORDS or any(w.startswith(d + "-") for d in DESTRUCTIVE_WORDS) for w in words)
    return "destructive cloud operation (can delete or disable resources)" if destructive else "changes cloud resources or configuration"


def classify_aws(args: list[str]) -> CloudVerdict:
    pos, flags = _split_positionals(args, _AWS_VALUE_FLAGS)
    if not pos or "help" in pos or flags & {"--version", "--help"}:
        return CloudVerdict("read", "help/version")
    svc, op = pos[0], (pos[1] if len(pos) > 1 else "")
    if (svc, op) in _AWS_INTERACTIVE or svc == "login":
        return CloudVerdict("deny", "interactive login: use 'cloudforge cloud login aws' or /cloud login aws")
    if (svc, op) in _AWS_DENY:
        return CloudVerdict("deny", f"blocked: 'aws {svc} {op}' can irreversibly damage an account/organization")
    if svc == "configure":
        return CloudVerdict("read" if op in ("list", "get", "list-profiles") else "change", "aws configure")
    if (svc, op) in _AWS_SECRET:
        return CloudVerdict("secret", f"'{svc} {op}' returns secrets or credentials")
    if svc == "ssm" and op in ("get-parameter", "get-parameters", "get-parameters-by-path") and "--with-decryption" in flags:
        return CloudVerdict("secret", "decrypts SSM SecureString parameters")
    if svc == "s3":
        return CloudVerdict("read" if op in ("ls", "help") else "change", f"s3 {op}")
    if svc in ("dynamodb",) and op in ("scan", "query"):
        return CloudVerdict("read", "read-only query")
    if svc == "logs" and op in ("filter-log-events", "tail", "get-log-events", "get-query-results"):
        return CloudVerdict("read", "read-only logs")
    if _is_read_word(op):
        return CloudVerdict("read", f"{svc} {op} (read-only verb)")
    return CloudVerdict("change", _change_reason([op, *pos[2:3]]))


def classify_azure(args: list[str]) -> CloudVerdict:
    path: list[str] = []
    for a in args:
        if a.startswith("-"):
            break
        path.append(a)
    flags = {a.split("=", 1)[0] for a in args if a.startswith("-")}
    if not path or flags & {"--help", "-h", "--version"} or path[0] in ("version", "help", "find", "feedback"):
        return CloudVerdict("read", "help/version")
    verb = path[-1]
    if path[0] in ("login", "logout"):
        return CloudVerdict("deny", "interactive login: use 'cloudforge cloud login azure' or /cloud login azure")
    if path[:2] == ["account", "get-access-token"] or verb == "get-access-token":
        return CloudVerdict("deny", "prints an access token; tokens are never exposed to the model")
    if path[0] == "rest":
        method = "get"
        for i, a in enumerate(args):
            if a in ("--method", "-m") and i + 1 < len(args):
                method = args[i + 1].lower()
        return CloudVerdict("read" if method == "get" else "change", f"az rest --method {method}")
    if path[0] == "account" and verb in ("set", "clear"):
        return CloudVerdict("change", "changes the active subscription")
    secret_path = ("keyvault", "secret") == tuple(path[:2]) and verb in ("show", "download", "backup")
    if secret_path or verb in ("list-keys", "list-credentials", "list-connection-strings", "regenerate-key", "list-sas") or path[-2:] == ["keys", "list"]:
        return CloudVerdict("secret", "returns keys, secrets or connection strings")
    if (len(path) >= 2 and path[-2:] == ["aks", "get-credentials"]) or verb == "get-credentials":
        return CloudVerdict("change", "writes cluster credentials into your kubeconfig")
    if verb in ("show", "list", "exists", "download", "query", "tail", "list-locations", "list-skus", "list-usage") or _is_read_word(verb):
        return CloudVerdict("read", f"az {' '.join(path[:3])} (read-only verb)")
    return CloudVerdict("change", _change_reason(path))


def classify_gcloud(args: list[str]) -> CloudVerdict:
    pos, flags = _split_positionals(args, _GCLOUD_VALUE_FLAGS)
    if not pos or flags & {"--help", "-h", "--version"} or pos[0] in ("help", "version", "info"):
        return CloudVerdict("read", "help/version")
    if "print-access-token" in pos or "print-identity-token" in pos:
        return CloudVerdict("deny", "prints a token; tokens are never exposed to the model")
    if pos[0] == "auth" and len(pos) > 1 and pos[1] in ("login", "activate-service-account", "revoke", "configure-docker"):
        return CloudVerdict("deny" if pos[1] == "login" else "change",
                            "interactive login: use 'cloudforge cloud login gcp' or /cloud login gcp" if pos[1] == "login" else f"auth {pos[1]}")
    if pos[:3] == ["secrets", "versions", "access"]:
        return CloudVerdict("secret", "reads a Secret Manager secret value")
    if "get-credentials" in pos:
        return CloudVerdict("change", "writes cluster credentials into your kubeconfig")
    if "keys" in pos and "list" in pos and "service-accounts" in pos:
        return CloudVerdict("read", "lists key metadata (not key material)")
    for i, w in enumerate(pos):
        if w in ("ls", "cat", "du", "hash", "get-value", "get-iam-policy", "search-all-resources", "search-all-iam-policies",
                 "analyze-iam-policy", "list-grantable-roles", "read", "tail") or w.startswith(("list", "describe", "get-")) or w == "get":
            before = pos[:i]
            if any(b in CHANGE_WORDS or b.startswith(("create", "delete", "update", "add-", "remove-", "set-")) for b in before):
                break
            return CloudVerdict("read", f"gcloud {' '.join(pos[:3])} (read-only verb)")
    return CloudVerdict("change", _change_reason(pos))


def classify_cloud(cloud: str, args: list[str]) -> CloudVerdict:
    if cloud == "aws":
        return classify_aws(args)
    if cloud == "azure":
        return classify_azure(args)
    if cloud == "gcp":
        return classify_gcloud(args)
    return CloudVerdict("deny", f"unknown cloud '{cloud}'")
