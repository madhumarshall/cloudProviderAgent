"""Cloud provider definitions: which CLI belongs to which cloud, how to detect a cloud from a prompt, safe environments."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass

from cloudforge.config.settings import Settings


@dataclass(frozen=True)
class Cloud:
    id: str
    label: str
    cli: str
    install_hint: str
    pattern: re.Pattern[str]


CLOUDS: dict[str, Cloud] = {c.id: c for c in [
    Cloud("aws", "Amazon Web Services", "aws",
          "AWS CLI v2: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html",
          re.compile(r"\baws\b|amazon|\bs3\b|\bec2\b|\beks\b|\becs\b|fargate|lambda|cloudwatch|cloudformation|cloudtrail|dynamodb|\brds\b|"
                     r"\bsqs\b|\bsns\b|route ?53|\bsts\b|guardduty|\bkms\b|\bebs\b|security hub", re.I)),
    Cloud("azure", "Microsoft Azure", "az",
          "Azure CLI: https://learn.microsoft.com/cli/azure/install-azure-cli",
          re.compile(r"\bazure\b|\baz\b|\baks\b|entra|key ?vault|\bblob\b|app service|bicep|\barm template|\bnsg\b|defender for cloud|"
                     r"cosmos ?db|azure devops|managed identity|resource group", re.I)),
    Cloud("gcp", "Google Cloud Platform", "gcloud",
          "Google Cloud CLI: https://cloud.google.com/sdk/docs/install",
          re.compile(r"\bgcp\b|gcloud|google cloud|\bgke\b|bigquery|cloud run|\bgcs\b|compute engine|pub/?sub|cloud sql|spanner|"
                     r"vpc[- ]sc|\bgsutil\b|cloud functions|cloud storage|stackdriver", re.I)),
]}  # fmt: skip

# Environment passed to cloud CLIs. Secrets are NOT removed here (the CLIs need e.g. AWS_SECRET_ACCESS_KEY), but the model
# never sees the environment and every observation is redacted.
_BASE_ENV = ("PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
             "PROGRAMDATA", "LANG", "LC_ALL", "TZ", "USER", "USERNAME", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy",
             "https_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")  # fmt: skip
_CLOUD_PREFIXES = ("AWS_", "AZURE_", "ARM_", "GOOGLE_", "CLOUDSDK_", "GCLOUD_", "XDG_")


def detect_clouds(text: str) -> list[str]:
    """Clouds a prompt refers to, in a stable order (empty when it names none)."""
    return [c.id for c in CLOUDS.values() if c.pattern.search(text)]


def active_clouds(settings: Settings, goal: str) -> list[str]:
    """Clouds named in the goal; otherwise the configured default; otherwise none (no filtering)."""
    found = detect_clouds(goal)
    if found:
        return found
    return [settings.default_cloud] if settings.default_cloud in CLOUDS else []


def find_cli(cloud: str) -> str | None:
    return shutil.which(CLOUDS[cloud].cli)


def cloud_env(settings: Settings) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _BASE_ENV or k.startswith(_CLOUD_PREFIXES)}
    env["AWS_PAGER"] = ""
    env["CLOUDSDK_CORE_DISABLE_PROMPTS"] = "1"
    env["AZURE_CORE_NO_COLOR"] = "true"
    if settings.aws_profile:
        env["AWS_PROFILE"] = settings.aws_profile
    if settings.aws_region:
        env["AWS_REGION"] = env["AWS_DEFAULT_REGION"] = settings.aws_region
    if settings.gcp_project:
        env["CLOUDSDK_CORE_PROJECT"] = settings.gcp_project
    return env


def context_lines(settings: Settings) -> list[str]:
    """Non-secret cloud context for the system prompt."""
    lines: list[str] = []
    if settings.clouds:
        lines.append(f"Clouds the user works with: {', '.join(settings.clouds)}.")
    if settings.default_cloud:
        lines.append(f"Default cloud when the goal names none: {settings.default_cloud}.")
    if settings.aws_profile or settings.aws_region:
        lines.append(f"AWS profile={settings.aws_profile or '(default chain)'} region={settings.aws_region or '(profile default)'} (already applied to cloud_cli).")
    if settings.azure_subscription:
        lines.append(f"Azure subscription: {settings.azure_subscription} (pass --subscription explicitly in az commands).")
    if settings.gcp_project:
        lines.append(f"GCP project: {settings.gcp_project} (already applied to cloud_cli).")
    return lines
