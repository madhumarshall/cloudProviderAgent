"""Sign-in helpers for aws / az / gcloud.

CloudForge never handles your cloud secrets: login runs the cloud's own CLI in YOUR terminal (browser, device code, SSO prompt), and
the credentials stay in that CLI's store (``~/.aws``, ``~/.azure``, gcloud config). For secret-based methods the secret is read from
an environment variable you set yourself - it is never typed into chat or saved by CloudForge.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from cloudforge.cloud import CLOUDS, find_cli


class LoginError(Exception):
    pass


Ask = tuple[str, str, str]  # key, prompt, default


@dataclass(frozen=True)
class LoginMethod:
    id: str
    label: str
    asks: tuple[Ask, ...] = ()
    build: Callable[[dict[str, str]], list[str]] | None = None  # argv AFTER the CLI name; None = instructions only
    info: str = ""


def _profile(a: dict[str, str]) -> list[str]:
    return ["--profile", a["profile"]] if a.get("profile") else []


def _need_env(*names: str) -> dict[str, str]:
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise LoginError(f"Set {', '.join(missing)} in your shell first (e.g. export {missing[0]}='...'), then retry. They are not asked for here on purpose.")
    return {n: os.environ[n] for n in names}


def _azure_sp(_: dict[str, str]) -> list[str]:
    e = _need_env("AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_TENANT_ID")
    return ["login", "--service-principal", "-u", e["AZURE_CLIENT_ID"], "-p", e["AZURE_CLIENT_SECRET"], "--tenant", e["AZURE_TENANT_ID"]]


METHODS: dict[str, list[LoginMethod]] = {
    "aws": [
        LoginMethod("sso-configure", "IAM Identity Center (SSO): create/configure a profile, then sign in via browser", (("profile", "New profile name (blank = default)", ""),),
                    lambda a: ["configure", "sso", *_profile(a)]),
        LoginMethod("sso-login", "IAM Identity Center (SSO): sign in again with an existing profile (browser)", (("profile", "Profile name", ""),),
                    lambda a: ["sso", "login", *_profile(a)]),
        LoginMethod("sso-device", "IAM Identity Center (SSO): device code (for SSH/headless/remote machines)", (("profile", "Profile name", ""),),
                    lambda a: ["sso", "login", "--use-device-code", "--no-browser", *_profile(a)]),
        LoginMethod("console", "Console credentials ('aws login', AWS CLI >= 2.32)", (("profile", "Profile name (blank = default)", ""),),
                    lambda a: ["login", *_profile(a)]),
        LoginMethod("keys", "Access keys for a profile (aws configure; stored PLAINTEXT in ~/.aws/credentials - prefer SSO)", (("profile", "Profile name", "default"),),
                    lambda a: ["configure", *_profile(a)]),
        LoginMethod("env", "Environment variables (CI / temporary credentials)", info=(
            "Set in your shell BEFORE starting CloudForge:\n  export AWS_ACCESS_KEY_ID=...\n  export AWS_SECRET_ACCESS_KEY=...\n"
            "  export AWS_SESSION_TOKEN=...   # for temporary credentials\n  export AWS_REGION=us-east-1\nThen run: cloudforge cloud status")),
        LoginMethod("assume-role", "Assume a role (profile with role_arn + source_profile)", info=(
            "Add to ~/.aws/config:\n  [profile prod-readonly]\n  role_arn = arn:aws:iam::<ACCOUNT_ID>:role/<ROLE>\n  source_profile = default\n"
            "  mfa_serial = arn:aws:iam::<ACCOUNT_ID>:mfa/<USER>   # optional\nThen: cloudforge cloud use aws --profile prod-readonly")),
        LoginMethod("instance-role", "Running on AWS (EC2 / ECS / EKS IRSA / Lambda / CloudShell)", info=(
            "Nothing to do: the AWS CLI uses the instance/task/pod role automatically. Verify with: cloudforge cloud status")),
    ],
    "azure": [
        LoginMethod("browser", "Browser sign-in (az login)", (("tenant", "Tenant id or domain (blank = default)", ""),),
                    lambda a: ["login", *(["--tenant", a["tenant"]] if a.get("tenant") else [])]),
        LoginMethod("device", "Device code (headless / SSH / remote machines)", (("tenant", "Tenant id or domain (blank = default)", ""),),
                    lambda a: ["login", "--use-device-code", *(["--tenant", a["tenant"]] if a.get("tenant") else [])]),
        LoginMethod("service-principal", "Service principal (reads AZURE_CLIENT_ID / AZURE_CLIENT_SECRET / AZURE_TENANT_ID from your shell)",
                    build=_azure_sp, info="Note: the secret is passed to 'az' as an argument and may be visible in the local process list while it runs."),
        LoginMethod("managed-identity", "Managed identity (running on an Azure VM / App Service / AKS)", build=lambda a: ["login", "--identity"]),
        LoginMethod("subscription", "Select the active subscription", (("subscription", "Subscription id or name", ""),),
                    lambda a: ["account", "set", "--subscription", a["subscription"]]),
        LoginMethod("env", "Environment variables for SDKs/Terraform (ARM_*/AZURE_*)", info=(
            "Set in your shell: AZURE_CLIENT_ID, AZURE_CLIENT_SECRET, AZURE_TENANT_ID, AZURE_SUBSCRIPTION_ID (and ARM_* for Terraform).\n"
            "The 'az' CLI itself still needs 'az login' (use the service-principal method).")),
    ],
    "gcp": [
        LoginMethod("browser", "Browser sign-in (gcloud auth login)", build=lambda a: ["auth", "login"]),
        LoginMethod("headless", "No local browser (copy a URL, paste back a code)", build=lambda a: ["auth", "login", "--no-launch-browser"]),
        LoginMethod("adc", "Application Default Credentials (needed by SDKs, Terraform, MCP servers)", build=lambda a: ["auth", "application-default", "login"]),
        LoginMethod("service-account", "Service account key file (prefer impersonation or workload identity; keys are long-lived secrets)",
                    (("key_file", "Path to the service-account JSON key file", ""),), lambda a: ["auth", "activate-service-account", f"--key-file={a['key_file']}"]),
        LoginMethod("impersonate", "Impersonate a service account (no key file)", (("sa", "Service account email", ""),),
                    lambda a: ["config", "set", "auth/impersonate_service_account", a["sa"]]),
        LoginMethod("project", "Select the active project", (("project", "Project id", ""),), lambda a: ["config", "set", "project", a["project"]]),
        LoginMethod("workload", "Running on Google Cloud (GCE / GKE / Cloud Run / Cloud Shell)", info=(
            "Nothing to do: credentials come from the metadata server automatically. Verify with: cloudforge cloud status")),
    ],
}


def method(cloud: str, method_id: str) -> LoginMethod:
    for m in METHODS[cloud]:
        if m.id == method_id:
            return m
    raise LoginError(f"Unknown method '{method_id}' for {cloud}. Options: {', '.join(m.id for m in METHODS[cloud])}")


def run_login(cloud: str, method_id: str, answers: dict[str, str], say: Callable[[str], None] = print) -> int:
    """Run a login method with the user's terminal attached (so browser/device-code prompts are visible). Returns the exit code."""
    m = method(cloud, method_id)
    if m.build is None:
        say(m.info)
        return 0
    cli = find_cli(cloud)
    if not cli:
        raise LoginError(f"'{CLOUDS[cloud].cli}' is not installed. {CLOUDS[cloud].install_hint}")
    for key, _prompt, _default in m.asks:
        if not answers.get(key) and m.id not in ("sso-configure", "sso-login", "sso-device", "console", "keys", "browser", "device"):
            raise LoginError(f"'{key}' is required.")
    argv = m.build(answers)
    if m.info:
        say(m.info)
    return subprocess.run([cli, *argv], env=dict(os.environ), check=False).returncode  # inherits stdin/stdout on purpose
