"""Filesystem tools. Every path is resolved through the workspace guard."""

from __future__ import annotations

import difflib
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from cloudforge.logging.redaction import redact
from cloudforge.tools.base import (
    PermissionLevel,
    RiskAssessment,
    Tool,
    ToolContext,
    ToolRegistry,
    ToolResult,
)
from cloudforge.tools.workspace import SKIP_DIRS, is_sensitive, rel, resolve_in_workspace

MAX_READ_BYTES = 200_000


# ---- list_files -------------------------------------------------------------
class ListFilesArgs(BaseModel):
    path: str = Field(".", description="Directory relative to the workspace root.")
    recursive: bool = Field(False, description="List recursively (skips .git, node_modules, .venv, ...).")
    max_entries: int = Field(200, ge=1, le=2000)


def list_files(ctx: ToolContext, a: ListFilesArgs) -> ToolResult:
    root = resolve_in_workspace(ctx.workspace, a.path)
    if not root.is_dir():
        return ToolResult(ok=False, error=f"Not a directory: {a.path}")
    entries: list[dict] = []
    truncated = False
    it = sorted(root.rglob("*")) if a.recursive else sorted(root.iterdir())
    for p in it:
        parts = set(p.relative_to(root).parts)
        if a.recursive and parts & SKIP_DIRS:
            continue
        if len(entries) >= a.max_entries:
            truncated = True
            break
        entries.append({"path": rel(ctx.workspace, p), "type": "dir" if p.is_dir() else "file",
                        "size": p.stat().st_size if p.is_file() else None})  # fmt: skip
    return ToolResult(ok=True, summary=f"{len(entries)} entries in {rel(ctx.workspace, root)}",
                      data={"entries": entries}, truncated=truncated)  # fmt: skip


# ---- read_file --------------------------------------------------------------
class ReadFileArgs(BaseModel):
    path: str
    start_line: int = Field(1, ge=1)
    end_line: int | None = Field(None, ge=1, description="Inclusive; omit to read to the end (size limited).")


def _read_assess(ctx: ToolContext, a: ReadFileArgs) -> RiskAssessment:
    try:
        if is_sensitive(resolve_in_workspace(ctx.workspace, a.path)):
            return RiskAssessment("high", "file looks like it holds credentials/secrets", force_approval=True)
    except Exception:
        pass
    return RiskAssessment("low")


