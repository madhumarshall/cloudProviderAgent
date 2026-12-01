"""CloudForge command line interface."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated, Any

import typer
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Confirm
from rich.table import Table

from cloudforge import __version__, ollama_ctl
from cloudforge.agent import AgentRunner, RunResult, StopReason
from cloudforge.agent.usage import load_pricing
from cloudforge.cli_ui import RichPrompter, RichUI
from cloudforge.config import (
    ConfigError,
    Mode,
    Settings,
    config_path,
    credentials,
    home_dir,
    load_settings,
    save_settings,
)
from cloudforge.diagnostics import run_doctor
from cloudforge.logging import setup_logging
from cloudforge.providers import PROVIDERS, ProviderError, provider_needs_key
from cloudforge.runtime import Runtime, build_params, build_runtime
from cloudforge.sessions import SessionStore, compact_messages, history_chars, shrink_tool_outputs
from cloudforge.setup_wizard import run_setup

console = Console()
app = typer.Typer(name="cloudforge", help="CloudForge - an AI agent for AWS, Azure and Google Cloud in your terminal.", no_args_is_help=False, add_completion=False)
models_app = typer.Typer(help="Show and select models.", invoke_without_command=True)
sessions_app = typer.Typer(help="List, inspect and start sessions.")
skills_app = typer.Typer(help="Discover and manage skills (instruction bundles).")
tools_app = typer.Typer(help="List and inspect registered tools.")
hooks_app = typer.Typer(help="List and manage lifecycle hooks.")
ollama_app = typer.Typer(help="Start, stop and check a local Ollama server.")
config_app = typer.Typer(help="Inspect or change settings (credentials are never shown).", invoke_without_command=True)
mcp_app = typer.Typer(help="Manage MCP servers (databases, Excel, GitHub, ...). Credentials are kept in env vars.")
knowledge_app = typer.Typer(help="Teach CloudForge your docs (local RAG knowledge base): add, search, list, remove.")
cloud_app = typer.Typer(help="Cloud accounts: status, login (AWS / Azure / GCP), default cloud and scope.")
for name, sub in (("models", models_app), ("sessions", sessions_app), ("skills", skills_app), ("tools", tools_app), ("hooks", hooks_app), ("ollama", ollama_app), ("config", config_app), ("mcp", mcp_app), ("knowledge", knowledge_app), ("cloud", cloud_app)):
    app.add_typer(sub, name=name)


@cloud_app.callback(invoke_without_command=True)
def cloud_root(ctx: typer.Context) -> None:
    """Show cloud login status when no sub-command is given."""
    if ctx.invoked_subcommand is None:
        _cloud(["status"])


def _cloud(args: list[str]) -> None:
    from cloudforge.cloud.ops import cloud_command

    cloud_command(_load(), RichPrompter(console), args, lambda m: console.print(escape(m)))


@cloud_app.command("status")
def cloud_status_cmd(cloud: Annotated[str | None, typer.Argument(help="aws | azure | gcp")] = None) -> None:
    """Are you logged in to each cloud, and as whom? (read-only identity calls)"""
    _cloud(["status", *([cloud] if cloud else [])])


@cloud_app.command("login")
def cloud_login_cmd(cloud: Annotated[str, typer.Argument(help="aws | azure | gcp")], method: Annotated[str | None, typer.Argument(help="e.g. sso-login, device, browser, adc")] = None) -> None:
    """Log in to a cloud (SSO, device code, service principal, ADC, ...). Secrets are never typed into CloudForge."""
    _cloud(["login", cloud, *([method] if method else [])])


@cloud_app.command("use")
def cloud_use_cmd(cloud: str, profile: str | None = None, region: str | None = None, subscription: str | None = None, project: str | None = None) -> None:
    """Set the default cloud and scope (AWS profile/region, Azure subscription, GCP project)."""
    extra = [x for k, v in (("--profile", profile), ("--region", region), ("--subscription", subscription), ("--project", project)) if v for x in (k, v)]
    _cloud(["use", cloud, *extra])


@cloud_app.command("setup")
def cloud_setup_cmd() -> None:
    """Choose your clouds, default scope and (optionally) log in."""
    if not _interactive():
        console.print("[red]Needs an interactive terminal.[/red] Use 'cloudforge cloud use <cloud> --profile ...' instead.")
        raise typer.Exit(2)
    _cloud(["setup"])


def _ollama_url() -> str:
    s = load_settings()
    return s.base_url if s.provider == "ollama" and s.base_url else ollama_ctl.DEFAULT_URL


@ollama_app.command("status")
def ollama_status() -> None:
    """Show whether Ollama is installed/running and which models are installed."""
    url = _ollama_url()
    exe = ollama_ctl.find_ollama()
    console.print(f"Installed: {'yes - ' + exe if exe else 'no (https://ollama.com/download)'}")
    up = ollama_ctl.is_running(url)
    console.print(f"Running at {url}: {'yes' if up else 'no  (start with: cloudforge ollama start)'}")
    if up:
        console.print(ollama_ctl.list_models_cli() or "[dim]No models listed. Install one: ollama pull llama3.1[/dim]")


@ollama_app.command("start")
def ollama_start() -> None:
    """Start 'ollama serve' in the background."""
    ok, msg = ollama_ctl.start(_ollama_url())
    console.print(msg)
    raise typer.Exit(0 if ok else 1)


@ollama_app.command("stop")
def ollama_stop() -> None:
    """Stop an Ollama server that CloudForge started."""
    ok, msg = ollama_ctl.stop(_ollama_url())
    console.print(msg)
    raise typer.Exit(0 if ok else 1)

WorkspaceOpt = Annotated[Path | None, typer.Option("--workspace", "-w", help="Workspace root (default: configured or current dir).")]


def _version(value: bool) -> None:
    if value:
        console.print(f"cloudforge {__version__}")
        raise typer.Exit()


def _load() -> Settings:
    try:
        return load_settings()
    except ConfigError as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(2) from exc


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _runtime(settings: Settings, workspace: Path | None = None, mode: Mode | None = None, model: str | None = None, notify: Any = None) -> Runtime:
    try:
        return build_runtime(settings, workspace, mode, model, notify)
    except (NotADirectoryError, ProviderError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(2) from exc


@app.callback(invoke_without_command=True)
def main_callback(
    ctx: typer.Context,
    version: Annotated[bool, typer.Option("--version", "-V", callback=_version, is_eager=True, help="Show version and exit.")] = False,
) -> None:
    """CloudForge: run `cloudforge run "your goal"`. First time? Run `cloudforge setup`."""
    if ctx.invoked_subcommand is not None:
        return
    settings = _load()
    if not settings.setup_complete and _interactive():
        console.print("[yellow]First run detected - starting setup.[/yellow]")
        run_setup(RichPrompter(console), settings)
        _offer_start()
        return
    if _interactive():
        chat(None, None, None, False)
        return
    console.print(ctx.get_help())


@app.command()
def version() -> None:
    """Show the CloudForge version."""
    console.print(f"cloudforge {__version__}")


@app.command()
def doctor(workspace: WorkspaceOpt = None) -> None:
    """Diagnose Python, packages, config, provider and workspace (no secrets shown)."""
    checks = run_doctor(workspace)
    t = Table(title="CloudForge doctor", box=box.SIMPLE_HEAD)
    t.add_column("Check")
    t.add_column("Status")
    t.add_column("Detail", overflow="fold")
    style = {"ok": "green", "warn": "yellow", "fail": "red"}
    for c in checks:
        t.add_row(escape(c.name), f"[{style[c.status]}]{c.status}[/{style[c.status]}]", escape(c.detail))
    console.print(t)
    if any(c.status == "fail" for c in checks):
        raise typer.Exit(1)


@app.command()
def undo(workspace: WorkspaceOpt = None) -> None:
    """Undo the last file change CloudForge made in a workspace (file tools only, not shell commands)."""
    from cloudforge.config import resolve_workspace
    from cloudforge.tools.undo import UndoStore

    out = UndoStore(resolve_workspace(_load(), workspace)).undo_last()
    if out is None:
        console.print("Nothing to undo in this workspace.")
        return
    for label in ("restored", "removed", "skipped"):
        if out[label]:
            console.print(f"{label}: {escape(', '.join(out[label]))}")


@app.command()
def setup() -> None:
    """Run (or re-run) the interactive setup wizard."""
    if not _interactive():
        console.print("[red]Setup needs an interactive terminal.[/red] Set the API key env var and use 'cloudforge config set ...' instead.")
        raise typer.Exit(2)
    run_setup(RichPrompter(console), _load())
    if Confirm.ask("Set up your cloud accounts (AWS / Azure / GCP) now?", default=True, console=console):
        _cloud(["setup"])
    _offer_start()


def _offer_start() -> None:
    if _interactive() and Confirm.ask("Start CloudForge now?", default=True, console=console):
        chat(None, None, None, False)
# ---------------------------------------------------------------- config
@config_app.callback()
def config_show(ctx: typer.Context) -> None:
    """Show current settings (credentials redacted)."""
    if ctx.invoked_subcommand:
        return
    s = _load()
    key, src = credentials.resolve_api_key(s.provider)
    data = s.model_dump(mode="json")
    console.print_json(json.dumps(data))
    console.print(f"config file: {config_path()}")
    console.print(f"credentials: {'configured via ' + src if key else 'not configured'} (value never shown)")


@config_app.command("set")
def config_set(key: str, value: str) -> None:
    """Set a setting, e.g. `cloudforge config set max_iterations 30` (JSON values allowed for lists)."""
    s = _load()
    if key not in Settings.model_fields:
        console.print(f"[red]Unknown setting '{key}'.[/red] Known: {', '.join(Settings.model_fields)}")
        raise typer.Exit(2)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = value
    try:
        new = Settings.model_validate({**s.model_dump(), key: parsed})
    except Exception as exc:
        console.print(f"[red]Invalid value: {escape(str(exc))}[/red]")
        raise typer.Exit(2) from exc
    save_settings(new)
    console.print(f"[green]saved[/green] {key} = {getattr(new, key)!r}")


@config_app.command("path")
def config_path_cmd() -> None:
    """Print the config file and data directory locations."""
    console.print(f"config: {config_path()}\nhome:   {home_dir()}")


# ---------------------------------------------------------------- models
@models_app.callback()
def models_default(ctx: typer.Context) -> None:
    """Show models (default action: list)."""
    if ctx.invoked_subcommand is None:
        models_list(discover=False)


@models_app.command("list")
def models_list(discover: Annotated[bool, typer.Option("--discover", help="Query the provider API for models (makes a network request).")] = False) -> None:
    """List models: curated catalog by default, provider-discovered with --discover."""
    s = _load()
    rt = _runtime(s)
    if discover:
        if rt.provider is None:
            console.print("[red]No credentials configured; cannot discover models.[/red] Run 'cloudforge setup'.")
            raise typer.Exit(2)
        try:
            items, label = rt.provider.list_models(), "discovered from provider"
        except ProviderError as exc:
            console.print(f"[red]Discovery failed: {escape(str(exc))}[/red]")
            raise typer.Exit(1) from exc
    else:
        prov = rt.provider or PROVIDERS[s.provider](None, s)
        items, label = prov.curated_models(), "CURATED list - may be outdated; use --discover for the live list"
    console.print(f"Provider: [bold]{s.provider}[/bold]   Default model: [bold]{s.model or '(not set)'}[/bold]\nCatalog: {label}")
    for m in items:
        console.print(f"  {'*' if m.id == s.model else ' '} {m.id}")
    console.print(f"[dim]Available providers: {', '.join(PROVIDERS)}. Switch with 'cloudforge setup' or 'cloudforge models set <model> --provider <name>'.[/dim]")


@models_app.command("set")
def models_set(model: str, provider: Annotated[str | None, typer.Option(help="Provider (default: current).")] = None) -> None:
    """Set the default model."""
    s = _load()
    if provider:
        if provider not in PROVIDERS:
            console.print(f"[red]Provider '{provider}' is not implemented.[/red]")
            raise typer.Exit(2)
        s.provider = provider
    s.model = model
    save_settings(s)
    console.print(f"[green]Default model set to {model} ({s.provider}).[/green]")


@models_app.command("show")
def models_show(model: Annotated[str | None, typer.Argument()] = None) -> None:
    """Show which optional parameters/features the model supports."""
    s = _load()
    rt = _runtime(s)
    m = model or s.model
    if not m:
        console.print("[red]No model selected.[/red] Use 'cloudforge models set <id>'.")
        raise typer.Exit(2)
    prov = rt.provider or PROVIDERS[s.provider](None, s)
    caps = prov.capabilities(m)
    console.print(f"[bold]{s.provider}/{m}[/bold]")
    for k, v in caps.as_dict().items():
        console.print(f"  {k}: {v}")


# ---------------------------------------------------------------- tools
@tools_app.command("list")
def tools_list() -> None:
    """List registered tools."""
    from cloudforge.tools import default_registry

    t = Table(box=box.SIMPLE_HEAD)
    for c in ("Name", "Category", "Permission", "Description"):
        t.add_column(c, overflow="fold")
    for tool in default_registry().all():
        t.add_row(tool.name, tool.category, tool.permission.value, tool.description)
    console.print(t)


@tools_app.command("inspect")
def tools_inspect(name: str) -> None:
    """Show a tool's description, permission and JSON input schema."""
    from cloudforge.tools import default_registry

    tool = default_registry().get(name)
    if not tool:
        console.print(f"[red]No such tool '{escape(name)}'.[/red]")
        raise typer.Exit(1)
    console.print(f"[bold]{tool.name}[/bold] ({tool.category}, permission={tool.permission.value})\n{tool.description}")
    console.print_json(json.dumps(tool.spec().parameters))


