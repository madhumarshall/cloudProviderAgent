"""Image support: encoding, converters, no-vision fallback, skill selection."""

from __future__ import annotations

import base64

import pytest

from cloudforge.providers.anthropic_provider import to_anthropic_messages
from cloudforge.providers.compat_provider import to_chat_messages
from cloudforge.providers.images import MAX_IMAGE_BYTES, load_image, model_supports_vision, user_parts
from cloudforge.providers.openai_provider import to_responses_input

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iYhZ5QAAAABJRU5ErkJggg==")


@pytest.fixture
def shot(tmp_path):
    p = tmp_path / "err.png"
    p.write_bytes(PNG)
    return str(p)


def _msgs(shot):
    return [
        {"role": "user", "content": "first", "images": [shot]},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "second", "images": [shot]},
    ]


def test_load_image_validation(tmp_path):
    good = tmp_path / "x.png"
    good.write_bytes(PNG)
    mime, b64 = load_image(good)
    assert mime == "image/png" and base64.b64decode(b64) == PNG
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(ValueError):
        load_image(tmp_path / "a.txt")
    with pytest.raises(ValueError):
        load_image(tmp_path / "missing.png")
    big = tmp_path / "big.png"
    big.write_bytes(b"0" * (MAX_IMAGE_BYTES + 1))
    with pytest.raises(ValueError):
        load_image(big)


def test_only_latest_image_message_is_sent(shot):
    text, imgs, _ = user_parts(_msgs(shot), 0)
    assert imgs == [] and "omitted" in text
    assert len(user_parts(_msgs(shot), 2)[1]) == 1


def test_converters_emit_image_blocks(shot):
    _, items = to_responses_input(_msgs(shot))
    assert items[-1]["content"][1]["type"] == "input_image" and isinstance(items[0]["content"], str)
    chat = to_chat_messages(_msgs(shot))
    assert chat[-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    _, ant = to_anthropic_messages(_msgs(shot))
    assert ant[-1]["content"][0]["source"]["media_type"] == "image/png"


def test_vision_heuristic():
    assert model_supports_vision("gpt-4o-mini") and model_supports_vision("llava:13b")
    assert not model_supports_vision("deepseek-chat") and not model_supports_vision("llama3.1")


def test_error_diagnosis_skill_selected(tmp_path):
    from cloudforge.config.settings import Settings
    from cloudforge.skills import SkillManager

    mgr = SkillManager(tmp_path, Settings(), user_dir=tmp_path / "nouser")
    names = [s.name for s, _ in mgr.select("here is a screenshot of the stacktrace, fix this error")]
    assert "error-diagnosis" in names
