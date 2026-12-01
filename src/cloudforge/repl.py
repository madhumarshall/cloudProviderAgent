"""Interactive REPL (``cloudforge`` / ``cloudforge chat``): start once, then type goals and /commands.

Slash commands are handled locally and cost no model tokens. Before a goal is sent, a free local keyword check
offers to set up an MCP server the goal obviously needs (database, Excel, ...); credentials are collected from the
user, never the model.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from cloudforge.config.settings import Mode, normalize_user_path
from cloudforge.mcp import McpError, McpManager
from cloudforge.mcp.catalog import CATALOG
from cloudforge.mcp.registry import search_registry

HELP = """[bold]Type a goal in plain language, or a /command (commands cost no tokens):[/bold]
  /help                 this help            /exit             quit
  /new                  fresh session        /clear            clear the screen
  /tools                list tools           /cd <folder>      work in another folder (or just put the path in your goal)
                        /tools disable|enable <name>   /skills disable|enable <name>   /plugins [list|disable|enable|remove <name>]
  /image <path> [goal]  attach an error screenshot       /paste [goal]   attach the screenshot on your clipboard
                        (you can also paste/drag an image file path into a goal)
  /skills               list skills          /<skill-name>     activate a skill for your next goal, e.g. /spring-boot  (or /spring-boot <goal>)
  /status               provider, API-key source, mode, workspace
  /cloud [status|login <aws|azure|gcp> [method]|use <cloud> [--profile --region --subscription --project]|setup|clear]
                        cloud accounts; skills /aws /azure /gcp load that cloud's guidance (also auto-picked from your goal)
  /mcp                  MCP servers: list | catalog | search <text> | add <id> | configure <id> | connect <id>
                                    | enable <id> | disable <id> | remove <id>
  /model [id]           show / pick / set model   (one goal only: @<model> or $<model> your goal)   /models   list from the provider
  /context              history size           /compact          shrink old tool outputs now (free)   /compact ai   AI summary (costs tokens)
  /undo [list]          undo the last file change CloudForge made here
  /memory [add|forget]  long-term notes        /knowledge [add <file|folder>|search|remove]   your private docs (local RAG)
  /mode [ask|plan|auto] show / set autonomy  /usage            tokens, cost estimate, credits info
  /sessions             list sessions        /config           show settings (no secrets)