# ---------------------------------------------------------------- skills
def _skill_mgr(workspace: Path | None) -> tuple[Any, Settings]:
    from cloudforge.config import resolve_workspace
    from cloudforge.skills import SkillManager

    s = _load()
    return SkillManager(resolve_workspace(s, workspace), s), s


@skills_app.command("list")
def skills_list(workspace: WorkspaceOpt = None) -> None:
    """List discovered skills (project > user > builtin)."""
    mgr, _ = _skill_mgr(workspace)
    t = Table(box=box.SIMPLE_HEAD)
    for c in ("Name", "Scope", "Enabled", "Valid", "Description"):
        t.add_column(c, overflow="fold")
    for s in mgr.discover():
        t.add_row(s.name, s.scope, "yes" if s.enabled else "no", "yes" if not s.problems else "NO", s.description)
    console.print(t)


@skills_app.command("inspect")
def skills_inspect(name: str, workspace: WorkspaceOpt = None) -> None:
    """Show a skill's metadata and instructions."""
    mgr, _ = _skill_mgr(workspace)
    s = mgr.get(name)
    if not s:
        console.print(f"[red]No such skill '{escape(name)}'.[/red]")
        raise typer.Exit(1)
    console.print(f"[bold]{s.name}[/bold] scope={s.scope} enabled={s.enabled}\npath: {s.path}\nkeywords: {', '.join(s.keywords)}\nproblems: {s.problems or 'none'}\n")
    console.print(Panel(escape(s.instructions), title="instructions"))


