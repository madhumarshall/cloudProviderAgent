from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from cloudforge.config import credentials
from cloudforge.config.settings import ConfigError, Mode, Settings, config_path, load_settings, save_settings
from cloudforge.logging.redaction import REDACTED, redact, register_secret
from cloudforge.providers import PLANNED_PROVIDERS, ProviderError, build_provider
from cloudforge.providers.base import ToolCall, ToolSpec
from cloudforge.providers.openai_provider import OpenAIProvider, to_responses_input

FAKE_KEY = "sk-test-0123456789abcdefghij"


# ---- settings & credentials --------------------------------------------------
def test_settings_roundtrip_and_no_secrets():
    s = Settings(model="m1", mode=Mode.PLAN)
    save_settings(s)
    assert load_settings().model == "m1"
    text = config_path().read_text()
    assert "api_key" not in text.lower() and "sk-" not in text


def test_invalid_config_gives_helpful_error():
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text("{not json")
    with pytest.raises(ConfigError, match="cloudforge setup"):
        load_settings()


def test_key_format_validation():
    assert credentials.validate_key_format("openai", FAKE_KEY) is None
    assert credentials.validate_key_format("openai", "abc") is not None
    assert credentials.validate_key_format("openai", "sk-has space 123456789012345") is not None


def test_credential_lookup_order(monkeypatch, tmp_path):
    assert credentials.resolve_api_key("openai", tmp_path)[0] is None
    (tmp_path / ".env").write_text(f"OPENAI_API_KEY={FAKE_KEY}\n")
    key, src = credentials.resolve_api_key("openai", tmp_path)
    assert key == FAKE_KEY and "project .env" in src
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env-000000000000000")
    key, src = credentials.resolve_api_key("openai", tmp_path)
    assert key.startswith("sk-from-env") and "environment" in src


def test_store_key_env_file_and_redaction():
    path = credentials.store_key_env_file("openai", FAKE_KEY)
    assert FAKE_KEY in path.read_text()
    assert FAKE_KEY not in redact(f"leaked {FAKE_KEY} here")  # registered on store


def test_redaction_patterns():
    assert "sk-abcdefghijklmnopqrstuv" not in redact("key sk-abcdefghijklmnopqrstuv end")
    assert REDACTED in redact('password: "hunter2hunter2"')
    assert REDACTED in redact("Authorization: Bearer abcdefghijklmnop12345")
    assert redact("nothing secret here") == "nothing secret here"
    register_secret("my-custom-secret-value")
    assert "my-custom-secret-value" not in redact("x my-custom-secret-value y")


# ---- providers ---------------------------------------------------------------
class FakeResponses:
    def __init__(self, resp=None, fail_first=None):
        self.resp, self.fail_first, self.calls = resp, fail_first, []

    def create(self, **kw):
        self.calls.append(kw)
        if self.fail_first and len(self.calls) == 1:
            raise self.fail_first
        return self.resp


def _client(resp=None, fail_first=None):
    c = SimpleNamespace(responses=FakeResponses(resp, fail_first))
    c.models = SimpleNamespace(list=lambda: SimpleNamespace(data=[SimpleNamespace(id=i) for i in ["gpt-5", "text-embedding-3", "whisper-1", "gpt-4o"]]))
    return c


def _resp():
    return SimpleNamespace(
        output=[
            SimpleNamespace(type="message", content=[SimpleNamespace(type="output_text", text="hi")]),
            SimpleNamespace(type="function_call", call_id="call_1", name="read_file", arguments='{"path": "a"}'),
        ],
        usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15, input_tokens_details=SimpleNamespace(cached_tokens=4)),
    )


def test_openai_input_conversion():
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "t", "arguments": "{}"}]},
        {"role": "tool", "tool_call_id": "c1", "name": "t", "content": "{}"},
    ]
    instr, items = to_responses_input(msgs)
    assert instr == "sys"
    assert [i.get("type", i.get("role")) for i in items] == ["user", "function_call", "function_call_output"]


def test_openai_generate_parses_text_calls_usage():
    client = _client(_resp())
    p = OpenAIProvider("k", client=client)
    out = p.generate([{"role": "user", "content": "x"}], [ToolSpec("read_file", "d", {"type": "object"})], "gpt-4o")
    assert out.text == "hi" and out.tool_calls[0].name == "read_file"
    assert out.usage.total_tokens == 15 and out.usage.cached_tokens == 4 and out.usage.reported
    kw = client.responses.calls[0]
    assert kw["store"] is False and kw["tools"][0]["name"] == "read_file"


def test_openai_unsupported_params_are_dropped_and_disclosed():
    client = _client(_resp())
    out = OpenAIProvider("k", client=client).generate([{"role": "user", "content": "x"}], [], "gpt-5", {"temperature": 0.2, "reasoning_effort": "low"})
    kw = client.responses.calls[0]
    assert "temperature" not in kw and kw["reasoning"] == {"effort": "low"}
    assert any("temperature" in w for w in out.warnings)


def test_openai_retries_without_optional_params_on_400():
    err = Exception("Unsupported parameter: reasoning")
    err.status_code = 400
    client = _client(_resp(), fail_first=err)
    out = OpenAIProvider("k", client=client).generate([{"role": "user", "content": "x"}], [], "gpt-5", {"reasoning_effort": "low"})
    assert len(client.responses.calls) == 2 and "reasoning" not in client.responses.calls[1]
    assert any("retried without" in w for w in out.warnings)


def test_openai_error_mapping_redacts():
    err = Exception(f"bad key {FAKE_KEY}")
    err.status_code = 401
    p = OpenAIProvider("k", client=_client(fail_first=err))
    with pytest.raises(ProviderError) as ei:
        p.generate([{"role": "user", "content": "x"}], [], "gpt-4o")
    assert ei.value.kind == "auth" and FAKE_KEY not in str(ei.value)


def test_model_discovery_filters_and_curated_labelled():
    p = OpenAIProvider("k", client=_client())
    assert [m.id for m in p.list_models()] == ["gpt-4o", "gpt-5"]
    assert all(m.source == "curated" for m in p.curated_models())


def test_capabilities_heuristic():
    p = OpenAIProvider("k", client=_client())
    assert p.capabilities("gpt-4o").temperature and not p.capabilities("gpt-4o").reasoning_effort
    assert p.capabilities("o3").reasoning_effort and not p.capabilities("o3").temperature


def test_planned_providers_not_usable():
    for name in PLANNED_PROVIDERS:
        with pytest.raises(ProviderError, match="not implemented"):
            build_provider(name, None, Settings())


def test_malformed_tool_arguments_do_not_raise():
    assert ToolCall("1", "t", "{bad").parse_arguments()[1]
    assert ToolCall("1", "t", "[1]").parse_arguments()[1]
    assert ToolCall("1", "t", '{"a": 1}').parse_arguments() == ({"a": 1}, None)
    assert json.loads("{}") == {}
