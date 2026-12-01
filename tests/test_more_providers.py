from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

from cloudforge.config.settings import Settings
from cloudforge.providers import ProviderError, ToolSpec, build_provider
from cloudforge.providers.anthropic_provider import AnthropicProvider, to_anthropic_messages
from cloudforge.providers.compat_provider import OpenAICompatibleProvider, to_chat_messages

HISTORY = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "name": "list_files", "arguments": '{"path": "."}'},
        {"id": "c2", "name": "read_file", "arguments": "{bad json"},
    ]},
    {"role": "tool", "tool_call_id": "c1", "name": "list_files", "content": "ok1"},
    {"role": "tool", "tool_call_id": "c2", "name": "read_file", "content": "ok2"},
]  # fmt: skip
TOOLS = [ToolSpec("list_files", "list", {"type": "object", "properties": {}})]


def test_anthropic_message_conversion_groups_tool_results():
    system, msgs = to_anthropic_messages(HISTORY)
    assert system == "sys"
    assert msgs[1]["content"][0] == {"type": "tool_use", "id": "c1", "name": "list_files", "input": {"path": "."}}
    assert msgs[1]["content"][1]["input"] == {}  # malformed arguments never crash conversion
    assert msgs[2]["role"] == "user" and [b["tool_use_id"] for b in msgs[2]["content"]] == ["c1", "c2"]


def test_anthropic_generate_parses_tool_use_and_usage():
    sent = {}

    def transport(method, url, headers, body):
        sent.update(method=method, url=url, headers=headers, body=body)
        return {"content": [{"type": "text", "text": "thinking"}, {"type": "tool_use", "id": "t1", "name": "list_files", "input": {"path": "."}}],
                "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 3}}  # fmt: skip

    p = AnthropicProvider("sk-ant-test-key-123", transport=transport)
    r = p.generate(HISTORY, TOOLS, "claude-x", {"temperature": 0.2, "reasoning_effort": "high"})
    assert sent["url"].endswith("/messages") and sent["headers"]["x-api-key"] == "sk-ant-test-key-123"
    assert sent["body"]["tools"][0]["input_schema"] == TOOLS[0].parameters and sent["body"]["temperature"] == 0.2
    assert r.text == "thinking" and r.tool_calls[0].name == "list_files" and json.loads(r.tool_calls[0].raw_arguments) == {"path": "."}
    assert (r.usage.total_tokens, r.usage.cached_tokens, r.usage.reported) == (15, 3, True)
    assert any("reasoning_effort" in w for w in r.warnings)


def test_anthropic_lists_models_dynamically():
    p = AnthropicProvider("k" * 12, transport=lambda *a: {"data": [{"id": "claude-a"}, {"id": "claude-b"}]})
    assert [m.id for m in p.list_models()] == ["claude-a", "claude-b"]
    assert all(m.source == "discovered" for m in p.list_models())


def test_compat_message_conversion_and_parse():
    msgs = to_chat_messages(HISTORY)
    assert msgs[2]["tool_calls"][0]["function"]["name"] == "list_files" and msgs[3]["tool_call_id"] == "c1"
    resp = NS(
        choices=[NS(message=NS(content="", tool_calls=[NS(id="x", function=NS(name="list_files", arguments="{}"))]))],
        usage=NS(prompt_tokens=7, completion_tokens=2, total_tokens=9, prompt_tokens_details=NS(cached_tokens=1)),
    )
    out = OpenAICompatibleProvider._parse(resp)
    assert out.tool_calls[0].id == "x" and out.usage.total_tokens == 9 and out.usage.cached_tokens == 1


def test_compat_retries_without_optional_params_on_400():
    calls = []

    class Err(Exception):
        status_code = 400

    def create(**kw):
        calls.append(kw)
        if "temperature" in kw:
            raise Err("temperature unsupported")
        return NS(choices=[NS(message=NS(content="done", tool_calls=None))], usage=None)

    client = NS(chat=NS(completions=NS(create=create)), models=NS(list=lambda: NS(data=[NS(id="m2"), NS(id="m1")])))
    p = OpenAICompatibleProvider("kimi", "k" * 12, "http://x/v1", client=client)
    r = p.generate(HISTORY, TOOLS, "m1", {"temperature": 0.5})
    assert r.text == "done" and len(calls) == 2 and any("retried" in w for w in r.warnings)
    assert [m.id for m in p.list_models()] == ["m1", "m2"]


def test_build_provider_presets_and_custom_requires_url():
    assert build_provider("kimi", "key-12345678", Settings()).name == "kimi"
    assert build_provider("ollama", None, Settings()).name == "ollama"
    assert build_provider("anthropic", "sk-ant-12345678", Settings()).name == "anthropic"
    with pytest.raises(ProviderError):
        build_provider("openai-compatible", "k" * 12, Settings())
    assert build_provider("openai-compatible", "k" * 12, Settings(base_url="http://h/v1")).name == "openai-compatible"
