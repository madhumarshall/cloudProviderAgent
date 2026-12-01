"""Undo for file changes made by CloudForge tools (write/edit/move/copy/delete).

Before a file-changing tool runs, the affected paths are copied to ``<CLOUDFORGE_HOME>/undo/<workspace-hash>/<entry>/``.
``undo_last`` restores the newest entry. Limits: only changes made through CloudForge's file tools are covered - not
shell commands or plugins - and files over MAX_FILE_BYTES are not snapshotted.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Any

from cloudforge.config.settings import home_dir
from cloudforge.tools.workspace import WorkspaceError, resolve_in_workspace

MAX_FILE_BYTES = 20_000_000
MAX_ENTRIES = 50


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def _remove(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    elif p.exists() or p.is_symlink():
        p.unlink()


class UndoStore:
    def __init__(self, workspace: Path, root: Path | None = None):
        self.workspace = workspace.resolve()
        key = hashlib.sha1(str(self.workspace).encode()).hexdigest()[:12]
        self.root = (root or home_dir() / "undo") / key

    def record(self, tool: str, paths: list[Path]) -> str | None:
        """Snapshot ``paths`` (existing or not) before a change. Returns the entry id."""
        if not paths:
            return None
        entry = self.root / f"{time.time_ns()}"
        entry.mkdir(parents=True, exist_ok=True)
        items: list[dict[str, Any]] = []
        for i, p in enumerate(dict.fromkeys(paths)):
            item: dict[str, Any] = {"path": str(p), "existed": p.exists(), "saved": None}
            if p.exists():
                if _size(p) > MAX_FILE_BYTES:
                    item["note"] = "too large to snapshot"
                else:
                    dest = entry / str(i)
                    shutil.copytree(p, dest) if p.is_dir() else shutil.copy2(p, dest)
                    item["saved"] = str(i)
                    item["kind"] = "dir" if p.is_dir() else "file"
            items.append(item)
        (entry / "meta.json").write_text(json.dumps({"tool": tool, "time": time.time(), "items": items}), encoding="utf-8")
        self._prune()
        return entry.name

    def discard(self, entry_id: str | None) -> None:
        if entry_id and (self.root / entry_id).is_dir():
            shutil.rmtree(self.root / entry_id, ignore_errors=True)

    def _entries(self) -> list[Path]:
        return sorted(p for p in self.root.glob("*") if (p / "meta.json").is_file()) if self.root.exists() else []

    def _prune(self) -> None:
        for old in self._entries()[:-MAX_ENTRIES]:
            shutil.rmtree(old, ignore_errors=True)

    def list(self) -> list[dict[str, Any]]:
        out = []
        for e in reversed(self._entries()):
            meta = json.loads((e / "meta.json").read_text(encoding="utf-8"))
            out.append({"id": e.name, "tool": meta["tool"], "paths": [i["path"] for i in meta["items"]]})
        return out

    def undo_last(self) -> dict[str, Any] | None:
        """Restore the newest snapshot. Returns {tool, restored, removed, skipped} or None if nothing to undo."""
        entries = self._entries()
        if not entries:
            return None
        entry = entries[-1]
        meta = json.loads((entry / "meta.json").read_text(encoding="utf-8"))
        restored: list[str] = []
        removed: list[str] = []
        skipped: list[str] = []
        for item in reversed(meta["items"]):
            try:
                target = resolve_in_workspace(self.workspace, item["path"])
            except WorkspaceError:
                skipped.append(item["path"])
                continue
            name = str(target.relative_to(self.workspace))
            if item["existed"] and item["saved"] is None:
                skipped.append(f"{name} ({item.get('note', 'no snapshot')})")
                continue
            _remove(target)
            if item["existed"]:
                target.parent.mkdir(parents=True, exist_ok=True)
                src = entry / item["saved"]
                shutil.copytree(src, target) if item.get("kind") == "dir" else shutil.copy2(src, target)
                restored.append(name)
            else:
                removed.append(name)
        shutil.rmtree(entry, ignore_errors=True)
        return {"tool": meta["tool"], "restored": restored, "removed": removed, "skipped": skipped}
