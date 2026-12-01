"""Local knowledge base (RAG): ingest documents, retrieve relevant chunks. No model training is involved.

* Keyword retrieval: SQLite FTS5 / BM25 - stdlib only, free, offline (default).
* Optional vector retrieval: pass an ``Embedder`` (text -> vector). Vectors are stored in SQLite and ranked by cosine
  similarity, then fused with BM25 (reciprocal rank fusion). No embedder is wired by default because embedding calls cost money.
Swapping the store for a real vector DB (Chroma, Qdrant, pgvector) means implementing the same four methods.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

Embedder = Callable[[list[str]], list[list[float]]]
CHUNK_CHARS = 1200
OVERLAP = 150


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP) -> list[str]:
    """Split on paragraph boundaries into ~size-char chunks with a small overlap."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        while len(p) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:size])
            p = p[size - overlap :]
        if len(cur) + len(p) + 2 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n\n" + p if overlap else p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def _fts_query(q: str) -> str:
    words = re.findall(r"[A-Za-z0-9_]{2,}", q)
    return " OR ".join(f'"{w}"' for w in words[:12])


def _cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=False)) / (na * nb) if na and nb else 0.0


class KnowledgeBase:
    def __init__(self, path: Path, embedder: Embedder | None = None, embed_model: str = "") -> None:
        self.path = path
        self.embedder = embedder
        self.embed_model = embed_model if embedder else ""
        self.warning = ""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY, source TEXT, title TEXT, sha TEXT UNIQUE, added REAL);"
            "CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, doc_id INTEGER, idx INTEGER, text TEXT, vec TEXT, model TEXT);"
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text);"
        )
        if "model" not in {r[1] for r in self.db.execute("PRAGMA table_info(chunks)")}:
            self.db.execute("ALTER TABLE chunks ADD COLUMN model TEXT")

    def _embed_all(self, texts: list[str]) -> list[list[float]]:
        assert self.embedder is not None
        out: list[list[float]] = []
        for i in range(0, len(texts), 64):
            out.extend(self.embedder(texts[i : i + 64]))
        return out

    def add(self, source: str, text: str, title: str = "") -> tuple[int, bool]:
        """Store a document. Returns (chunk_count, added); identical content is skipped (idempotent)."""
        sha = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
        if self.db.execute("SELECT 1 FROM docs WHERE sha=?", (sha,)).fetchone():
            return 0, False
        chunks = chunk_text(text)
        vecs = self._embed_all(chunks) if self.embedder and chunks else [None] * len(chunks)
        cur = self.db.execute("INSERT INTO docs(source,title,sha,added) VALUES(?,?,?,?)", (source, title or source, sha, time.time()))
        for i, (c, v) in enumerate(zip(chunks, vecs, strict=True)):
            r = self.db.execute("INSERT INTO chunks(doc_id,idx,text,vec,model) VALUES(?,?,?,?,?)",
                                (cur.lastrowid, i, c, json.dumps(v) if v else None, self.embed_model if v else None))  # fmt: skip
            self.db.execute("INSERT INTO chunks_fts(rowid,text) VALUES(?,?)", (r.lastrowid, c))
        self.db.commit()
        return len(chunks), True

    def reindex(self) -> int:
        """Embed every chunk that has no vector for the current embedding model (e.g. after enabling embeddings)."""
        if not self.embedder:
            return 0
        rows = self.db.execute("SELECT id, text FROM chunks WHERE vec IS NULL OR model IS NOT ?", (self.embed_model,)).fetchall()
        vecs = self._embed_all([t for _, t in rows]) if rows else []
        for (cid, _), v in zip(rows, vecs, strict=True):
            self.db.execute("UPDATE chunks SET vec=?, model=? WHERE id=?", (json.dumps(v), self.embed_model, cid))
        self.db.commit()
        return len(rows)

    def _bm25(self, query: str, k: int) -> list[int]:
        fq = _fts_query(query)
        if not fq:
            return []
        rows = self.db.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?", (fq, k)).fetchall()
        return [r[0] for r in rows]

    def _vector(self, query: str, k: int) -> list[int]:
        if not self.embedder:
            return []
        try:
            qv = self.embedder([query])[0]
        except Exception as exc:  # degrade to keyword search, but say so
            self.warning = f"vector search unavailable, used keyword search only: {type(exc).__name__}"
            return []
        rows = self.db.execute("SELECT id, vec FROM chunks WHERE vec IS NOT NULL AND model IS ?", (self.embed_model,))
        scored = [(_cosine(qv, json.loads(v)), i) for i, v in rows]
        return [i for _, i in sorted(scored, reverse=True)[:k]]

    def search(self, query: str, k: int = 4) -> list[dict]:
        """Hybrid retrieval: BM25 (+ vectors when an embedder is configured) fused by reciprocal rank."""
        score: dict[int, float] = {}
        for ranking in (self._bm25(query, k * 3), self._vector(query, k * 3)):
            for rank, cid in enumerate(ranking):
                score[cid] = score.get(cid, 0.0) + 1.0 / (60 + rank)
        out = []
        for cid, s in sorted(score.items(), key=lambda t: -t[1])[:k]:
            text, title, source = self.db.execute(
                "SELECT c.text, d.title, d.source FROM chunks c JOIN docs d ON d.id=c.doc_id WHERE c.id=?", (cid,)).fetchone()
            out.append({"title": title, "source": source, "score": round(s, 4), "text": text})
        return out

    def list_docs(self) -> list[dict]:
        rows = self.db.execute("SELECT d.id, d.title, d.source, COUNT(c.id) FROM docs d LEFT JOIN chunks c ON c.doc_id=d.id GROUP BY d.id ORDER BY d.id").fetchall()
        return [{"id": r[0], "title": r[1], "source": r[2], "chunks": r[3]} for r in rows]

    def remove(self, doc_id: int) -> bool:
        ids = [r[0] for r in self.db.execute("SELECT id FROM chunks WHERE doc_id=?", (doc_id,))]
        for i in ids:
            self.db.execute("DELETE FROM chunks_fts WHERE rowid=?", (i,))
        self.db.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
        n = self.db.execute("DELETE FROM docs WHERE id=?", (doc_id,)).rowcount
        self.db.commit()
        return bool(n)

    def close(self) -> None:
        self.db.close()


