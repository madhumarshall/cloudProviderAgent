from __future__ import annotations

import zipfile

from cloudforge.knowledge import KnowledgeBase
from cloudforge.skills import SkillManager
from cloudforge.tools import ToolRegistry
from cloudforge.tools.base import ToolContext
from cloudforge.tools.document_tools import CompareArgs, ReadDocArgs, compare_files, read_document
from cloudforge.tools.plugin_tools import CreatePluginArgs, PluginArgs, create_python_tool, load_plugins

PLUGIN = '''DESCRIPTION = "double a number"
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
def run(args):
    return {"result": args["n"] * 2}
'''


def test_knowledge_bm25_and_idempotent(tmp_path):
    kb = KnowledgeBase(tmp_path / "k.db")
    assert kb.add("a.md", "The payment service retries failed orders three times.\n\nDeployments use blue-green.", "pay")[1]
    assert kb.add("a.md", "The payment service retries failed orders three times.\n\nDeployments use blue-green.")[1] is False
    hits = kb.search("how many retries for payment orders")
    assert hits and "three times" in hits[0]["text"]
    assert kb.remove(kb.list_docs()[0]["id"]) and kb.search("payment") == []


def test_knowledge_vector_fusion(tmp_path):
    def emb(texts):  # tiny fake embedder: dimension 0 = mentions 'cat'
        return [[1.0 if "cat" in t else 0.0, 1.0] for t in texts]

    kb = KnowledgeBase(tmp_path / "k.db", embedder=emb)
    kb.add("x", "all about cat food")
    kb.add("y", "all about dog toys")
    assert "cat" in kb.search("cat", 1)[0]["text"]


def test_knowledge_reindex_and_model_isolation(tmp_path):
    p = tmp_path / "k.db"
    kb = KnowledgeBase(p)
    kb.add("x", "all about cat food")
    kb.close()
    calls = []

    def emb(texts):
        calls.append(len(texts))
        return [[1.0 if "cat" in t else 0.0, 1.0] for t in texts]

    kb = KnowledgeBase(p, embedder=emb, embed_model="m1")
    assert kb.reindex() == 1 and kb.reindex() == 0
    kb2 = KnowledgeBase(p, embedder=emb, embed_model="m2")  # different model: old vectors must not be compared
    assert kb2._vector("cat", 3) == [] and kb2.reindex() == 1


def test_vector_failure_falls_back_to_keywords(tmp_path):
    def broken(texts):
        raise RuntimeError("offline")

    kb = KnowledgeBase(tmp_path / "k.db")
    kb.add("x", "retry policy is three attempts")
    kb.embedder, kb.embed_model = broken, "m"
    assert "three attempts" in kb.search("retry policy")[0]["text"] and "keyword" in kb.warning


def test_provider_embed():
    from types import SimpleNamespace

    from cloudforge.providers.openai_provider import OpenAIProvider

    client = SimpleNamespace(embeddings=SimpleNamespace(create=lambda model, input: SimpleNamespace(data=[{"embedding": [0.1, 0.2]} for _ in input])))
    assert OpenAIProvider("k", client=client).embed(["a", "b"], "m") == [[0.1, 0.2], [0.1, 0.2]]


def _xlsx(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="S1"/></sheets></workbook>')
        z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>name</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                   '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>42</v></c></row></sheetData></worksheet>')


def test_read_xlsx_and_compare(ws, settings):
    _xlsx(ws / "a.xlsx")
    ctx = ToolContext(ws, settings)
    res = read_document(ctx, ReadDocArgs(path="a.xlsx"))
    assert res.ok and "name\t42" in res.data["content"]
    (ws / "1.txt").write_text("a\nb\n")
    (ws / "2.txt").write_text("a\nc\n")
    d = compare_files(ctx, CompareArgs(path_a="1.txt", path_b="2.txt"))
    assert "-b" in d.data["diff"] and "+c" in d.data["diff"]


def test_plugin_create_load_and_run(ws, settings):
    reg = ToolRegistry()
    ctx = ToolContext(ws, settings, extras={"registry": reg})
    assert create_python_tool(ctx, CreatePluginArgs(name="doubler", purpose="x", code=PLUGIN)).ok
    tool = reg.get("plugin_doubler")
    assert tool and tool.risk(ctx, PluginArgs()).force_approval
    res = tool.run(ctx, PluginArgs(n=21))
    assert res.ok and "42" in res.data["output"]
    assert not create_python_tool(ctx, CreatePluginArgs(name="bad", purpose="x", code="def run(a): pass")).ok  # no DESCRIPTION/SCHEMA
    reg2 = ToolRegistry()
    assert "plugin_doubler" in load_plugins(reg2, ws)


def test_stack_skills_selected(ws, settings):
    mgr = SkillManager(ws, settings, user_dir=ws / "nouser")
    assert "kubernetes" in [s.name for s, _ in mgr.select("pod is in CrashLoopBackOff on kubernetes")]
    assert "docker" in [s.name for s, _ in mgr.select("write a Dockerfile with multi-stage build")]
