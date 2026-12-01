"""Minimal Model Context Protocol client (JSON-RPC 2.0) with stdio and streamable-HTTP transports.

Deliberately dependency-free (stdlib only) so the portable bundle stays small and works offline. It implements what
an agent needs: ``initialize``, ``tools/list`` and ``tools/call``. Server-initiated requests (sampling, roots, ...)
are refused with "method not found" - CloudForge never lets an MCP server drive the model.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from collections import deque
from itertools import count
from typing import Any

from cloudforge.logging.redaction import redact

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "cloudforge", "version": "1"}


class McpError(Exception):
    """Raised for transport failures, protocol errors and server-reported errors."""


class _BaseClient:
    server_info: dict[str, Any]

    def start(self, timeout: float = 60) -> dict[str, Any]:  # pragma: no cover - interface
        raise NotImplementedError

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> Any:  # pragma: no cover
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover
        raise NotImplementedError

    def list_tools(self, timeout: float = 30) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(20):
            result = self.request("tools/list", {"cursor": cursor} if cursor else {}, timeout)
            tools.extend(result.get("tools", []))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float = 60) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments}, timeout)


class StdioMcpClient(_BaseClient):
    """Launches the server as a subprocess and speaks newline-delimited JSON-RPC over its stdin/stdout."""

    def __init__(self, command: str, args: list[str], env: dict[str, str] | None = None, cwd: str | None = None):
        self.command, self.args, self.extra_env, self.cwd = command, list(args), dict(env or {}), cwd
        self._proc: subprocess.Popen[bytes] | None = None
        self._ids = count(1)
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._stderr: deque[str] = deque(maxlen=40)
        self.server_info = {}

    # ---------------------------------------------------------- lifecycle
    def start(self, timeout: float = 60) -> dict[str, Any]:
        exe = shutil.which(self.command) or self.command
        env = {**os.environ, **self.extra_env}
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self._proc = subprocess.Popen(  # noqa: S603 - fixed argv from user-approved config, no shell
                [exe, *self.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env, cwd=self.cwd, creationflags=flags,
            )  # fmt: skip
        except OSError as exc:
            raise McpError(f"Could not start '{self.command}': {exc}. Is it installed and on PATH?") from exc
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            result = self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO}, timeout)
        except McpError:
            self.close()
            raise
        self.server_info = result.get("serverInfo", {})
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()

    def stderr_tail(self) -> str:
        return redact("\n".join(self._stderr))[-1500:]

    # ----------------------------------------------------------- plumbing
    def _send(self, message: dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin:
            raise McpError("server is not running")
        data = (json.dumps(message) + "\n").encode("utf-8")
        try:
            with self._lock:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
        except OSError as exc:
            raise McpError(f"server closed its input ({exc}). {self.stderr_tail()}") from exc

    def _read_stdout(self) -> None:
        assert self._proc and self._proc.stdout
        for raw in iter(self._proc.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                continue  # some servers print banners to stdout; ignore non-JSON lines
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            self._dispatch(msg)
        for q in list(self._pending.values()):  # process ended: wake every waiter
            q.put({"error": {"code": -32000, "message": "server process exited"}})

    def _read_stderr(self) -> None:
        assert self._proc and self._proc.stderr
        for raw in iter(self._proc.stderr.readline, b""):
            self._stderr.append(raw.decode("utf-8", errors="replace").rstrip())

    def _dispatch(self, msg: dict[str, Any]) -> None:
        if "id" in msg and ("result" in msg or "error" in msg):
            q = self._pending.get(msg["id"])
            if q:
                q.put(msg)
        elif "id" in msg and "method" in msg:  # server -> client request
            if msg["method"] == "ping":
                reply: dict[str, Any] = {"jsonrpc": "2.0", "id": msg["id"], "result": {}}
            else:
                reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "method not supported by CloudForge"}}
            try:
                self._send(reply)
            except McpError:
                pass

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> Any:
        rid = next(self._ids)
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        self._pending[rid] = q
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            try:
                msg = q.get(timeout=timeout)
            except queue.Empty as exc:
                raise McpError(f"'{method}' timed out after {timeout:.0f}s. {self.stderr_tail()}".strip()) from exc
        finally:
            self._pending.pop(rid, None)
        if "error" in msg:
            err = msg["error"]
            tail = self.stderr_tail() if err.get("message") == "server process exited" else ""
            raise McpError(f"{redact(str(err.get('message', err)))} {tail}".strip())
        return msg.get("result", {})


class HttpMcpClient(_BaseClient):
    """Streamable-HTTP transport (POST JSON-RPC; responses are JSON or a single SSE event)."""

    def __init__(self, url: str, headers: dict[str, str] | None = None):
        self.url, self.headers = url, dict(headers or {})
        self._ids = count(1)
        self._session: str | None = None
        self.server_info = {}

    def _post(self, message: dict[str, Any], timeout: float) -> dict[str, Any] | None:
        hdrs = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.headers}
        if self._session:
            hdrs["Mcp-Session-Id"] = self._session
        req = urllib.request.Request(self.url, data=json.dumps(message).encode(), headers=hdrs, method="POST")  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - user-configured URL
                self._session = resp.headers.get("Mcp-Session-Id") or self._session
                body = resp.read().decode("utf-8", errors="replace")
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            hint = "check credentials/headers" if exc.code in (401, 403) else str(exc.reason)
            raise McpError(f"HTTP {exc.code} from MCP server ({hint})") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise McpError(f"Could not reach MCP server: {exc}") from exc
        if "id" not in message or not body.strip():
            return None
        if "text/event-stream" in ctype:
            for line in body.splitlines():
                if line.startswith("data:"):
                    try:
                        data = json.loads(line[5:].strip())
                    except json.JSONDecodeError:
                        continue
                    if data.get("id") == message["id"]:
                        return data
            return None
        return json.loads(body)

    def start(self, timeout: float = 30) -> dict[str, Any]:
        result = self.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO}, timeout)
        self.server_info = result.get("serverInfo", {})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout)
        return result

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> Any:
        rid = next(self._ids)
        msg = self._post({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}, timeout)
        if msg is None:
            raise McpError(f"no response to '{method}'")
        if "error" in msg:
            raise McpError(redact(str(msg["error"].get("message", msg["error"]))))
        return msg.get("result", {})

    def close(self) -> None:
        return None