@skills_app.command("create")
def skills_create(name: str, scope: Annotated[str, typer.Option(help="user or project")] = "user", description: str = "TODO: describe when to use this skill", workspace: WorkspaceOpt = None) -> None:
    """Create a skill from the template (you edit the SKILL.md afterwards)."""
    mgr, _ = _skill_mgr(workspace)
    try:
        path = mgr.create(name, scope, description=description)
    except (ValueError, FileExistsError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc
    console.print(f"[green]Created[/green] {path}\nEdit it, then run 'cloudforge skills validate'. Skills grant no permissions.")


def _toggle_skill(name: str, enable: bool, workspace: Path | None) -> None:
    mgr, s = _skill_mgr(workspace)
    if not mgr.get(name):
        console.print(f"[red]No such skill '{escape(name)}'.[/red]")
        raise typer.Exit(1)
    disabled = set(s.disabled_skills)
    (disabled.discard if enable else disabled.add)(name)
    s.disabled_skills = sorted(disabled)
    save_settings(s)
    console.print(f"Skill '{name}' {'enabled' if enable else 'disabled'}.")


@skills_app.command("enable")
def skills_enable(name: str, workspace: WorkspaceOpt = None) -> None:
    """Enable a skill."""
    _toggle_skill(name, True, workspace)


@skills_app.command("disable")
def skills_disable(name: str, workspace: WorkspaceOpt = None) -> None:
    """Disable a skill."""
    _toggle_skill(name, False, workspace)


@skills_app.command("validate")
def skills_validate(workspace: WorkspaceOpt = None) -> None:
    """Validate all discovered skills."""
    mgr, _ = _skill_mgr(workspace)
    bad = 0
    for sk, problems in mgr.validate():
        if problems:
            bad += 1
            console.print(f"[red]x[/red] {escape(sk.name)} ({sk.scope}): {escape('; '.join(problems))}")
        else:
            console.print(f"[green]ok[/green] {escape(sk.name)} ({sk.scope})")
    if bad:
        raise typer.Exit(1)


# ---------------------------------------------------------------- hooks
def _hook_mgr(workspace: Path | None) -> tuple[Any, Settings]:
    from cloudforge.config import resolve_workspace
    from cloudforge.hooks import HookManager

    s = _load()
    return HookManager(resolve_workspace(s, workspace), s, lambda m: console.print(escape(m))), s


@hooks_app.command("list")
def hooks_list(workspace: WorkspaceOpt = None) -> None:
    """List hooks and their status."""
    mgr, _ = _hook_mgr(workspace)
    t = Table(box=box.SIMPLE_HEAD)
    for c in ("Name", "Event", "Scope", "Enabled", "Kind", "Valid"):
        t.add_column(c)
    for h in mgr.hooks:
        ev = h.event.value if hasattr(h.event, "value") else str(h.event)
        t.add_row(h.name, ev, h.scope, "yes" if h.enabled else "no", "command" if h.command else "builtin", "yes" if not h.problems else "NO")
    console.print(t)
    if mgr.project_file.exists():
        console.print(f"Project hooks file: {mgr.project_file} - trusted: {'yes' if mgr.is_project_trusted() else 'NO (run: cloudforge hooks trust)'}")


@hooks_app.command("inspect")
def hooks_inspect(name: str, workspace: WorkspaceOpt = None) -> None:
    """Show hook details."""
    mgr, _ = _hook_mgr(workspace)
    found = mgr.get(name)
    if not found:
        console.print(f"[red]No such hook '{escape(name)}'.[/red]")
        raise typer.Exit(1)
    for h in found:
        console.print(f"[bold]{h.name}[/bold] event={getattr(h.event, 'value', h.event)} scope={h.scope} enabled={h.enabled} timeout={h.timeout}s")
        console.print(f"  command: {h.command or '(builtin callback)'}\n  source: {h.source or 'builtin'}\n  problems: {h.problems or 'none'}\n  {h.description}")


def _toggle_hook(name: str, enable: bool, workspace: Path | None) -> None:
    mgr, s = _hook_mgr(workspace)
    if not mgr.get(name):
        console.print(f"[red]No such hook '{escape(name)}'.[/red]")
        raise typer.Exit(1)
    disabled = set(s.disabled_hooks)
    (disabled.discard if enable else disabled.add)(name)
    s.disabled_hooks = sorted(disabled)
    save_settings(s)
    console.print(f"Hook '{name}' {'enabled' if enable else 'disabled'}.")


@hooks_app.command("enable")
def hooks_enable(name: str, workspace: WorkspaceOpt = None) -> None:
    """Enable a hook."""
    _toggle_hook(name, True, workspace)


@hooks_app.command("disable")
def hooks_disable(name: str, workspace: WorkspaceOpt = None) -> None:
    """Disable a hook."""
    _toggle_hook(name, False, workspace)


@hooks_app.command("validate")
def hooks_validate(workspace: WorkspaceOpt = None) -> None:
    """Validate hook definitions."""
    mgr, _ = _hook_mgr(workspace)
    bad = 0
    for h in mgr.hooks:
        if h.problems:
            bad += 1
            console.print(f"[red]x[/red] {escape(h.name)}: {escape('; '.join(h.problems))}")
    console.print("All hooks valid." if not bad else f"{bad} invalid hook(s).")
    if bad:
        raise typer.Exit(1)


@hooks_app.command("trust")
def hooks_trust(workspace: WorkspaceOpt = None) -> None:
    """Trust the CURRENT contents of this project's hooks file (re-required after any change)."""
    mgr, _ = _hook_mgr(workspace)
    if not mgr.project_file.exists():
        console.print("No project hooks file.")
        raise typer.Exit(1)
    console.print(mgr.project_file.read_text(encoding="utf-8"))
    if typer.confirm("These hooks will execute commands on your machine. Trust them?", default=False):
        mgr.trust_project()
        console.print("[green]Trusted.[/green]")


# ---------------------------------------------------------------- sessions
@sessions_app.command("list")
def sessions_list() -> None:
    """List saved sessions."""
    t = Table(box=box.SIMPLE_HEAD)
    for c in ("ID", "Updated", "Runs", "Model", "Title"):
        t.add_column(c, overflow="fold")
    cur = SessionStore().current()
    for s in SessionStore().list():
        t.add_row(("* " if cur and cur.id == s.id else "") + s.id, s.updated_at, str(s.runs), s.model, s.title)
    console.print(t)


@sessions_app.command("show")
def sessions_show(session_id: str, messages: Annotated[bool, typer.Option("--messages", help="Also print messages.")] = False) -> None:
    """Show session metadata."""
    try:
        s = SessionStore().load(session_id)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(1) from exc
    meta = s.model_dump(exclude={"messages"})
    meta["message_count"] = len(s.messages)
    console.print_json(json.dumps(meta))
    if messages:
        for m in s.messages:
            console.print(f"[bold]{m['role']}[/bold]: {escape(str(m.get('content') or m.get('tool_calls') or '')[:300])}")


@sessions_app.command("new")
def sessions_new() -> None:
    """Start a new empty session and make it current."""
    s = SessionStore().create()
    console.print(f"[green]New session {s.id}[/green]")


# ---------------------------------------------------------------- run
def _report(res: RunResult, model: str, show_cost: bool = True) -> None:
    color = {"completed": "green", "cancelled": "yellow"}.get(res.stop_reason.value, "red")
    lines = [f"[bold]Status:[/bold] [{color}]{res.stop_reason.value}[/{color}]" + (f" - {escape(res.error)}" if res.error else ""),
             f"[bold]Iterations:[/bold] {res.iterations}   [bold]Tool calls:[/bold] {res.tool_calls}"]  # fmt: skip
    lines.append("[bold]Files changed:[/bold] " + (escape(", ".join(res.files_changed)) if res.files_changed else "none"))
    tests = res.tests_executed
    lines.append("[bold]Tests executed:[/bold] " + ("; ".join(f"{escape(t['command'])} (exit {t['exit_code']})" for t in tests) if tests else "none"))
    other = [c for c in res.commands if c not in tests]
    if other:
        lines.append("[bold]Other commands:[/bold] " + "; ".join(f"{escape(c['command'])} (exit {c['exit_code']})" for c in other))
    if res.failures:
        lines.append("[bold]Failures:[/bold] " + escape("; ".join(res.failures[-5:])))
    if res.denied:
        lines.append("[bold]Denied / blocked:[/bold] " + escape("; ".join(res.denied[-5:])))
    if res.capability_gaps:
        lines.append("[bold]Missing capabilities:[/bold] " + escape("; ".join(f"{g['capability']} -> {g['proposal']}" for g in res.capability_gaps)))
    if not res.ok:
        lines.append("[bold]Unresolved:[/bold] the goal may be incomplete; see status above. Re-run or continue with --continue.")
    lines.append(f"[bold]Usage:[/bold] {res.usage.summary()}")
    if show_cost:
        est = res.usage.estimate_cost(model, load_pricing())
        if est is not None:
            lines.append(f"[bold]Cost estimate:[/bold] ~${est:.4f} (ESTIMATE from your pricing.json)")
    console.print(Panel("\n".join(lines), title="Run summary"))
    if res.final_text:
        console.print(Panel(escape(res.final_text.strip()), title="Final answer", border_style="green"))


def _ensure_ready(settings: Settings) -> None:
    key, _ = credentials.resolve_api_key(settings.provider)
    if (not settings.setup_complete or (not key and provider_needs_key(settings.provider))) and _interactive():
        console.print("[yellow]Configuration incomplete - starting setup.[/yellow]")
        run_setup(RichPrompter(console), settings)


def _prepare_images(rt: Runtime, goal: str, images: list[str], ui: RichUI) -> tuple[str, list[str]] | None:
    """Validate images; fall back to local OCR text if the model has no vision. None means: do not run."""
    from cloudforge.providers.images import load_image, ocr_image

    ok: list[str] = []
    for p in images:
        try:
            load_image(p)
            ok.append(p)
        except ValueError as exc:
            ui.warn(str(exc))
    if not ok:
        return None
    assert rt.provider is not None and rt.model is not None
    if rt.provider.capabilities(rt.model).vision:
        return goal, ok
    texts = [t for t in (ocr_image(p) for p in ok) if t]
    if texts:
        ui.warn(f"{rt.model} does not look vision-capable; using local OCR text from the image instead.")
        return goal + "\n\nText extracted from the attached image(s) by OCR:\n" + "\n---\n".join(texts), []
    ui.warn(f"{rt.model} does not look vision-capable and Tesseract OCR is not installed. Switch to a vision model "
            "(e.g. /model gpt-4o, a Claude model, or an Ollama llava/qwen-vl model) or paste the error text.")
    return None


def _execute_goal(rt: Runtime, goal: str, store: SessionStore, session: Any, ui: RichUI, show_context: bool = True,
                  forced_skills: list[str] | None = None, images: list[str] | None = None) -> RunResult:  # fmt: skip
    s = rt.settings
    assert rt.provider is not None and rt.model is not None
    if images:
        prepared = _prepare_images(rt, goal, images, ui)
        if prepared is None:
            return RunResult(stop_reason=StopReason.PROVIDER_ERROR, error="image could not be used")
        goal, images = prepared
    params, notes = build_params(s, rt.provider, rt.model)
    if rt.mcp is not None:
        rt.mcp.prepare(goal)
    picked = rt.skills.select(goal)
    for name in forced_skills or []:
        sk = rt.skills.get(name)
        if sk and sk.name not in [k.name for k, _ in picked]:
            picked.insert(0, (sk, 99))
    if not show_context and picked:
        ui.notice("Skills: " + ", ".join(k.name for k, _ in picked))
    gaps_note = None
    if show_context:
        console.print(Panel(
            f"[bold]Goal:[/bold] {escape(goal)}\n[bold]Provider/model:[/bold] {s.provider}/{rt.model}\n"
            f"[bold]Mode:[/bold] {rt.policy.mode.value}   [bold]Workspace:[/bold] {escape(str(rt.workspace))}\n"
            f"[bold]Skills selected:[/bold] {', '.join(f'{k.name} ({sc})' for k, sc in picked) or 'none relevant'}\n"
            f"[bold]Tools:[/bold] {', '.join(rt.registry.names())}\n"
            f"[bold]Limits:[/bold] {s.max_iterations} iterations, {s.run_timeout_seconds}s" + (f", {s.max_total_tokens} tokens" if s.max_total_tokens else ""),
            title="CloudForge", border_style="cyan"))  # fmt: skip
        for n in notes:
            ui.warn(n)
        if rt.policy.mode == Mode.PLAN:
            ui.notice("PLAN mode: the agent will analyze and propose a plan; no changes will be made.")
        if gaps_note:
            ui.notice(gaps_note)
    runner = AgentRunner(rt.provider, rt.model, rt.registry, rt.policy, rt.hooks, s, rt.workspace, ui, [k for k, _ in picked], params,
                         extras={"mcp": rt.mcp, "prompter": RichPrompter(console), "registry": rt.registry, "kb": _kb(rt), "provider": rt.provider})  # fmt: skip
    if history_chars(session.messages) > s.context_char_limit // 2:
        # Free token saver: old tool outputs are the bulk of a long history; trim them before dropping whole turns.
        session.messages, _ = shrink_tool_outputs(session.messages)
    hist, dropped = compact_messages(session.messages, s.context_char_limit)
    if dropped:
        ui.notice(f"Context trimmed: dropped {dropped} oldest message(s) from session history.")
    res = runner.run(goal, hist, images)
    session.messages = hist
    session.runs += 1
    session.provider, session.model, session.workspace = s.provider, rt.model, str(rt.workspace)
    session.title = session.title or goal[:60]
    for k in ("input_tokens", "output_tokens", "total_tokens", "cached_tokens"):
        session.usage[k] = session.usage.get(k, 0) + getattr(res.usage.usage, k)
    store.save(session)
    return res


@app.command()
def run(
    goal: Annotated[str, typer.Argument(help="What you want done, in natural language.")],
    workspace: WorkspaceOpt = None,
    model: Annotated[str | None, typer.Option("--model", "-m", help="Override the default model for this run.")] = None,
    mode: Annotated[Mode | None, typer.Option("--mode", help="ask | plan | auto")] = None,
    session: Annotated[str | None, typer.Option("--session", "-s", help="Continue a specific session id.")] = None,
    continue_: Annotated[bool, typer.Option("--continue", "-c", help="Continue the current session.")] = False,
    max_iterations: Annotated[int | None, typer.Option(help="Override max iterations.")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Verbose logging to the log file.")] = False,
    image: Annotated[list[Path] | None, typer.Option("--image", "-i", help="Attach an image (e.g. an error screenshot). Repeatable.")] = None,
) -> None:
    """Run the agent on a goal."""
    settings = _load()
    _ensure_ready(settings)
    settings = _load()
    if max_iterations:
        settings.max_iterations = max_iterations
    setup_logging(home_dir() / "logs", verbose or settings.verbose)
    ui = RichUI(console, verbose)
    rt = _runtime(settings, workspace, mode, model, notify=lambda m: ui.notice(m))
    if rt.provider is None or not rt.model:
        why = "no API key configured" if rt.provider is None else "no model selected"
        console.print(f"[red]Cannot run: {why}.[/red] Run 'cloudforge setup' (or set {credentials.env_var_for(settings.provider)} / 'cloudforge models set <id>').")
        raise typer.Exit(2)
    store = SessionStore()
    try:
        sess = store.load(session) if session else (store.current() if continue_ else None) or store.create(str(rt.workspace), settings.provider, rt.model)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")
        raise typer.Exit(2) from exc
    store.set_current(sess.id)
    res = _execute_goal(rt, goal, store, sess, ui, images=[str(p.resolve()) for p in image or []])
    _report(res, rt.model)
    console.print(f"[dim]session {sess.id} total tokens: {sess.usage['total_tokens']}[/dim]")
    if res.stop_reason == StopReason.CANCELLED:
        raise typer.Exit(130)
    if not res.ok:
        raise typer.Exit(1)


@app.command()
def chat(
    workspace: WorkspaceOpt = None,
    model: Annotated[str | None, typer.Option("--model", "-m")] = None,
    mode: Annotated[Mode | None, typer.Option("--mode")] = None,
    continue_: Annotated[bool, typer.Option("--continue", "-c")] = False,
) -> None:
    """Interactive session (also what plain `cloudforge` starts). Type goals or /help. Ctrl+C stops a running task."""
    settings = _load()
    _ensure_ready(settings)
    settings = _load()
    setup_logging(home_dir() / "logs", settings.verbose)
    ui = RichUI(console)
    rt = _runtime(settings, workspace, mode, model, notify=lambda m: ui.notice(m))
    if rt.provider is None or not rt.model:
        console.print("[red]Cannot chat: configure a provider and model first ('cloudforge setup').[/red]")
        raise typer.Exit(2)
    from cloudforge.repl import Repl

    store = SessionStore()
    sess = (store.current() if continue_ else None) or store.create(str(rt.workspace), settings.provider, rt.model)
    store.set_current(sess.id)

    def new_session() -> Any:
        s = store.create(str(rt.workspace), settings.provider, rt.model)
        store.set_current(s.id)
        return s

    Repl(rt, store, sess, console, RichPrompter(console),
         execute=lambda goal, s, first, skills=None, images=None: _execute_goal(rt, goal, store, s, ui, show_context=first, forced_skills=skills, images=images),
         report=lambda res: _report(res, rt.model or ""), on_new=new_session).run()  # fmt: skip


def _kb(rt: Any = None) -> Any:
    from cloudforge.knowledge import default_kb

    rt = rt or build_runtime(_load())
    return default_kb(rt.settings, rt.provider)


@knowledge_app.command("add")
def knowledge_add_cmd(path: Annotated[Path, typer.Argument(help="File or folder to learn from")]) -> None:
    """Ingest a file (or every text/doc file in a folder) into the knowledge base."""
    from cloudforge.knowledge import ingest_path

    kb = _kb()
    if kb.embedder:
        console.print(f"[dim]Vector search on: embedding with '{kb.embed_model}' (may incur provider cost).[/dim]")
    total, n_files, skipped = ingest_path(kb, path)
    for msg in skipped:
        console.print(f"[yellow]skipped {escape(msg)}[/yellow]")
    console.print(f"Learned {total} chunk(s) from {n_files} file(s).")


@knowledge_app.command("search")
def knowledge_search_cmd(query: Annotated[str, typer.Argument()], k: int = 4) -> None:
    """Show the chunks retrieved for a query."""
    kb = _kb()
    for h in kb.search(query, k):
        console.print(f"[bold]{escape(h['title'])}[/bold] [dim]({h['score']})[/dim]\n{escape(h['text'][:400])}\n")
    if kb.warning:
        console.print(f"[yellow]{escape(kb.warning)}[/yellow]")


@knowledge_app.command("reindex")
def knowledge_reindex_cmd() -> None:
    """Create embeddings for chunks that lack them (after 'config set embedding_model <model>'). May incur provider cost."""
    kb = _kb()
    if not kb.embedder:
        console.print("[yellow]No embedding model configured.[/yellow] Run: cloudforge config set embedding_model <model> "
                      "(OpenAI: text-embedding-3-small; Ollama: nomic-embed-text after 'ollama pull nomic-embed-text').")
        raise typer.Exit(1)
    console.print(f"Embedded {kb.reindex()} chunk(s) with '{kb.embed_model}'.")


@knowledge_app.command("list")
def knowledge_list_cmd() -> None:
    """List learned documents."""
    from cloudforge.knowledge import default_kb

    for d in default_kb().list_docs():
        console.print(f"{d['id']:>4}  {escape(d['title'])}  [dim]{d['chunks']} chunks - {escape(d['source'])}[/dim]")


@knowledge_app.command("configure")
def knowledge_configure_cmd(
    model: Annotated[str | None, typer.Option(help="Embedding model id to enable vector search, e.g. text-embedding-3-small or nomic-embed-text.")] = None,
    off: Annotated[bool, typer.Option("--off", help="Disable vector search (keyword/BM25 search stays on).")] = False,
) -> None:
    """Show or change the RAG/vector configuration."""
    s = _load()
    if off:
        s.embedding_model = None
        save_settings(s)
    elif model:
        s.embedding_model = model
        save_settings(s)
    mode = f"hybrid: keyword (SQLite FTS5/BM25) + vectors via '{s.embedding_model}'" if s.embedding_model else "keyword only (SQLite FTS5/BM25) - free, fully local"
    console.print(Panel.fit(
        f"[bold]Knowledge base search:[/bold] {mode}\n"
        f"[bold]Provider used for embeddings:[/bold] {s.provider} (embedding calls may cost money; local Ollama is free)\n\n"
        "Options:\n"
        "  OpenAI    text-embedding-3-small / text-embedding-3-large\n"
        "  Ollama    nomic-embed-text, mxbai-embed-large (run 'ollama pull <model>' first; no cost)\n"
        "After enabling: cloudforge knowledge reindex\n"
        "Cloud runbooks / policies / architecture docs: cloudforge knowledge add <folder>\n"
        "Large-scale vector DBs: 'cloudforge mcp add qdrant' or 'chroma' (external servers, you operate them).",
        title="RAG configuration", box=box.ROUNDED))


@knowledge_app.command("remove")
def knowledge_remove_cmd(doc_id: int) -> None:
    """Forget a document by id (see 'knowledge list')."""
    from cloudforge.knowledge import default_kb

    console.print("Removed." if default_kb().remove(doc_id) else "No such id.")


@mcp_app.command("list")
def mcp_list() -> None:
    """List configured MCP servers."""
    _mcp(["list"])


@mcp_app.command("catalog")
def mcp_catalog() -> None:
    """Show the curated catalog of installable MCP servers."""
    _mcp(["catalog"])


@mcp_app.command("search")
def mcp_search(query: Annotated[str, typer.Argument(help="e.g. snowflake")]) -> None:
    """Search the official MCP registry."""
    _mcp(["search", query])


@mcp_app.command("add")
def mcp_add(server_id: Annotated[str, typer.Argument(help="Catalog id, e.g. mysql")]) -> None:
    """Add a catalog server, ask for its host/user/password (stored as env vars) and connect."""
    _mcp(["add", server_id])


@mcp_app.command("configure")
def mcp_configure(server_id: str) -> None:
    """Re-enter the connection details (env vars) for a server."""
    _mcp(["configure", server_id])


@mcp_app.command("connect")
def mcp_connect(server_id: str) -> None:
    """Start a server and list its tools (a connectivity test)."""
    _mcp(["connect", server_id])


@mcp_app.command("enable")
def mcp_enable(server_id: str) -> None:
    """Enable a server."""
    _mcp(["enable", server_id])


@mcp_app.command("disable")
def mcp_disable(server_id: str) -> None:
    """Disable a server."""
    _mcp(["disable", server_id])


@mcp_app.command("remove")
def mcp_remove(server_id: str) -> None:
    """Remove a server from the configuration (env vars are left untouched)."""
    _mcp(["remove", server_id])


def _mcp(args: list[str]) -> None:
    from cloudforge.mcp import McpManager
    from cloudforge.repl import mcp_command
    from cloudforge.tools import default_registry

    mgr = McpManager(default_registry(), lambda m: console.print(f"[cyan]{escape(m)}[/cyan]"))
    try:
        mcp_command(mgr, RichPrompter(console), console, args)
    finally:
        mgr.close_all()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
