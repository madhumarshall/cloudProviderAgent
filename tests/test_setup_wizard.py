from __future__ import annotations

from cloudforge.config import credentials
from cloudforge.config.settings import Mode, Settings, config_path, load_settings
from cloudforge.providers import ModelProvider
from cloudforge.providers.base import ProviderError
from cloudforge.setup_wizard import run_setup
from conftest import FakeProvider

KEY = "sk-wizard-0123456789abcdefghij"


class Scripted:
    """Scripted Prompter: answers are consumed in order per call type."""

    def __init__(self, choices=(), secrets=(), confirms=(), texts=()):
        self.c, self.s, self.cf, self.t = list(choices), list(secrets), list(confirms), list(texts)
        self.said: list[str] = []
        self.asked_secret = 0

    def say(self, m):
        self.said.append(m)

    def choose(self, message, options, default):
        v = self.c.pop(0)
        assert v in dict(options), f"{v} not offered in {message}"
        return v

    def secret(self, message):
        self.asked_secret += 1
        return self.s.pop(0)

    def confirm(self, message, default=False):
        return self.cf.pop(0)

    def text(self, message, default=""):
        return self.t.pop(0) if self.t else default


def factory_with(provider: ModelProvider | None = None):
    return lambda name, key, s: provider or FakeProviderWithCurated()


class FakeProviderWithCurated(FakeProvider):
    def curated_models(self):
        from cloudforge.providers.base import ModelInfo

        return [ModelInfo("fake-model", "curated"), ModelInfo("fake-2", "curated")]


def test_offline_setup_without_credentials():
    io = Scripted(choices=["openai", "skip", "fake-2", "plan"])
    res = run_setup(io, Settings(), provider_factory=factory_with())
    s = load_settings()
    assert s.model == "fake-2" and s.mode == Mode.PLAN and s.setup_complete
    assert "offline" in res.credential_status
    assert any("no credentials" in m for m in io.said)
    assert io.asked_secret == 0


def test_all_listed_providers_are_registered_and_have_env_vars():
    from cloudforge.providers import PROVIDER_INFO, PROVIDERS

    assert set(PROVIDER_INFO) == set(PROVIDERS) and {"openai", "anthropic", "kimi", "ollama"} <= set(PROVIDERS)
    assert all(credentials.env_var_for(p) == PROVIDER_INFO[p]["env"] for p in PROVIDER_INFO)


def test_envfile_requires_confirmation_and_warns(monkeypatch):
    monkeypatch.setattr(credentials, "keyring_available", lambda: False)
    io = Scripted(choices=["openai", "envfile", "fake-model", "ask"], secrets=[KEY], confirms=[True, False])
    res = run_setup(io, Settings(), provider_factory=factory_with())
    assert any("PLAINTEXT" in m for m in io.said)
    assert "plaintext file" in res.credential_status
    assert credentials.user_env_path().read_text().strip() == f"OPENAI_API_KEY={KEY}"
    assert KEY not in config_path().read_text()
    assert all(KEY not in m for m in io.said)


def test_declining_plaintext_storage_saves_nothing(monkeypatch):
    monkeypatch.setattr(credentials, "keyring_available", lambda: False)
    io = Scripted(choices=["openai", "envfile", "fake-model", "ask"], confirms=[False])
    run_setup(io, Settings(), provider_factory=factory_with())
    assert not credentials.user_env_path().exists() and io.asked_secret == 0


def test_userenv_option_persists_key_without_leaking(monkeypatch):
    saved = {}
    monkeypatch.setattr(credentials, "user_env_supported", lambda: True)
    monkeypatch.setattr(credentials, "store_key_user_env", lambda p, k: saved.update({p: k}))
    monkeypatch.setattr(credentials, "keyring_available", lambda: False)
    io = Scripted(choices=["openai", "userenv", "fake-model", "ask"], secrets=[KEY], confirms=[False])
    res = run_setup(io, Settings(), provider_factory=factory_with())
    assert saved == {"openai": KEY} and "user environment variable" in res.credential_status
    assert KEY not in config_path().read_text() and all(KEY not in m for m in io.said)