def read_file(ctx: ToolContext, a: ReadFileArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    if not p.is_file():
        return ToolResult(ok=False, error=f"File not found: {a.path}")
    raw = p.read_bytes()[: MAX_READ_BYTES + 1]
    truncated = len(raw) > MAX_READ_BYTES
    if b"\x00" in raw[:4096]:
        return ToolResult(ok=False, error="Binary file; not readable as text.")
    lines = raw[:MAX_READ_BYTES].decode("utf-8", errors="replace").splitlines()
    end = a.end_line or len(lines)
    chunk = lines[a.start_line - 1 : end]
    return ToolResult(ok=True, summary=f"read {len(chunk)} lines from {a.path}", truncated=truncated,
                      data={"path": rel(ctx.workspace, p), "start_line": a.start_line, "content": redact("\n".join(chunk)),
                            "total_lines": len(lines)})  # fmt: skip


# ---- search -----------------------------------------------------------------
class SearchArgs(BaseModel):
    query: str = Field(description="Text or regex to look for in file contents.")
    path: str = "."
    regex: bool = False
    glob: str | None = Field(None, description="Only files matching this glob, e.g. '*.java'.")
    filename_only: bool = Field(False, description="Match file names instead of contents.")
    max_results: int = Field(50, ge=1, le=500)


def search_files(ctx: ToolContext, a: SearchArgs) -> ToolResult:
    root = resolve_in_workspace(ctx.workspace, a.path)
    try:
        pat = re.compile(a.query if a.regex else re.escape(a.query), re.I)
    except re.error as exc:
        return ToolResult(ok=False, error=f"Invalid regex: {exc}")
    results: list[dict] = []
    truncated = False
    files = [root] if root.is_file() else sorted(root.rglob(a.glob or "*"))
    for p in files:
        if len(results) >= a.max_results:
            truncated = True
            break
        if not p.is_file():
            continue
        if p != root and set(p.relative_to(root if root.is_dir() else root.parent).parts) & SKIP_DIRS:
            continue
        if is_sensitive(p):
            continue
        if a.filename_only:
            if pat.search(p.name):
                results.append({"path": rel(ctx.workspace, p)})
            continue
        try:
            if p.stat().st_size > MAX_READ_BYTES * 5:
                continue
            text = p.read_bytes().decode("utf-8", errors="strict")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if pat.search(line):
                results.append({"path": rel(ctx.workspace, p), "line": i, "text": redact(line.strip()[:200])})
                if len(results) >= a.max_results:
                    truncated = True
                    break
    return ToolResult(ok=True, summary=f"{len(results)} matches", data={"results": results}, truncated=truncated)


# ---- write_file / edit_file ---------------------------------------------------
class WriteFileArgs(BaseModel):
    path: str
    content: str
    overwrite: bool = Field(True, description="If false, fail when the file already exists.")


def write_file(ctx: ToolContext, a: WriteFileArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    existed = p.exists()
    if existed and p.is_dir():
        return ToolResult(ok=False, error=f"{a.path} is a directory")
    if existed and not a.overwrite:
        return ToolResult(ok=False, error=f"{a.path} already exists and overwrite=false")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(a.content, encoding="utf-8", newline="")
    r = rel(ctx.workspace, p)
    return ToolResult(ok=True, summary=f"{'overwrote' if existed else 'created'} {r} ({len(a.content)} chars)",
                      data={"path": r, "created": not existed}, changed_paths=[r])  # fmt: skip


class EditFileArgs(BaseModel):
    path: str
    old_text: str = Field(description="Exact text to replace; must be unique unless replace_all is true.")
    new_text: str
    replace_all: bool = False


def _diff(old: str, new: str, name: str, max_lines: int = 80) -> str:
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{name}", f"b/{name}", lineterm="", n=2))
    if len(lines) > max_lines:
        lines = [*lines[:max_lines], f"... ({len(lines) - max_lines} more diff lines)"]
    return "\n".join(lines) or "(no textual change)"


def _read_text_or_empty(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", newline="") if p.is_file() else ""
    except (OSError, UnicodeDecodeError):
        return ""


def write_preview(ctx: ToolContext, a: WriteFileArgs) -> str:
    p = resolve_in_workspace(ctx.workspace, a.path)
    return ("(new file)\n" if not p.exists() else "") + _diff(_read_text_or_empty(p), a.content, a.path)


def edit_preview(ctx: ToolContext, a: EditFileArgs) -> str:
    p = resolve_in_workspace(ctx.workspace, a.path)
    old = _read_text_or_empty(p)
    if not a.old_text or a.old_text not in old:
        return "(old_text not found; the edit will fail)"
    return _diff(old, old.replace(a.old_text, a.new_text) if a.replace_all else old.replace(a.old_text, a.new_text, 1), a.path)


def delete_preview(ctx: ToolContext, a: DeleteArgs) -> str:
    p = resolve_in_workspace(ctx.workspace, a.path)
    if p.is_dir():
        files = [f for f in p.rglob("*") if f.is_file()]
        return f"Deletes directory {a.path} with {len(files)} file(s)"
    return f"Deletes file {a.path} ({p.stat().st_size} bytes)" if p.exists() else "(path does not exist)"


def edit_file(ctx: ToolContext, a: EditFileArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    if not p.is_file():
        return ToolResult(ok=False, error=f"File not found: {a.path}")
    text = p.read_text(encoding="utf-8", newline="")
    count = text.count(a.old_text)
    if not a.old_text:
        return ToolResult(ok=False, error="old_text must not be empty")
    if count == 0:
        return ToolResult(ok=False, error="old_text not found in file")
    if count > 1 and not a.replace_all:
        return ToolResult(ok=False, error=f"old_text matches {count} places; add context or set replace_all=true")
    p.write_text(text.replace(a.old_text, a.new_text) if a.replace_all else text.replace(a.old_text, a.new_text, 1),
                 encoding="utf-8", newline="")  # fmt: skip
    r = rel(ctx.workspace, p)
    return ToolResult(ok=True, summary=f"edited {r} ({count if a.replace_all else 1} replacement(s))",
                      data={"path": r}, changed_paths=[r])  # fmt: skip


# ---- make_dir / move / copy / delete -----------------------------------------
class MakeDirArgs(BaseModel):
    path: str


def make_dir(ctx: ToolContext, a: MakeDirArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    existed = p.exists()
    p.mkdir(parents=True, exist_ok=True)
    r = rel(ctx.workspace, p)
    return ToolResult(ok=True, summary=f"{'exists' if existed else 'created'} directory {r}", data={"path": r},
                      changed_paths=[] if existed else [r])  # fmt: skip


class MoveArgs(BaseModel):
    source: str
    destination: str


def move_path(ctx: ToolContext, a: MoveArgs) -> ToolResult:
    s = resolve_in_workspace(ctx.workspace, a.source)
    d = resolve_in_workspace(ctx.workspace, a.destination)
    if not s.exists():
        return ToolResult(ok=False, error=f"Source not found: {a.source}")
    if d.exists():
        return ToolResult(ok=False, error=f"Destination already exists: {a.destination}")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    rs, rd = rel(ctx.workspace, s), rel(ctx.workspace, d)
    return ToolResult(ok=True, summary=f"moved {rs} -> {rd}", data={"from": rs, "to": rd}, changed_paths=[rs, rd])


def copy_path(ctx: ToolContext, a: MoveArgs) -> ToolResult:
    s = resolve_in_workspace(ctx.workspace, a.source)
    d = resolve_in_workspace(ctx.workspace, a.destination)
    if not s.exists():
        return ToolResult(ok=False, error=f"Source not found: {a.source}")
    if d.exists():
        return ToolResult(ok=False, error=f"Destination already exists: {a.destination}")
    d.parent.mkdir(parents=True, exist_ok=True)
    if s.is_dir():
        shutil.copytree(s, d)
    else:
        shutil.copy2(s, d)
    rd = rel(ctx.workspace, d)
    return ToolResult(ok=True, summary=f"copied {rel(ctx.workspace, s)} -> {rd}", data={"to": rd}, changed_paths=[rd])


class DeleteArgs(BaseModel):
    path: str
    recursive: bool = Field(False, description="Required to delete a non-empty directory.")


def _delete_assess(ctx: ToolContext, a: DeleteArgs) -> RiskAssessment:
    try:
        p = resolve_in_workspace(ctx.workspace, a.path)
        if p == ctx.workspace.resolve():
            return RiskAssessment("critical", "refusing to delete the workspace root", deny=True)
    except Exception:
        pass
    return RiskAssessment("critical", "permanent deletion", force_approval=True)


def delete_path(ctx: ToolContext, a: DeleteArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    if p == ctx.workspace.resolve():
        return ToolResult(ok=False, error="Refusing to delete the workspace root")
    if not p.exists():
        return ToolResult(ok=False, error=f"Not found: {a.path}")
    r = rel(ctx.workspace, p)
    if p.is_dir() and not p.is_symlink():
        if any(p.iterdir()) and not a.recursive:
            return ToolResult(ok=False, error="Directory not empty; set recursive=true")
        shutil.rmtree(p)
    else:
        p.unlink()
    return ToolResult(ok=True, summary=f"deleted {r}", data={"path": r}, changed_paths=[r])


# ---- file_info ----------------------------------------------------------------
class FileInfoArgs(BaseModel):
    path: str


def file_info(ctx: ToolContext, a: FileInfoArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    if not p.exists():
        return ToolResult(ok=False, error=f"Not found: {a.path}")
    st = p.stat()
    return ToolResult(ok=True, summary=f"info for {rel(ctx.workspace, p)}", data={
        "path": rel(ctx.workspace, p), "type": "dir" if p.is_dir() else "file", "size": st.st_size,
        "modified_utc": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(),
        "is_symlink": Path(ctx.workspace, a.path).is_symlink(), "sensitive": is_sensitive(p),
    })  # fmt: skip


def register(reg: ToolRegistry) -> None:
    R, W, D = PermissionLevel.READ, PermissionLevel.WRITE, PermissionLevel.DESTRUCTIVE
    reg.register(Tool("list_files", "List files and directories inside the workspace.", ListFilesArgs, list_files, "filesystem", R, ("path",)))
    reg.register(Tool("read_file", "Read a text file (optionally a line range) from the workspace.", ReadFileArgs, read_file, "filesystem", R, ("path",), assess=_read_assess))
    reg.register(Tool("search_files", "Search file contents (text/regex) or file names in the workspace.", SearchArgs, search_files, "filesystem", R, ("path",)))
    reg.register(Tool("file_info", "Get metadata (type, size, modified time) for a path.", FileInfoArgs, file_info, "filesystem", R, ("path",)))
    reg.register(Tool("write_file", "Create or overwrite a text file. Requires approval in ASK mode.", WriteFileArgs, write_file, "filesystem", W, ("path",),
                      describe=lambda a: f"write {len(a.content)} chars to {a.path}", hook_group="file_write", preview=write_preview))  # fmt: skip
    reg.register(Tool("edit_file", "Replace exact text in an existing file. Requires approval in ASK mode.", EditFileArgs, edit_file, "filesystem", W, ("path",),
                      describe=lambda a: f"edit {a.path}: replace {len(a.old_text)} chars", hook_group="file_write", preview=edit_preview))  # fmt: skip
    reg.register(Tool("make_dir", "Create a directory (and parents).", MakeDirArgs, make_dir, "filesystem", W, ("path",)))
    reg.register(Tool("move_path", "Move or rename a file/directory (no overwrite).", MoveArgs, move_path, "filesystem", W, ("source", "destination"),
                      describe=lambda a: f"move {a.source} -> {a.destination}", hook_group="file_write"))  # fmt: skip
    reg.register(Tool("copy_path", "Copy a file/directory (no overwrite).", MoveArgs, copy_path, "filesystem", W, ("source", "destination"),
                      describe=lambda a: f"copy {a.source} -> {a.destination}", hook_group="file_write"))  # fmt: skip
    reg.register(Tool("delete_path", "Permanently delete a file or directory. HIGH RISK: always needs explicit approval.", DeleteArgs, delete_path, "filesystem", D, ("path",),
                      assess=_delete_assess, describe=lambda a: f"DELETE {a.path}{' (recursive)' if a.recursive else ''}", hook_group="file_write", preview=delete_preview))  # fmt: skip
