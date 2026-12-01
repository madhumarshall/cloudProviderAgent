"""Interactive cloud helpers shared by the CLI (`cloudforge cloud ...`) and the REPL (`/cloud ...`)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable

from cloudforge.cloud import CLOUDS, cloud_env, find_cli
from cloudforge.cloud.login import METHODS, LoginError, method, run_login
from cloudforge.config.settings import Settings, save_settings
from cloudforge.logging.redaction import redact

WHOAMI = {
    "aws": ["sts", "get-caller-identity", "--output", "json"],
    "azure": ["account", "show", "--query", "{name:name,id:id,tenant:tenantId,user:user.name}", "--output", "json"],
    "gcp": ["auth", "list", "--format=json"],
}

Say = Callable[[str], None]
Ask = Callable[[str, str], str]  # (prompt, default) -> answer


def status_rows(settings: Settings, clouds: list[str] | None = None) -> list[tuple[str, str, str]]:
    """(cloud, state, detail) rows. Runs a read-only identity call per installed CLI."""
    rows = []
    for cid in clouds or list(CLOUDS):
        exe = find_cli(cid)
        if not exe:
            rows.append((cid, "cli missing", CLOUDS[cid].install_hint))
            continue
        try:
            p = subprocess.run([exe, *WHOAMI[cid]], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
                               env=cloud_env(settings), stdin=subprocess.DEVNULL)  # fmt: skip
        except subprocess.TimeoutExpired:
            rows.append((cid, "timeout", "identity call took over 25s (network/VPN?)"))
            continue
        if p.returncode == 0:
            rows.append((cid, "logged in", " ".join(redact(p.stdout).split())[:200]))
        else:
            rows.append((cid, "not logged in", f"run: cloudforge cloud login {cid}"))
    return rows


def login_methods_text(cloud: str) -> str:
    return "\n".join(f"  {m.id:<18} {m.label}" for m in METHODS[cloud])


def interactive_login(cloud: str, method_id: str, ask: Ask, say: Say) -> int:
    """Collect the (non-secret) answers a method needs and run it. Secrets are never requested here."""
    m = method(cloud, method_id)
    answers = {key: ask(prompt, default) for key, prompt, default in m.asks}
    return run_login(cloud, method_id, answers, say)


def cloud_setup(settings: Settings, ask: Ask, confirm: Callable[[str, bool], bool], say: Say) -> Settings:
    """Choose clouds, defaults and (optionally) log in. Returns updated settings (caller saves)."""
    say("Which clouds will you work with? (comma separated: aws, azure, gcp)")
    raw = ask("Clouds", ",".join(settings.clouds) or "aws")
    chosen = [c.strip().lower() for c in raw.split(",") if c.strip().lower() in CLOUDS]
    if not chosen:
        say("No valid cloud chosen; leaving cloud settings unchanged.")
        return settings
    data = settings.model_dump()
    data["clouds"] = chosen
    data["default_cloud"] = chosen[0] if len(chosen) == 1 else (ask("Default cloud when a prompt names none", settings.default_cloud or chosen[0]) or chosen[0])
    if data["default_cloud"] not in chosen:
        data["default_cloud"] = chosen[0]
    if "aws" in chosen:
        data["aws_profile"] = ask("AWS profile (blank = default chain)", settings.aws_profile or "") or None
        data["aws_region"] = ask("AWS region (blank = profile default)", settings.aws_region or "") or None
    if "azure" in chosen:
        data["azure_subscription"] = ask("Azure subscription id/name (blank = current)", settings.azure_subscription or "") or None
    if "gcp" in chosen:
        data["gcp_project"] = ask("GCP project id (blank = current)", settings.gcp_project or "") or None
    new = Settings.model_validate(data)
    for cid in chosen:
        if not find_cli(cid):
            say(f"{CLOUDS[cid].cli} is not installed. {CLOUDS[cid].install_hint}")
            continue
        if confirm(f"Log in to {CLOUDS[cid].label} now?", False):
            say(login_methods_text(cid))
            mid = ask("Login method", METHODS[cid][0].id)
            try:
                interactive_login(cid, mid, ask, say)
            except LoginError as exc:
                say(f"Login not run: {exc}")
    return new


def cloud_command(settings: Settings, prompter: object, args: list[str], say: Say) -> None:
    """Handle `status | login <cloud> [method] | use <cloud> [--profile|--region|--subscription|--project v] | setup | clear`.

    Mutates and saves `settings`. `prompter` needs text(prompt, default) and confirm(prompt, default).
    """
    sub = args[0].lower() if args else "status"
    rest = args[1:]
    ask: Ask = lambda p, d: prompter.text(p, d)  # type: ignore[attr-defined]  # noqa: E731
    confirm = lambda p, d: prompter.confirm(p, d)  # type: ignore[attr-defined]  # noqa: E731
    if sub in CLOUDS:  # "/cloud aws" == use aws
        sub, rest = "use", [sub, *rest]
    if sub == "status":
        for cid, state, detail in status_rows(settings, [rest[0]] if rest and rest[0] in CLOUDS else None):
            say(f"{cid:<6} {state:<14} {detail}")
        say(f"default cloud: {settings.default_cloud or '(none - detected from each goal)'}")
    elif sub == "login":
        if not rest or rest[0] not in CLOUDS:
            say("Usage: login <aws|azure|gcp> [method]")
            return
        cid = rest[0]
        if len(rest) < 2:
            say(f"Login methods for {CLOUDS[cid].label}:\n{login_methods_text(cid)}")
            mid = ask("Method", METHODS[cid][0].id)
        else:
            mid = rest[1]
        try:
            code = interactive_login(cid, mid, ask, say)
            say("login command finished." if code == 0 else f"login command exited with code {code}.")
        except LoginError as exc:
            say(str(exc))
    elif sub == "use":
        if not rest or rest[0] not in CLOUDS:
            say("Usage: use <aws|azure|gcp> [--profile P] [--region R] [--subscription S] [--project P]")
            return
        settings.default_cloud = rest[0]
        if rest[0] not in settings.clouds:
            settings.clouds = [*settings.clouds, rest[0]]
        opts = dict(zip(rest[1::2], rest[2::2], strict=False))
        for flag, attr in (("--profile", "aws_profile"), ("--region", "aws_region"), ("--subscription", "azure_subscription"), ("--project", "gcp_project")):
            if flag in opts:
                setattr(settings, attr, opts[flag])
        save_settings(settings)
        say(f"default cloud: {rest[0]} (saved). Applied: " + (", ".join(f"{k[2:]}={v}" for k, v in opts.items()) or "no scope options"))
    elif sub == "clear":
        settings.default_cloud = None
        save_settings(settings)
        say("default cloud cleared; the cloud is detected from each goal.")
    elif sub == "setup":
        new = cloud_setup(settings, ask, confirm, say)
        for k in Settings.model_fields:
            setattr(settings, k, getattr(new, k))
        save_settings(settings)
        say("cloud settings saved.")
    else:
        say("Cloud commands: status | login <cloud> [method] | use <cloud> [--profile --region --subscription --project] | setup | clear")