def test_bad_key_format_not_saved(monkeypatch):
    monkeypatch.setattr(credentials, "keyring_available", lambda: False)
    io = Scripted(choices=["openai", "envfile", "fake-model", "ask"], secrets=["bad"], confirms=[True])
    run_setup(io, Settings(), provider_factory=factory_with())
    assert not credentials.user_env_path().exists()
    assert any("format check failed" in m for m in io.said)


class DiscoveringProvider(FakeProviderWithCurated):
    def list_models(self):
        from cloudforge.providers.base import ModelInfo

        return [ModelInfo("live-a", "discovered"), ModelInfo("live-b", "discovered")]


def test_models_are_discovered_live_after_key_without_asking(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    # existing key: don't replace (False). No connection-test confirmation is requested any more.
    io = Scripted(choices=["openai", "live-b", "ask"], confirms=[False])
    res = run_setup(io, Settings(), provider_factory=factory_with(DiscoveringProvider()))
    assert res.connection_tested and load_settings().model == "live-b"
    assert any("discovered live" in m for m in io.said)


def test_discovery_failure_falls_back_to_curated_and_is_reported(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)

    class P(FakeProviderWithCurated):
        def list_models(self):
            raise ProviderError("nope", "auth")

    io = Scripted(choices=["openai", "fake-model", "ask"], confirms=[False])
    res = run_setup(io, Settings(), provider_factory=factory_with(P()))
    assert not res.connection_tested and load_settings().setup_complete
    assert any("Could not fetch models" in m for m in io.said) and any("curated" in m for m in io.said)


def test_provider_choice_resets_model_and_uses_that_providers_key(monkeypatch):
    monkeypatch.setenv("MOONSHOT_API_KEY", "moonshot-test-key-123")
    seen = {}

    def factory(name, key, s):
        seen["args"] = (name, key)
        return DiscoveringProvider()

    io = Scripted(choices=["kimi", "live-a", "ask"], confirms=[False])
    run_setup(io, Settings(model="gpt-5"), provider_factory=factory)
    assert seen["args"] == ("kimi", "moonshot-test-key-123") and load_settings().provider == "kimi"


def test_keyless_local_provider_skips_key_prompt():
    io = Scripted(choices=["ollama", "live-a", "ask"])
    res = run_setup(io, Settings(), provider_factory=factory_with(DiscoveringProvider()))
    assert io.asked_secret == 0 and res.credential_status == "not required" and res.connection_tested


def test_ollama_down_tells_user_to_run_serve_separately_then_retries():
    class P(DiscoveringProvider):
        calls = 0

        def list_models(self):
            P.calls += 1
            if P.calls == 1:
                raise ProviderError("Connection error", "network")
            return super().list_models()

    io = Scripted(choices=["ollama", "live-a", "ask"], confirms=[True])
    res = run_setup(io, Settings(), provider_factory=factory_with(P()))
    assert res.connection_tested and load_settings().model == "live-a"
    assert any("ollama serve" in m and "SEPARATE" in m for m in io.said)
    assert not any("no credentials" in m for m in io.said)


def test_ollama_stop_leaves_foreign_server_alone(monkeypatch):
    from cloudforge import ollama_ctl

    monkeypatch.setattr(ollama_ctl, "is_running", lambda url=ollama_ctl.DEFAULT_URL, timeout=2.0: True)
    ok, msg = ollama_ctl.stop()
    assert not ok and "not started by CloudForge" in msg


def test_gitbash_workspace_path_is_converted_and_missing_dir_rejected(tmp_path):
    from cloudforge.config.settings import normalize_user_path

    assert normalize_user_path("/c/Agents/x") == ("C:\\Agents\\x" if __import__("os").name == "nt" else "/c/Agents/x")
    io = Scripted(choices=["ollama", "live-a", "ask"], texts=["", "", str(tmp_path / "missing"), str(tmp_path)])
    run_setup(io, Settings(), provider_factory=factory_with(DiscoveringProvider()))
    assert load_settings().workspace == str(tmp_path.resolve())
    assert any("not an existing folder" in m for m in io.said)


def test_custom_endpoint_asks_for_base_url(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "custom-key-12345")
    io = Scripted(choices=["openai-compatible", "live-a", "ask"], confirms=[False], texts=["https://llm.example/v1"])
    run_setup(io, Settings(), provider_factory=factory_with(DiscoveringProvider()))
    assert load_settings().base_url == "https://llm.example/v1"
