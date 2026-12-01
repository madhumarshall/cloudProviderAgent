"""Credential lookup and storage.

Lookup order: process env var -> OS keyring (optional) -> user .env -> ./.env.
Keys are never written to settings, sessions, logs or reports.
"""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

from cloudforge.config.settings import home_dir
from cloudforge.logging.redaction import register_secret

ENV_VARS = {
    "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "kimi": "MOONSHOT_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY", "gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY",
    "groq": "GROQ_API_KEY", "sambanova": "SAMBANOVA_API_KEY", "nvidia": "NVIDIA_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "ollama": "OLLAMA_API_KEY", "openai-compatible": "OPENAI_COMPATIBLE_API_KEY",
}  # fmt: skip
KEYRING_SERVICE = "cloudforge"


def env_var_for(provider: str) -> str:
    return ENV_VARS.get(provider, f"{provider.upper()}_API_KEY")


def user_env_path() -> Path:
    return home_dir() / ".env"


def keyring_available() -> bool:
    try:
        import keyring  # noqa: F401
    except Exception:
        return False
    return True


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip().removeprefix("export ").strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def resolve_api_key(provider: str, cwd: Path | None = None) -> tuple[str | None, str]:
    """Return ``(key, source)``; source is one of env/keyring/user .env/cwd .env/none."""
    var = env_var_for(provider)
    key = os.environ.get(var)
    if key:
        register_secret(key)
        return key, f"environment variable {var}"
    if keyring_available():
        try:
            import keyring

            key = keyring.get_password(KEYRING_SERVICE, provider)
            if key:
                register_secret(key)
                return key, "OS keyring"
        except Exception:
            pass
    for label, p in (("user .env file", user_env_path()), ("project .env file", (cwd or Path.cwd()) / ".env")):
        key = parse_env_file(p).get(var)
        if key:
            register_secret(key)
            return key, label
    return None, "none"


def validate_key_format(provider: str, key: str) -> str | None:
    """Local, offline sanity check. Returns an error message or None if plausible."""
    if not key or key != key.strip():
        return "Key is empty or has leading/trailing whitespace."
    if re.search(r"\s", key):
        return "Key must not contain whitespace."
    if provider == "openai" and (not key.startswith("sk-") or len(key) < 20):
        return "OpenAI keys normally start with 'sk-' and are at least 20 characters."
    if provider == "anthropic" and not key.startswith("sk-ant-"):
        return "Anthropic keys normally start with 'sk-ant-'."
    if len(key) < 8:
        return "Key looks too short."
    return None


def store_key_env_file(provider: str, key: str) -> Path:
    """Write the key to the user-level .env (plaintext!). Best-effort restrictive permissions."""
    path = user_env_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    var = env_var_for(provider)
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [ln for ln in lines if not ln.strip().startswith(f"{var}=")]
    lines.append(f"{var}={key}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    register_secret(key)
    return path


def user_env_supported() -> bool:
    """Persisting a user-level environment variable is supported on Windows only."""
    return os.name == "nt"


def store_key_user_env(provider: str, key: str) -> None:
    """Persist the key as a Windows *user* environment variable (HKCU\\Environment)."""
    store_user_env_var(env_var_for(provider), key)


def store_user_env_var(var: str, value: str) -> None:
    """Persist ``var`` as a Windows *user* environment variable (HKCU\\Environment).

    Written through the registry so the value never appears on a command line.
    New terminals see it; the current process is updated too.
    """
    import winreg  # Windows only

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, var, 0, winreg.REG_SZ, value)
    os.environ[var] = value
    register_secret(value)


def read_env_var(var: str) -> str | None:
    """Value of ``var`` from the process env, else (Windows) the persisted user environment."""
    val = os.environ.get(var)
    if val:
        return val
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ) as k:
                stored, _ = winreg.QueryValueEx(k, var)
            if stored:
                return str(stored)
        except OSError:
            return None
    return None


def store_key_keyring(provider: str, key: str) -> None:
    import keyring

    keyring.set_password(KEYRING_SERVICE, provider, key)
    register_secret(key)