Ctrl+C stops a running task."""


def mcp_command(mgr: McpManager, prompter: Any, console: Console, args: list[str]) -> None:
    """Shared by ``/mcp ...`` and ``cloudforge mcp ...``."""
    sub, rest = (args[0] if args else "list"), args[1:]
    arg = rest[0] if rest else ""
    try:
        if sub == "list":
            t = Table("id", "status", "source", "needs (env vars)", "description")
            for s in mgr.servers().values():
                t.add_row(s.id, mgr.status(s), s.source, ", ".join(f.name for f in s.fields) or "-", s.description[:50])
            console.print(t if t.row_count else "[dim]No MCP servers yet. See '/mcp catalog' or just ask for what you need.[/dim]")
        elif sub == "catalog":
            t = Table("id", "group", "needs (env vars)", "description")
            for e in CATALOG.values():
                t.add_row(e.id, e.group, ", ".join(f.name for f in e.fields) or "-", e.description)
            console.print(t)
            console.print("[dim]Curated, unverified-by-CloudForge list. Anything else: '/mcp search <text>' (official registry).[/dim]")
        elif sub == "search":
            for s in search_registry(" ".join(rest))[:10]:
                runs = f"{s.command} {' '.join(s.args)}" if s.transport == "stdio" else s.url
                console.print(f"[bold]{escape(s.id)}[/bold] - {escape(s.description[:90])}\n    runs: {escape(runs)}  needs: {', '.join(f.name for f in s.fields) or '-'}")
            console.print("[dim]Registry entries are unverified third-party listings. Add one by asking the agent, or "
                          "'cloudforge mcp add-registry <text>'.[/dim]")
        elif sub in ("add", "configure", "connect"):
            server = mgr.add_catalog(arg) if sub == "add" else mgr.get(arg)
            if server is None:
                console.print(f"[red]Unknown server '{escape(arg)}'. Use '/mcp catalog' or '/mcp list'.[/red]")
                return
            if sub in ("add", "configure"):
                ok, msg = mgr.configure(server, prompter, reconfigure=sub == "configure")
                console.print(f"[{'green' if ok else 'red'}]{escape(msg)}[/]")
                if not ok:
                    return
            console.print(f"Connected. Tools: {', '.join(mgr.connect(server.id)) or 'none'}")
        elif sub in ("enable", "disable"):
            mgr.set_enabled(arg, sub == "enable")
            console.print(f"{arg}: {sub}d")
        elif sub == "remove":
            console.print("removed" if mgr.remove(arg) else f"[red]No such server '{escape(arg)}'.[/red]")
        elif sub == "add-registry":
            found = search_registry(" ".join(rest), 1)
            if not found:
                console.print("[red]No installable registry match.[/red]")
                return
            server = mgr.add(found[0], replace=True)
            console.print(f"Added '{server.id}' (runs: {server.command} {' '.join(server.args)}). Review, then: /mcp configure {server.id}")
        else:
            console.print("[red]Unknown /mcp command.[/red] Try: list, catalog, search, add, configure, connect, enable, disable, remove")
    except (McpError, KeyError, ValueError, ConnectionError) as exc:
        console.print(f"[red]{escape(str(exc))}[/red]")


class Repl:
    def __init__(self, rt: Any, store: Any, session: Any, console: Console, prompter: Any,
                 execute: Callable[[str, Any, bool], Any], report: Callable[[Any], None], on_new: Callable[[], Any]):  # fmt: skip
        self.rt, self.store, self.session, self.console, self.prompter = rt, store, session, console, prompter
        self.execute, self.report, self.on_new = execute, report, on_new
        self.first = True
        self.active_skills: set[str] = set()
        self.pending_goal: tuple[str, list[str]] | None = None
        self.pending_images: list[str] = []

    def add_image(self, arg: str) -> str | None:
        """Resolve an image path (quotes stripped); returns an error message or None."""
        from cloudforge.providers.images import is_image_path

        p = Path(arg.strip().strip("\"'")).expanduser()
        if not p.is_absolute():
            p = Path(self.rt.workspace) / p
        if not p.is_file() or not is_image_path(p):
            return f"Not an image file: {p}"
        self.pending_images.append(str(p.resolve()))
        return None

    def split_image_paths(self, line: str) -> str:
        """Pull existing image paths (pasted or dragged into the terminal) out of a typed goal."""
        from cloudforge.providers.images import is_image_path

        try:
            tokens = shlex.split(line, posix=False)
        except ValueError:
            return line
        rest = []
        for t in tokens:
            if is_image_path(t.strip("\"'")) and self.add_image(t) is None:
                continue
            rest.append(t)
        return " ".join(rest) if len(rest) != len(tokens) else line

    # ------------------------------------------------------------- intent
    def offer_capabilities(self, goal: str) -> None:
        """Free local check: if the goal needs an MCP server that is not set up, offer to configure it now."""
        mgr: McpManager = self.rt.mcp
        reason, entries = mgr.suggest(goal)
        if not entries or self.rt.policy.mode == Mode.PLAN:
            return
        self.console.print(f"[cyan]This looks like it needs an integration ({reason}) that is not set up.[/cyan]")
        options = [(e.id, f"{e.name} - {e.description}") for e in entries] + [("skip", "Skip - continue without it")]
        choice = self.prompter.choose("Which one should I set up?", options, "skip")
        if choice == "skip":
            mgr.declined.update(e.id for e in entries)
            return
        mcp_command(mgr, self.prompter, self.console, ["add", choice])

    def _save(self) -> None:
        from cloudforge.config.settings import save_settings

        save_settings(self.rt.settings)

    def toggle_skill(self, name: str, enable: bool) -> None:
        if not self.rt.skills.get(name):
            self.console.print(f"[red]No such skill '{escape(name)}'.[/red]")
            return
        d = set(self.rt.settings.disabled_skills)
        (d.discard if enable else d.add)(name)
        self.rt.settings.disabled_skills = sorted(d)
        self.active_skills.discard(name)
        self._save()
        self.console.print(f"Skill '{name}' {'enabled' if enable else 'disabled'} (saved).")

    def toggle_tool(self, name: str, enable: bool) -> None:
        if not self.rt.registry.get(name):
            self.console.print(f"[red]No such tool '{escape(name)}'. See /tools.[/red]")
            return
        d = set(self.rt.settings.denied_tools)
        (d.discard if enable else d.add)(name)
        self.rt.settings.denied_tools = sorted(d)
        self._save()
        self.console.print(f"Tool '{name}' {'enabled' if enable else 'disabled'} (saved); the agent will {'now' if enable else 'no longer'} be able to use it.")

    def plugins_command(self, args: list[str]) -> None:
        """Workspace Python plugins (.cloudforge/plugins/*.py): list | enable | disable | remove <name>."""
        from cloudforge.tools.plugin_tools import PLUGIN_PREFIX, plugin_dir

        c, d = self.console, plugin_dir(Path(self.rt.workspace))
        sub, name = (args[0] if args else "list"), (args[1] if len(args) > 1 else "")
        files = {f.stem: f for f in sorted(d.glob("*.py"))} if d.is_dir() else {}
        if sub == "list":
            t = Table("plugin", "status", "file")
            for stem, f in files.items():
                t.add_row(stem, "[red]disabled[/red]" if PLUGIN_PREFIX + stem in self.rt.settings.denied_tools else "on", str(f))
            c.print(t if t.row_count else "[dim]No plugins in this workspace. Ask the agent to create one (create_python_tool).[/dim]")
        elif sub in ("enable", "disable") and name in files:
            self.toggle_tool(PLUGIN_PREFIX + name, sub == "enable")
        elif sub == "remove" and name in files:
            if self.prompter.confirm(f"Delete {files[name]}?", default=False):
                files[name].unlink()
                self.rt.registry.unregister_prefix(PLUGIN_PREFIX + name)
                c.print(f"removed {name}")
        else:
            c.print("[red]Usage: /plugins [list] | enable <name> | disable <name> | remove <name>[/red]")

    def change_workspace(self, raw: str) -> bool:
        from cloudforge.runtime import switch_workspace

        try:
            ws = switch_workspace(self.rt, raw, notify=lambda m: self.console.print(f"[dim]{escape(m)}[/dim]"))
        except (NotADirectoryError, OSError) as exc:
            self.console.print(f"[red]{escape(str(exc))}[/red]")
            return False
        self.session = self.on_new()
        self.first = True
        self.active_skills.clear()
        self.console.print(f"[green]Workspace is now {escape(str(ws))}[/green] (new session {self.session.id}). File tools and approvals apply to this folder.")
        return True

    def maybe_switch_for_goal(self, goal: str) -> None:
        """If the goal names an existing folder outside the workspace (e.g. 'analyze C:\\code\\app'), offer to work there."""
        try:
            tokens = shlex.split(goal, posix=False)
        except ValueError:
            return
        for t in tokens:
            t = t.strip("\"'.,;:)")
            if not (len(t) > 2 and (t[1:3] in (":\\", ":/") or t.startswith(("/c/", "/d/", "/e/", "~", "\\\\")))):
                continue
            try:
                p = Path(normalize_user_path(t)).expanduser().resolve()
            except OSError:
                continue
            ws = Path(self.rt.workspace)
            if p.is_dir() and p != ws and ws not in p.parents:
                if self.prompter.confirm(f"Work in {p} (make it the workspace)?", default=True):
                    self.change_workspace(str(p))
                return

    # ---------------------------------------------- memory / undo / knowledge
    def compact_with_ai(self, before: int) -> None:
        from cloudforge.agent.summarize import summarize_history

        c, rt = self.console, self.rt
        if self.prompter is not None and not self.prompter.confirm(
                "This sends the older conversation to the model to summarize it (uses tokens/cost). Continue?", False):
            return
        try:
            out = summarize_history(rt.provider, rt.model, self.session.messages)
        except Exception as exc:  # provider/network errors are shown, not fatal
            c.print(f"[red]{escape(str(exc))}[/red]")
            return
        if out is None:
            c.print("Not enough older conversation to summarize yet.")
            return
        self.session.messages, usage = out
        for k in ("input_tokens", "output_tokens", "total_tokens", "cached_tokens"):
            self.session.usage[k] = self.session.usage.get(k, 0) + getattr(usage, k)
        self.store.save(self.session) if self.store else None
        from cloudforge.sessions import history_chars

        c.print(f"summarized older turns: {before:,} -> {history_chars(self.session.messages):,} chars (used {usage.total_tokens:,} tokens).")

    def undo_command(self, args: list[str]) -> None:
        from cloudforge.tools.undo import UndoStore

        c = self.console
        store = UndoStore(Path(self.rt.workspace))
        if args and args[0] == "list":
            rows = store.list()
            for r in rows[:15]:
                c.print(f"  {r['id']}  {r['tool']}  {escape(', '.join(Path(p).name for p in r['paths']))}")
            if not rows:
                c.print("Nothing to undo.")
            return
        out = store.undo_last()
        if out is None:
            c.print("Nothing to undo in this workspace.")
            return
        for label, key in (("restored", "restored"), ("removed (was created)", "removed"), ("skipped", "skipped")):
            if out[key]:
                c.print(f"{label}: {escape(', '.join(out[key]))}")
        c.print(f"[dim]undid the last '{out['tool']}' change. Only changes made through CloudForge's file tools can be undone (not shell commands). /undo list shows more.[/dim]")

    def memory_command(self, args: list[str]) -> None:
        from cloudforge.memory import MemoryStore

        c, mem = self.console, MemoryStore()
        sub = args[0] if args else "list"
        if sub == "add" and len(args) > 1:
            e = mem.add(" ".join(args[1:]), self.rt.workspace, "workspace")
            c.print(f"remembered [{e['id']}] for this workspace (use '/memory add-global <text>' for everywhere)")
        elif sub == "add-global" and len(args) > 1:
            e = mem.add(" ".join(args[1:]), None, "global")
            c.print(f"remembered [{e['id']}] globally")
        elif sub == "forget" and len(args) > 1:
            c.print("forgotten." if mem.forget(args[1]) else "no such id.")
        elif sub == "clear":
            c.print(f"cleared {mem.clear()} memories (all workspaces).")
        else:
            rows = mem.list(self.rt.workspace)
            for e in rows:
                c.print(f"  [{e['id']}] {'(global) ' if e['scope'] == 'global' else ''}{escape(e['text'])}")
            if not rows:
                c.print("No memories yet. '/memory add <text>', or tell the agent 'remember that ...'.")
            c.print("[dim]/memory add <text> | add-global <text> | forget <id> | clear. Stored in ~/.cloudforge/memory.json; injected into every prompt (keep it short).[/dim]")

    def knowledge_command(self, args: list[str]) -> None:
        from cloudforge.knowledge import default_kb, ingest_path

        c, rt = self.console, self.rt
        kb = default_kb(rt.settings, rt.provider)
        sub = args[0] if args else "list"
        if sub == "add" and len(args) > 1:
            p = Path(normalize_user_path(" ".join(args[1:]))).expanduser()
            if not p.is_absolute():
                p = Path(rt.workspace) / p
            if not p.exists():
                c.print(f"[red]Not found: {escape(str(p))}[/red]")
                return
            if kb.embedder:
                c.print(f"[dim]embedding with '{kb.embed_model}' (may incur provider cost)[/dim]")
            total, n_files, skipped = ingest_path(kb, p)
            for m in skipped:
                c.print(f"[yellow]skipped {escape(m)}[/yellow]")
            c.print(f"learned {total} chunk(s) from {n_files} file(s). The agent searches this automatically (knowledge_search).")
        elif sub == "search" and len(args) > 1:
            for h in kb.search(" ".join(args[1:]), 4):
                c.print(f"[bold]{escape(h['title'])}[/bold] [dim]({h['score']})[/dim]\n{escape(h['text'][:300])}\n")
        elif sub == "remove" and len(args) > 1 and args[1].isdigit():
            c.print("removed." if kb.remove(int(args[1])) else "no such id.")
        else:
            for d in kb.list_docs()[:30]:
                c.print(f"  {d['id']:>3}  {escape(d['title'])}  [dim]{d['chunks']} chunks[/dim]")
            c.print("[dim]/knowledge add <file-or-folder> | search <text> | remove <id>. Local only; vector search is opt-in (embedding_model).[/dim]")

    # ----------------------------------------------------------- commands
    def command(self, line: str) -> bool:
        """Handle a slash command. Returns False to exit."""
        try:
            parts = shlex.split(line)
        except ValueError:
            parts = line.split()
        cmd, args = parts[0].lower(), parts[1:]
        c, rt = self.console, self.rt
        if cmd in ("/exit", "/quit", "/q"):
            return False
        if cmd == "/help":
            c.print(HELP)
        elif cmd == "/clear":
            c.clear()
        elif cmd == "/new":
            self.session = self.on_new()
            self.first = True
            self.active_skills.clear()
            c.print(f"new session {self.session.id}")
        elif cmd == "/tools":
            if args and args[0] in ("enable", "disable") and len(args) > 1:
                self.toggle_tool(args[1], args[0] == "enable")
            else:
                t = Table("tool", "permission", "category", "status")
                for tool in rt.registry.all():
                    t.add_row(tool.name, tool.permission.value, tool.category, "[red]disabled[/red]" if tool.name in rt.settings.denied_tools else "on")
                c.print(t)
                c.print("[dim]/tools disable <name> | /tools enable <name> (saved). MCP servers: /mcp disable <id>. Skills: /skills disable <name>.[/dim]")
        elif cmd == "/plugins":
            self.plugins_command(args)
        elif cmd == "/skills":
            if args and args[0] == "clear":
                self.active_skills.clear()
            elif args and args[0] in ("enable", "disable") and len(args) > 1:
                self.toggle_skill(args[1], args[0] == "enable")
                return True
            t = Table("skill", "scope", "status", "active", "description")
            for s in rt.skills.discover():
                t.add_row(f"/{s.name}", s.scope, "on" if s.enabled else "[red]disabled[/red]", "yes" if s.name in self.active_skills else "", s.description[:60])
            c.print(t)
            c.print("[dim]Type /<skill-name> to use it for your next goal only (or /<skill-name> your goal), '/skills clear' to cancel. "
                    "/skills disable <name> | /skills enable <name> (saved). Relevant skills are also auto-selected per goal. "
                    "Create one: cloudforge skills create <name>[/dim]")
        elif cmd == "/status":
            c.print(self.status_text())
        elif cmd == "/cloud":
            from cloudforge.cloud.ops import cloud_command

            cloud_command(rt.settings, self.prompter, args, lambda m: c.print(escape(m)))
        elif cmd == "/mcp":
            mcp_command(rt.mcp, self.prompter, c, args)
        elif cmd == "/model":
            if args:
                rt.model = args[0]
                c.print(f"model for this session: {rt.settings.provider}/{rt.model}   [dim](one-off: start a goal with @<model>, e.g. @gpt-4o-mini explain this)[/dim]")
            else:
                c.print(f"{rt.settings.provider}/{rt.model}")
                try:
                    opts = [(m.id, m.id + (" (current)" if m.id == rt.model else "")) for m in rt.provider.curated_models()[:15]]
                except Exception:
                    opts = []
                if opts and self.prompter is not None:
                    pick = self.prompter.choose("Switch model for this session? (curated list; /models asks the provider)", opts + [("keep", "Keep current")], "keep")
                    if pick != "keep":
                        rt.model = pick
                        c.print(f"model for this session: {rt.settings.provider}/{rt.model}")
        elif cmd == "/context":
            from cloudforge.sessions import history_chars

            n, chars = len(self.session.messages), history_chars(self.session.messages)
            lim = rt.settings.context_char_limit
            c.print(f"history: {n} messages, ~{chars:,} chars (~{chars // 4:,} tokens) of {lim:,} chars allowed ({chars * 100 // max(lim, 1)}%). "
                    "Old turns are dropped automatically over the limit. /compact shrinks it now; /new starts fresh.")
        elif cmd == "/compact":
            from cloudforge.sessions import history_chars, shrink_tool_outputs

            before = history_chars(self.session.messages)
            if args and args[0] in ("ai", "summarize"):
                self.compact_with_ai(before)
                return True
            self.session.messages, _ = shrink_tool_outputs(self.session.messages)
            after = history_chars(self.session.messages)
            self.store.save(self.session) if self.store else None
            c.print(f"compacted old tool outputs locally (free, no model call): {before:,} -> {after:,} chars. Conversation text is kept. "
                    "For an AI summary of older turns (costs tokens): /compact ai")
        elif cmd == "/undo":
            self.undo_command(args)
        elif cmd == "/memory":
            self.memory_command(args)
        elif cmd == "/knowledge":
            self.knowledge_command(args)
        elif cmd == "/models":
            try:
                for m in rt.provider.list_models()[:40]:
                    c.print(f"  {escape(m.id)} [dim]({m.source})[/dim]")
            except Exception as exc:  # provider/network errors are shown, not fatal
                c.print(f"[red]{escape(str(exc))}[/red]")
        elif cmd == "/mode":
            if args:
                try:
                    rt.policy.mode = Mode(args[0].lower())
                except ValueError:
                    c.print("[red]Use ask, plan or auto.[/red]")
                    return True
            c.print(f"mode: {rt.policy.mode.value}")
        elif cmd == "/usage":
            c.print(self.usage_text())
        elif cmd == "/sessions":
            for s in self.store.list()[:15]:
                c.print(f"  {s.id}  {escape(s.title or '-')}  ({s.runs} runs)")
        elif cmd == "/config":
            c.print(rt.settings.model_dump())
        elif cmd in ("/cd", "/workspace"):
            if not args:
                c.print(f"workspace: {rt.workspace}   (change with: /cd <folder>)")
            else:
                self.change_workspace(" ".join(args))
        elif cmd in ("/image", "/paste"):
            default_goal = "Read the attached screenshot, explain the error, find the root cause in the workspace and fix it."
            if cmd == "/paste":
                from cloudforge.providers.images import save_clipboard_image

                saved = save_clipboard_image(Path(rt.workspace) / ".cloudforge" / "pastes")
                if saved is None:
                    c.print("[red]No image on the clipboard (Windows only). Copy a screenshot first, or use /image <path>.[/red]")
                    return True
                self.pending_images.append(str(saved))
                c.print(f"[dim]saved {escape(str(saved))}[/dim]")
                goal = " ".join(args)
            else:
                if not args:
                    c.print("[red]Usage: /image <path> [what to do][/red]")
                    return True
                err = self.add_image(args[0])
                if err:
                    c.print(f"[red]{escape(err)}[/red]")
                    return True
                goal = " ".join(args[1:])
            self.pending_goal = (goal or default_goal, [])
        elif rt.skills.get(cmd[1:]):
            name = cmd[1:]
            if args:
                self.pending_goal = (" ".join(args), [name])
            else:
                self.active_skills.add(name)
                c.print(f"Skill '{name}' will be used for your NEXT goal only (then it resets; relevant skills are still auto-picked).")
        else:
            c.print("[red]Unknown command.[/red] /help lists commands; /skills lists skills you can activate.")
        return True

    def status_text(self) -> str:
        rt = self.rt
        key = f"found via {rt.key_source}" if rt.provider and rt.key_source not in ("", "none") else ("not needed" if rt.provider else "NOT FOUND")
        return (f"provider/model: {rt.settings.provider}/{rt.model}\napi key: {key} (value never shown)\n"
                f"mode: {rt.policy.mode.value}   workspace: {rt.workspace}\nsession: {self.session.id}   active skills: {', '.join(sorted(self.active_skills)) or 'none'}\n"
                f"mcp servers: {', '.join(rt.mcp.servers()) or 'none'}")  # fmt: skip

    def usage_text(self) -> str:
        from cloudforge.agent.usage import load_pricing

        u = self.session.usage
        lines = [f"This session: in={u.get('input_tokens', 0)} out={u.get('output_tokens', 0)} total={u.get('total_tokens', 0)} cached={u.get('cached_tokens', 0)} tokens ({self.session.runs} runs)"]
        p = load_pricing().get(self.rt.model or "")
        if p:
            cached, inp = u.get("cached_tokens", 0), u.get("input_tokens", 0)
            cost = (max(inp - cached, 0) * p.get("input", 0) + cached * p.get("cached_input", p.get("input", 0)) + u.get("output_tokens", 0) * p.get("output", 0)) / 1e6
            lines.append(f"Cost estimate: ~${cost:.4f} (ESTIMATE from your ~/.cloudforge/pricing.json)")
        else:
            lines.append("Cost: unknown - add prices for this model in ~/.cloudforge/pricing.json to see estimates.")
        lines.append("Credits left: the OpenAI API does not expose your balance to API keys. Check https://platform.openai.com/settings/organization/billing/overview")
        return "\n".join(lines)

    # ---------------------------------------------------------------- loop
    def run(self) -> None:
        c, rt = self.console, self.rt
        c.print(f"[bold cyan]CloudForge[/bold cyan]  {rt.settings.provider}/{rt.model}  mode={rt.policy.mode.value}  "
                f"workspace={escape(str(rt.workspace))}  session={self.session.id}  api-key={'found (' + rt.key_source + ')' if rt.key_source not in ('', 'none') else 'n/a'}")
        c.print("[dim]Type a goal, or /help. Ask for anything (e.g. 'query my mysql database'); missing integrations are set up on request. Ctrl+C stops a task.[/dim]")
        try:
            while True:
                try:
                    line = c.input("[bold cyan]cloudforge> [/bold cyan]").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not line:
                    continue
                one_off = ""
                if line.startswith("/"):
                    if not self.command(line):
                        break
                    if self.pending_goal is None:
                        continue
                    line, extra = self.pending_goal
                    self.pending_goal = None
                else:
                    extra = []
                    if line[:1] in ("@", "$") and " " in line:
                        tok, rest = line[1:].split(None, 1)
                        # ALL_CAPS tokens look like shell variables ($HOME ...), not model ids
                        if re.fullmatch(r"[\w.:/\-]+", tok) and not re.fullmatch(r"[A-Z0-9_]+", tok):
                            one_off, line = tok, rest
                    line = self.split_image_paths(line) or "Read the attached screenshot, explain the error and fix it."
                saved_model = rt.model
                try:
                    if one_off:
                        rt.model = one_off
                        c.print(f"[dim]one-off model: {rt.settings.provider}/{one_off}[/dim]")
                    self.maybe_switch_for_goal(line)
                    self.offer_capabilities(line)
                    imgs, self.pending_images = self.pending_images, []
                    kwargs = {"images": imgs} if imgs else {}
                    skills_now = sorted(self.active_skills | set(extra))
                    self.active_skills.clear()
                    self.report(self.execute(line, self.session, self.first, skills_now, **kwargs))
                    self.first = False
                except KeyboardInterrupt:
                    c.print("[yellow]cancelled[/yellow]")
                finally:
                    if one_off:
                        rt.model = saved_model
        finally:
            rt.mcp.close_all()
            c.print("[dim]bye[/dim]")