def ingest_path(kb: KnowledgeBase, path: Path) -> tuple[int, int, list[str]]:
    """Learn one file or every text/doc file under a folder. Returns (chunks_added, files_seen, skipped_messages)."""
    from cloudforge.tools.document_tools import _render, extract
    from cloudforge.tools.workspace import SKIP_DIRS, is_sensitive

    exts = {".md", ".txt", ".rst", ".pdf", ".docx", ".xlsx", ".csv", ".json", ".yaml", ".yml", ".java", ".py", ".js", ".ts", ".sql", ".xml", ".properties"}
    files = [path] if path.is_file() else [f for f in sorted(path.rglob("*")) if f.is_file() and f.suffix.lower() in exts and not set(f.parts) & SKIP_DIRS]
    total, skipped = 0, []
    for f in files:
        if is_sensitive(f):
            skipped.append(f"{f} (looks sensitive)")
            continue
        try:
            n, _ = kb.add(str(f), _render(extract(f, 5000)), f.name)
        except Exception as exc:
            skipped.append(f"{f.name}: {exc}")
            continue
        total += n
    return total, len(files), skipped


def default_kb(settings: object | None = None, provider: object | None = None) -> KnowledgeBase:
    """Open the user's knowledge base; vector search is on only if ``embedding_model`` is set and the provider can embed."""
    from cloudforge.config.settings import home_dir

    model = getattr(settings, "embedding_model", None)
    if model and provider is not None and hasattr(provider, "embed"):
        return KnowledgeBase(home_dir() / "knowledge.db", lambda texts: provider.embed(texts, model), model)  # type: ignore[attr-defined]
    return KnowledgeBase(home_dir() / "knowledge.db")
