"""Start, stop and check a local Ollama server.

CloudForge only stops a server that *it* started (tracked by a pid file). A server started by the Ollama desktop
app or a system service is left alone; the caller is told how to stop it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from cloudforge.config.settings import home_dir

DEFAULT_URL = "http://localhost:11434/v1"
_WIN_PATHS = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
    Path(os.environ.get("ProgramFiles", "")) / "Ollama" / "ollama.exe",
)


def find_ollama() -> str | None:
    """Locate the ollama executable (PATH first, then the default Windows install locations)."""
    found = shutil.which("ollama")
    if found:
        return found
    for candidate in _WIN_PATHS:
        if candidate.is_file():
            return str(candidate)
    return None


def _root(url: str) -> str:
    return url.rstrip("/").removesuffix("/v1")


def is_running(url: str = DEFAULT_URL, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(_root(url) + "/api/tags", timeout=timeout) as resp:  # noqa: S310 - user-configured URL
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _pid_file() -> Path:
    return home_dir() / "ollama.pid"


def start(url: str = DEFAULT_URL, wait: float = 15.0) -> tuple[bool, str]:
    """Start ``ollama serve`` in the background. Returns (ok, message)."""
    if is_running(url):
        return True, "Ollama is already running."
    exe = find_ollama()
    if not exe:
        return False, "Ollama is not installed. Get it from https://ollama.com/download then retry."
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen([exe, "serve"], **kwargs)  # noqa: S603 - fixed argv, no shell
    except OSError as exc:
        return False, f"Could not start Ollama: {exc}"
    pid_file = _pid_file()
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(proc.pid), encoding="utf-8")
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if is_running(url):
            return True, f"Ollama started (pid {proc.pid})."
        if proc.poll() is not None:
            pid_file.unlink(missing_ok=True)
            return False, "Ollama exited right after starting (is another instance or port in use?)."
        time.sleep(0.5)
    return False, "Started Ollama but it did not respond in time; try 'cloudforge ollama status'."


def stop(url: str = DEFAULT_URL) -> tuple[bool, str]:
    """Stop a server that CloudForge started. Otherwise explain how to stop it manually."""
    pid_file = _pid_file()
    if pid_file.is_file():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except ValueError:
            pid_file.unlink(missing_ok=True)
            pid = 0
        if pid:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)  # noqa: S603,S607
            else:
                try:
                    os.kill(pid, 15)
                except OSError:
                    pass
            pid_file.unlink(missing_ok=True)
            return True, f"Stopped the Ollama server started by CloudForge (pid {pid})."
    if not is_running(url):
        return True, "Ollama is not running."
    return False, (
        "That Ollama server was not started by CloudForge, so it is left running. Stop it yourself: "
        "quit the Ollama tray icon (Windows/macOS: right-click -> Quit), or 'sudo systemctl stop ollama' (Linux), "
        "or Ctrl+C in the terminal running 'ollama serve'."
    )


def list_models_cli() -> str:
    """Return the output of ``ollama list`` (empty string if unavailable)."""
    exe = find_ollama()
    if not exe:
        return ""
    try:
        res = subprocess.run([exe, "list"], capture_output=True, text=True, timeout=15, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip()
