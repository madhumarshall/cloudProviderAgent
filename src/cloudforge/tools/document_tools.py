"""Document tools: read common non-plain-text formats and compare files/folders. Stdlib only (optional pypdf for PDF)."""

from __future__ import annotations

import csv
import difflib
import io
import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

from cloudforge.logging.redaction import redact
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult
from cloudforge.tools.workspace import SKIP_DIRS, is_sensitive, rel, resolve_in_workspace

MAX_CHARS = 60_000
NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)  # type: ignore[union-attr]
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path: Path, max_rows: int) -> dict:
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{NS_MAIN}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{NS_MAIN}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        names = [s.get("name", "") for s in wb.iter(f"{NS_MAIN}sheet")]
        sheets = {}
        for i, name in enumerate(names, 1):
            member = f"xl/worksheets/sheet{i}.xml"
            if member not in z.namelist():
                continue
            rows: list[list[str]] = []
            for row in ET.fromstring(z.read(member)).iter(f"{NS_MAIN}row"):
                if len(rows) >= max_rows:
                    break
                cells: list[str] = []
                for c in row.iter(f"{NS_MAIN}c"):
                    idx = _col_index(c.get("r", "A1"))
                    cells.extend([""] * (idx - len(cells) + 1))
                    v = c.find(f"{NS_MAIN}v")
                    t = c.get("t")
                    if t == "s" and v is not None:
                        cells[idx] = shared[int(v.text)]
                    elif t == "inlineStr":
                        cells[idx] = "".join(x.text or "" for x in c.iter(f"{NS_MAIN}t"))
                    else:
                        cells[idx] = (v.text or "") if v is not None else ""
                rows.append(cells)
            sheets[name] = rows
    return {"format": "xlsx", "sheets": sheets}


def read_docx(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    paras = ["".join(t.text or "" for t in p.iter(f"{NS_WORD}t")) for p in root.iter(f"{NS_WORD}p")]
    return {"format": "docx", "text": "\n".join(p for p in paras if p)}


def read_pdf(path: Path) -> dict:
    try:
        from pypdf import PdfReader  # optional dependency
    except ImportError:
        raise RuntimeError("PDF reading needs the optional 'pypdf' package (pip install pypdf).") from None
    return {"format": "pdf", "text": "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)}


def extract(path: Path, max_rows: int = 200) -> dict:
    """Return structured content for a document, by extension."""
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        return read_xlsx(path, max_rows)
    if ext == ".docx":
        return read_docx(path)
    if ext == ".pdf":
        return read_pdf(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if ext in (".csv", ".tsv"):
        rows = list(csv.reader(io.StringIO(text), delimiter="\t" if ext == ".tsv" else ","))
        return {"format": ext[1:], "sheets": {"data": rows[:max_rows]}, "total_rows": len(rows)}
    if ext == ".json":
        return {"format": "json", "text": json.dumps(json.loads(text), indent=2)}
    return {"format": ext.lstrip(".") or "text", "text": text}


def _render(doc: dict) -> str:
    if "sheets" in doc:
        parts = []
        for name, rows in doc["sheets"].items():
            parts.append(f"## {name}\n" + "\n".join("\t".join(r) for r in rows))
        return "\n".join(parts)
    return doc["text"]


class ReadDocArgs(BaseModel):
    path: str
    max_rows: int = Field(200, ge=1, le=5000, description="Rows per sheet for spreadsheets/CSV.")


def _doc_assess(ctx: ToolContext, a: ReadDocArgs) -> RiskAssessment:
    if is_sensitive(resolve_in_workspace(ctx.workspace, a.path)):
        return RiskAssessment("high", "file looks like it holds credentials/secrets", force_approval=True)
    return RiskAssessment("low")


def read_document(ctx: ToolContext, a: ReadDocArgs) -> ToolResult:
    p = resolve_in_workspace(ctx.workspace, a.path)
    if not p.is_file():
        return ToolResult(ok=False, error=f"File not found: {a.path}")
    try:
        doc = extract(p, a.max_rows)
    except (RuntimeError, zipfile.BadZipFile, ValueError, KeyError) as exc:
        return ToolResult(ok=False, error=f"cannot read {a.path}: {exc}")
    text = redact(_render(doc))
    return ToolResult(ok=True, summary=f"read {doc['format']} document {a.path}", truncated=len(text) > MAX_CHARS,
                      data={"path": rel(ctx.workspace, p), "format": doc["format"], "content": text[:MAX_CHARS]})  # fmt: skip


class CompareArgs(BaseModel):
    path_a: str = Field(description="First file or folder (the 'before').")
    path_b: str = Field(description="Second file or folder (the 'after').")
    context_lines: int = Field(3, ge=0, le=20)


def _lines(p: Path) -> list[str]:
    if p.suffix.lower() in (".xlsx", ".xlsm", ".docx", ".pdf", ".csv", ".tsv", ".json"):
        return _render(extract(p, 2000)).splitlines()
    return p.read_text(encoding="utf-8", errors="replace").splitlines()


def _files(root: Path) -> dict[str, Path]:
    return {str(f.relative_to(root)): f for f in sorted(root.rglob("*")) if f.is_file() and not (set(f.relative_to(root).parts) & SKIP_DIRS)}


def compare_files(ctx: ToolContext, a: CompareArgs) -> ToolResult:
    pa, pb = resolve_in_workspace(ctx.workspace, a.path_a), resolve_in_workspace(ctx.workspace, a.path_b)
    if not pa.exists() or not pb.exists():
        return ToolResult(ok=False, error="Both paths must exist.")
    if pa.is_dir() != pb.is_dir():
        return ToolResult(ok=False, error="Compare two files or two folders, not a mix.")
    if pa.is_file():
        diff = list(difflib.unified_diff(_lines(pa), _lines(pb), a.path_a, a.path_b, n=a.context_lines, lineterm=""))
        text = redact("\n".join(diff))
        return ToolResult(ok=True, summary="files identical" if not diff else f"{len(diff)} diff line(s)", truncated=len(text) > MAX_CHARS,
                          data={"identical": not diff, "diff": text[:MAX_CHARS]})  # fmt: skip
    fa, fb = _files(pa), _files(pb)
    changed = [n for n in sorted(fa.keys() & fb.keys()) if fa[n].read_bytes() != fb[n].read_bytes()]
    only_a, only_b = sorted(fa.keys() - fb.keys()), sorted(fb.keys() - fa.keys())
    return ToolResult(ok=True, summary=f"{len(changed)} changed, {len(only_a)} only in A, {len(only_b)} only in B",
                      data={"changed": changed[:300], "only_in_a": only_a[:300], "only_in_b": only_b[:300]})  # fmt: skip


def register(reg: ToolRegistry) -> None:
    R = PermissionLevel.READ
    reg.register(Tool("read_document", "Read .xlsx/.docx/.pdf/.csv/.tsv/.json documents as text (no extra tools needed).", ReadDocArgs, read_document, "documents", R, ("path",), assess=_doc_assess))
    reg.register(Tool("compare_files", "Compare two files (any readable type incl. xlsx/docx/csv) as a unified diff, or two folders (changed/added/removed).", CompareArgs, compare_files, "documents", R, ("path_a", "path_b")))
