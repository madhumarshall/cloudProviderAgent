"""First-run / re-runnable setup wizard. Logic is separated from I/O (``Prompter``) for testing."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from cloudforge.config import credentials
from cloudforge.config.settings import Mode, Settings, normalize_user_path, save_settings
from cloudforge.logging.redaction import register_secret
from cloudforge.providers import (
    PROVIDER_INFO,
    PROVIDERS,
    ModelProvider,
    ProviderError,
    build_provider,
    provider_needs_key,
)

ENV_FILE_WARNING = (
    "A .env file stores the key as PLAINTEXT on disk. Anyone (or any process/backup/sync tool) that can read "
    "your user profile can read it. Prefer an environment variable or OS keyring. The file is gitignored "
    "but gitignore does not protect against leaks outside git."
)
COST_WARNING = "The connection test makes a real request to the provider. It may count against your quota and could incur a small cost."


class Prompter(Protocol):
    def say(self, message: str) -> None: ...
    def choose(self, message: str, options: list[tuple[str, str]], default: str) -> str: ...
    def secret(self, message: str) -> str: ...
    def confirm(self, message: str, default: bool = False) -> bool: ...
    def text(self, message: str, default: str = "") -> str: ...


@dataclass
class SetupResult:
    settings: Settings
    credential_status: str = "not configured (offline/configuration mode)"
    connection_tested: bool = False
    notes: list[str] = field(default_factory=list)


def run_setup(
    io: Prompter,
    settings: Settings,
    provider_factory: Callable[[str, str | None, Settings], ModelProvider] = build_provider,
    config_file: Path | None = None,
    cwd: Path | None = None,
) -> SetupResult:
    out = SetupResult(settings=settings)
    io.say("CloudForge setup")

    # 1. provider
    opts = [(p, PROVIDER_INFO.get(p, {}).get("label", p)) for p in PROVIDER_INFO if p in PROVIDERS]
    opts += [(p, p) for p in sorted(PROVIDERS) if p not in PROVIDER_INFO]
    while True:
        prov = io.choose("Select a provider", opts, settings.provider if settings.provider in PROVIDERS else "openai")
        if prov in PROVIDERS:
            break
        io.say(f"'{prov}' is not available. Please choose a listed provider.")
    if prov != settings.provider:
        settings.model = None  # models are provider-specific
    settings.provider = prov
    if prov == "openai-compatible":
        url = io.text("Base URL of the OpenAI-compatible endpoint (e.g. https://host/v1)", settings.base_url or "").strip()
        settings.base_url = url or None
    elif prov == "cloudflare":
        from cloudforge.providers import cloudflare_url

        io.say("Cloudflare: dash.cloudflare.com -> Workers AI -> use the REST API. You need the Account ID and an API token (Workers AI permission).")
        acct = io.text("Cloudflare Account ID (not a secret)", "").strip()
        settings.base_url = cloudflare_url(acct) if acct else None
    elif prov == "ollama":
        default = settings.base_url if settings.provider == "ollama" and settings.base_url else "http://localhost:11434/v1"
        io.say("")
        io.say("Ollama cheat sheet - copy/paste these in ANOTHER terminal (Git Bash or PowerShell):")
        io.say("  Start server (leave window open): ollama serve")
        io.say("  Is it running?                    curl http://localhost:11434      (prints 'Ollama is running')")
        io.say("  Installed models:                 ollama list")
        io.say("  Models loaded in memory:          ollama ps")
        io.say("  Download a model:                 ollama pull llama3.1")
        io.say("  Unload a model from memory:       ollama stop qwen3:8b")
        io.say("  Stop the whole server (Git Bash): taskkill //F //IM ollama.exe //IM \"ollama app.exe\"")
        io.say("  Stop the whole server (PowerShell): taskkill /F /IM ollama.exe /IM \"ollama app.exe\"")
        io.say("  If 'ollama serve' says 'address already in use', it is ALREADY running - no need to start it.")
        io.text("Press Enter when Ollama is running", "")
        url = io.text("Ollama server URL (press Enter for the local default)", default).strip()
        settings.base_url = url or None
    else:
        settings.base_url = None

    # 2. credentials
    var = credentials.env_var_for(prov)
    existing, source = credentials.resolve_api_key(prov, cwd)
    key: str | None = existing
    if not provider_needs_key(prov):
        io.say(f"{prov} runs locally and needs no API key.")
        out.credential_status = "not required"
    elif existing:
        io.say(f"An API key is already available from: {source}. It will not be displayed.")
        out.credential_status = f"configured via {source}"
        if io.confirm("Enter a different key and store it?", False):
            key = None
            existing = None
    if provider_needs_key(prov) and not existing:
        methods = [("env", f"Use {var} from my shell (paste now for this setup only; not saved)"),
                   ("skip", "Skip - continue in offline/configuration mode (model runs will not work)")]  # fmt: skip
        if credentials.user_env_supported():
            methods.insert(0, ("userenv", f"Save as Windows user environment variable {var} (recommended; works in any shell)"))
        if credentials.keyring_available():
            methods.insert(-1, ("keyring", "Store in OS keyring (encrypted by the OS)"))
        methods.insert(-1, ("envfile", "Store in a local .env file (PLAINTEXT - read the warning)"))
        method = io.choose("How do you want to provide the API key?", methods, methods[0][0])
        if method == "env":
            entered = io.secret(f"Paste your {prov} API key for THIS setup only (hidden, not saved)").strip()
            problem = credentials.validate_key_format(prov, entered) if entered else "Nothing was entered."
            if problem:
                io.say(f"{problem} Set {var} yourself (Git Bash: export {var}='<your key>'; PowerShell: $env:{var}='<your key>') and run setup again.")
                out.credential_status = f"waiting for environment variable {var}"
            else:
                os.environ[var] = entered
                register_secret(entered)
                key = entered
                io.say(f"Key used for this setup only (not saved). To use it later, set {var} in your shell: export {var}='<your key>'")
                out.credential_status = f"session only - set {var} yourself for future runs"
        elif method in ("userenv", "keyring", "envfile"):
            if method == "envfile":
                io.say(ENV_FILE_WARNING)
                if not io.confirm("Store the key in a plaintext .env file anyway?", False):
                    method = "env"
            if method != "env":
                entered = io.secret(f"Paste your {prov} API key (input is hidden)").strip()
                problem = credentials.validate_key_format(prov, entered)
                if problem:
                    io.say(f"Key format check failed: {problem} Nothing was saved.")
                    out.notes.append("API key not saved (format check failed).")
                else:
                    try:
                        if method == "userenv":
                            credentials.store_key_user_env(prov, entered)
                            out.credential_status = f"saved as user environment variable {var} (open a new terminal for other shells)"
                        elif method == "keyring":
                            credentials.store_key_keyring(prov, entered)
                            out.credential_status = "stored in OS keyring"
                        else:
                            path = credentials.store_key_env_file(prov, entered)
                            out.credential_status = f"stored in plaintext file {path}"
                        key = entered
                    except Exception as exc:  # keyring backends can fail in many ways
                        io.say(f"Could not store the key: {type(exc).__name__}. Nothing was saved.")
        else:
            io.say("Continuing without credentials. You can configure models and safety now; run 'cloudforge setup' again later.")

    # 3. live model discovery (read-only metadata request; generates no tokens)
    provider: ModelProvider | None = None
    if key or not provider_needs_key(prov):
        provider = provider_factory(prov, key, settings)
        io.say("Fetching the list of available models from the provider (a free metadata request; no tokens used)...")
        while True:
            try:
                discovered = provider.list_models()
                out.connection_tested = True
                out.notes.append("Model list fetched from provider: connection OK.")
                break
            except ProviderError as exc:
                discovered = []
                out.notes.append(f"Model discovery failed: {exc}")
                io.say(f"Could not fetch models: {exc}")
                if exc.kind == "auth":
                    io.say("The key was rejected. Re-run 'cloudforge setup' with a valid key.")
                if prov == "ollama":
                    io.say("Ollama is not reachable. Open a SEPARATE terminal and run:  ollama serve   "
                           "(leave it open; Ctrl+C there stops it). To see installed models: ollama list; "
                           "to install one: ollama pull llama3.1")
                    if io.confirm("Is Ollama running now? Retry fetching the model list?", True):
                        continue
                break

    # 4. model selection
    catalog = provider_factory(prov, None, settings).curated_models() if provider is None else provider.curated_models()
    label = "curated list (may be outdated; not live)"
    if provider is not None and discovered:
        catalog, label = discovered, "discovered live from the provider"
    io.say(f"Model catalog source: {label}")
    mopts = [(m.id, m.id) for m in catalog]
    default_model = settings.model if settings.model in dict(mopts) else (mopts[0][0] if mopts else "")
    if mopts:
        choice = io.choose("Select default model (or choose 'other' to type one)", [*mopts, ("__other__", "other (type a model id)")],
                           default_model)  # fmt: skip
        settings.model = io.text("Model id", default_model).strip() if choice == "__other__" else choice
    else:
        settings.model = io.text("Model id", default_model).strip() or None

    # 5. workspace + mode
    while True:
        ws = io.text("Workspace folder CloudForge may read/edit (Enter = whichever folder you run it from; or type a full path)", settings.workspace or "").strip()
        if not ws:
            settings.workspace = None
            break
        path = Path(normalize_user_path(ws)).expanduser().resolve()
        if path.is_dir():
            settings.workspace = str(path)
            break
        io.say(f"'{path}' is not an existing folder. Type an existing path (Git Bash style /c/Projects/app is fine) or press Enter for the current directory.")
    settings.mode = Mode(io.choose("Default autonomy mode", [
        ("ask", "ASK - approve file changes/commands (safe default)"),
        ("plan", "PLAN - analyze and propose only, no changes"),
        ("auto", "AUTO - act inside configured boundaries; dangerous actions still blocked"),
    ], settings.mode.value))  # fmt: skip

    settings.setup_complete = True
    save_settings(settings, config_file)
    io.say("")
    io.say("Setup summary")
    io.say(f"  provider:    {settings.provider}")
    io.say(f"  model:       {settings.model or '(not set)'}")
    io.say(f"  credentials: {out.credential_status}")
    io.say(f"  workspace:   {settings.workspace or '(current directory)'}")
    io.say(f"  mode:        {settings.mode.value}")
    if not key and provider_needs_key(prov):
        io.say("  NOTE: no credentials - model-powered runs need a configured provider.")
    else:
        io.say("")
        io.say("Next: run a task with   cloudforge run \"your goal\"   (e.g. bash scripts/cloudforge.sh run \"list the files here\")")
        io.say("The workspace is the folder CloudForge may read/change: the directory you run it from, unless set above.")
    return out
