from cloudforge.agent.context import build_context, project_instructions
from cloudforge.config import Settings
from cloudforge.memory import MemoryStore
from cloudforge.tools.undo import UndoStore


def test_free_tier_providers_registered(monkeypatch):
    from cloudforge.providers import PROVIDER_INFO, build_provider

    for name in ("groq", "sambanova", "nvidia", "gemini", "openrouter"):
        assert build_provider(name, "k", Settings())._base_url.startswith("https://")
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    try:
        build_provider("cloudflare", "k", Settings())
        raise AssertionError("expected ProviderError")
    except Exception as exc:
        assert "account id" in str(exc)
    p = build_provider("cloudflare", "k", Settings(base_url="https://api.cloudflare.com/client/v4/accounts/abc/ai/v1"))
    assert "/accounts/abc/" in p._base_url
    assert PROVIDER_INFO["groq"]["env"] == "GROQ_API_KEY"


def test_memory_add_dedupe_forget(tmp_path):
    m = MemoryStore()
    m.add("prefer pytest", str(tmp_path), "workspace")
    m.add("prefer pytest", str(tmp_path), "workspace")
    items = m.list(str(tmp_path))
    assert len(items) == 1
    assert "prefer pytest" in m.block(str(tmp_path))
    m.forget(items[0]["id"] if isinstance(items[0], dict) else items[0].id)
    assert not m.list(str(tmp_path))


def test_project_instructions_in_context(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Use tabs.")
    assert "Use tabs" in project_instructions(tmp_path)
    assert "Use tabs" in build_context(tmp_path, Settings(), MemoryStore())


def test_undo_restores_and_removes(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("old")
    u = UndoStore(tmp_path, root=tmp_path / "_undo")
    u.record("edit_file", [f])
    f.write_text("new")
    new = tmp_path / "b.txt"
    u.record("write_file", [new])
    new.write_text("x")
    u.undo_last()
    assert not new.exists()
    u.undo_last()
    assert f.read_text() == "old"
    assert u.undo_last() is None
