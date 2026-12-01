"""Knowledge tools: the agent retrieves from, and (with approval) adds to, the local knowledge base."""

from __future__ import annotations

from pydantic import BaseModel, Field

from cloudforge.knowledge import default_kb
from cloudforge.logging.redaction import redact
from cloudforge.tools.base import PermissionLevel, RiskAssessment, Tool, ToolContext, ToolRegistry, ToolResult
from cloudforge.tools.document_tools import _render, extract
from cloudforge.tools.workspace import is_sensitive, rel, resolve_in_workspace


class SearchKbArgs(BaseModel):
    query: str = Field(description="What you need to know, in a few keywords.")
    k: int = Field(4, ge=1, le=10)


def knowledge_search(ctx: ToolContext, a: SearchKbArgs) -> ToolResult:
    kb = ctx.extras.get("kb") or default_kb()
    hits = kb.search(a.query, a.k)
    for h in hits:
        h["text"] = redact(h["text"])
    data: dict = {"hits": hits}
    if getattr(kb, "warning", ""):
        data["warning"] = kb.warning
    return ToolResult(ok=True, summary=f"{len(hits)} knowledge hit(s)", data=data)


class AddKbArgs(BaseModel):
    path: str | None = Field(None, description="Workspace file to learn from (md, txt, pdf, docx, xlsx, csv, json, code).")
    text: str | None = Field(None, description="Or literal text/notes to remember.")
    title: str = Field("", description="Short title.")


def _add_assess(ctx: ToolContext, a: AddKbArgs) -> RiskAssessment:
    if a.path and is_sensitive(resolve_in_workspace(ctx.workspace, a.path)):
        return RiskAssessment("critical", "file looks like it holds secrets", deny=True)
    return RiskAssessment("medium", "stores content in your local knowledge base (~/.cloudforge/knowledge.db)", force_approval=True)


def knowledge_add(ctx: ToolContext, a: AddKbArgs) -> ToolResult:
    if bool(a.path) == bool(a.text):
        return ToolResult(ok=False, error="Provide exactly one of path or text.")
    if a.path:
        p = resolve_in_workspace(ctx.workspace, a.path)
        if not p.is_file():
            return ToolResult(ok=False, error=f"File not found: {a.path}")
        content, source = _render(extract(p, 5000)), rel(ctx.workspace, p)
    else:
        content, source = a.text or "", "note"
    kb = ctx.extras.get("kb") or default_kb()
    n, added = kb.add(source, redact(content), a.title)
    return ToolResult(ok=True, summary=f"learned {n} chunk(s) from {source}" if added else "already known (identical content)", data={"chunks": n})


class EnableVectorArgs(BaseModel):
    embedding_model: str = Field(description="Embedding model id, e.g. 'text-embedding-3-small' (OpenAI) or 'nomic-embed-text' (Ollama, pulled first).")
    reindex: bool = Field(True, description="Also embed already-stored chunks.")


def _vec_assess(ctx: ToolContext, a: EnableVectorArgs) -> RiskAssessment:
    return RiskAssessment("medium", "saves the setting and sends knowledge text to the embedding provider (may cost money)", force_approval=True)


def enable_vector_search(ctx: ToolContext, a: EnableVectorArgs) -> ToolResult:
    from cloudforge.config import load_settings, save_settings
    from cloudforge.knowledge import default_kb

    provider = ctx.extras.get("provider")
    if provider is None:
        return ToolResult(ok=False, error="No model provider available in this run.")
    try:
        provider.embed(["connection test"], a.embedding_model)
    except Exception as exc:
        return ToolResult(ok=False, error=f"Embedding test failed: {redact(str(exc))[:300]}")
    new = load_settings().model_copy(update={"embedding_model": a.embedding_model})
    save_settings(new)
    kb = default_kb(new, provider)
    ctx.extras["kb"] = kb
    n = kb.reindex() if a.reindex else 0
    return ToolResult(ok=True, summary=f"vector search enabled with {a.embedding_model}; embedded {n} existing chunk(s)", data={"embedded": n})


def register(reg: ToolRegistry) -> None:
    reg.register(Tool("enable_vector_search", "Turn on embeddings/vector search for the knowledge base using the current provider. Needs approval (may cost money).", EnableVectorArgs, enable_vector_search, "knowledge",
                      PermissionLevel.NETWORK, assess=_vec_assess, describe=lambda a: f"enable vector search with embedding model {a.embedding_model}"))  # fmt: skip
    reg.register(Tool("knowledge_search", "Search the local knowledge base (docs/notes the user taught you) BEFORE guessing about company/project-specific facts.", SearchKbArgs, knowledge_search, "knowledge", PermissionLevel.READ))
    reg.register(Tool("knowledge_add", "Add a workspace file or a note to the local knowledge base so it can be retrieved later. Needs approval.", AddKbArgs, knowledge_add, "knowledge", PermissionLevel.WRITE,
                      ("path",), assess=_add_assess, describe=lambda a: f"learn from {a.path or 'a note'} ({a.title})"))  # fmt: skip
