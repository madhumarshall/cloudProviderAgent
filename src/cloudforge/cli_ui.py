"""Rich-based terminal implementations of the UI and setup prompter."""

from __future__ import annotations

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.syntax import Syntax

from cloudforge.agent.ui import AgentUI
from cloudforge.policies import ApprovalRequest

RISK_STYLE = {"low": "green", "medium": "yellow", "high": "red", "critical": "bold red"}


class RichUI(AgentUI):
    supports_stream = True

    def __init__(self, console: Console | None = None, verbose: bool = False):
        self.console = console or Console()
        self.verbose = verbose
        self._streaming = False

    def notice(self, message: str) -> None:
        self.console.print(f"[cyan]{escape(message)}[/cyan]")

    def warn(self, message: str) -> None:
        self.console.print(f"[yellow]! {escape(message)}[/yellow]")

    def assistant_text(self, text: str) -> None:
        self.console.print(Panel(escape(text.strip()), title="model", border_style="blue"))

    def stream_text(self, delta: str) -> None:
        if not self._streaming:
            self._streaming = True
            self.console.print("[bold blue]model:[/bold blue] ", end="")
        self.console.print(delta, end="", markup=False, highlight=False, soft_wrap=True)

    def stream_end(self) -> None:
        if self._streaming:
            self._streaming = False
            self.console.print()

    def tool_call(self, name: str, summary: str) -> None:
        self.console.print(f"[bold]> {escape(name)}[/bold] {escape(summary)}")

    def tool_result(self, name: str, ok: bool, summary: str) -> None:
        mark = "[green]ok[/green]" if ok else "[red]failed[/red]"
        self.console.print(f"  {mark} {escape(summary)}")

    def approve(self, request: ApprovalRequest) -> bool:
        style = RISK_STYLE.get(request.risk, "yellow")
        body = (
            f"[bold]Action:[/bold] {escape(request.description)}\n"
            f"[bold]Tool:[/bold]   {escape(request.tool)}\n"
            f"[bold]Target:[/bold] {escape(', '.join(request.targets) or '-')}\n"
            f"[bold]Reason:[/bold] {escape(request.reason)}\n"
            f"[bold]Risk:[/bold]   [{style}]{request.risk}[/{style}]"
        )
        self.console.print(Panel(body, title="Approval required", border_style=style))
        if request.preview:
            self.console.print(Syntax(request.preview, "diff", theme="ansi_dark", word_wrap=True))
        try:
            return Confirm.ask("Approve this action?", default=False, console=self.console)
        except (EOFError, KeyboardInterrupt):
            return False


class RichPrompter:
    def __init__(self, console: Console | None = None):
        self.console = console or Console()

    def say(self, message: str) -> None:
        self.console.print(escape(message))

    def choose(self, message: str, options: list[tuple[str, str]], default: str) -> str:
        self.console.print(f"\n[bold]{escape(message)}[/bold]")
        for i, (_, label) in enumerate(options, 1):
            self.console.print(f"  {i}. {escape(label)}")
        keys = [k for k, _ in options]
        dflt = str(keys.index(default) + 1) if default in keys else "1"
        while True:
            ans = Prompt.ask("Choose number", default=dflt, console=self.console).strip()
            if ans.isdigit() and 1 <= int(ans) <= len(keys):
                return keys[int(ans) - 1]
            if ans in keys:
                return ans
            self.console.print("[red]Invalid choice.[/red]")

    def secret(self, message: str) -> str:
        value = Prompt.ask(message, password=True, console=self.console)
        if not value.strip():
            self.console.print("[yellow]Nothing was received. In Git Bash use 'bash scripts/cloudforge.sh setup' (it uses winpty "
                               "so hidden input works), or run setup from PowerShell.[/yellow]")
        return value

    def confirm(self, message: str, default: bool = False) -> bool:
        return Confirm.ask(message, default=default, console=self.console)

    def text(self, message: str, default: str = "") -> str:
        return Prompt.ask(message, default=default, console=self.console, show_default=bool(default))
