from __future__ import annotations

from typer.testing import CliRunner

from cloudforge import __version__
from cloudforge.cli import app
from cloudforge.config.settings import load_settings

runner = CliRunner()


def test_help_lists_all_command_groups():
    r = runner.invoke(app, ["--help"])
    assert r.exit_code == 0
    for word in ("setup", "run", "doctor", "models", "sessions", "skills", "tools", "hooks", "config", "chat"):
        assert word in r.output


def test_version():
    assert __version__ in runner.invoke(app, ["--version"]).output
    assert __version__ in runner.invoke(app, ["version"]).output


def test_smoke_offline_without_credentials(ws):
    """Everything below must work with no API key and no network."""
    r = runner.invoke(app, ["doctor", "--workspace", str(ws)])
    assert r.exit_code == 0 and "credentials" in r.output
    assert runner.invoke(app, ["tools", "list"]).exit_code == 0
    r = runner.invoke(app, ["tools", "inspect", "read_file"])
    assert r.exit_code == 0 and "path" in r.output
    assert runner.invoke(app, ["tools", "inspect", "nope"]).exit_code == 1
    r = runner.invoke(app, ["skills", "list", "-w", str(ws)])
    assert "cloud-security-audit" in r.output
    assert runner.invoke(app, ["skills", "validate", "-w", str(ws)]).exit_code == 0
    assert "audit-log" in runner.invoke(app, ["hooks", "list", "-w", str(ws)]).output
    assert runner.invoke(app, ["hooks", "validate", "-w", str(ws)]).exit_code == 0
    assert runner.invoke(app, ["sessions", "list"]).exit_code == 0
    assert "CURATED" in runner.invoke(app, ["models", "list"]).output
    assert runner.invoke(app, ["config"]).exit_code == 0


def test_run_without_credentials_fails_cleanly(ws):
    r = runner.invoke(app, ["run", "hello", "-w", str(ws)])
    assert r.exit_code == 2 and "no API key" in r.output


def test_config_set_and_validation_and_no_secret_output(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-cli-0123456789abcdefghij")
    assert runner.invoke(app, ["config", "set", "max_iterations", "7"]).exit_code == 0
    assert load_settings().max_iterations == 7
    assert runner.invoke(app, ["config", "set", "max_iterations", "0"]).exit_code == 2
    assert runner.invoke(app, ["config", "set", "bogus", "1"]).exit_code == 2
    out = runner.invoke(app, ["config"]).output
    assert "sk-cli-0123456789abcdefghij" not in out and "environment variable" in out


def test_models_set_and_show():
    assert runner.invoke(app, ["models", "set", "my-model"]).exit_code == 0
    assert load_settings().model == "my-model"
    out = runner.invoke(app, ["models", "show"]).output
    assert "temperature" in out and "streaming" in out
    assert runner.invoke(app, ["models", "set", "x", "--provider", "nonexistent"]).exit_code == 2


def test_skills_create_enable_disable(ws):
    assert runner.invoke(app, ["skills", "create", "demo-skill", "--scope", "project", "-w", str(ws)]).exit_code == 0
    assert (ws / ".cloudforge" / "skills" / "demo-skill" / "SKILL.md").exists()
    assert runner.invoke(app, ["skills", "disable", "demo-skill", "-w", str(ws)]).exit_code == 0
    assert load_settings().disabled_skills == ["demo-skill"]
    assert runner.invoke(app, ["skills", "enable", "demo-skill", "-w", str(ws)]).exit_code == 0
    assert load_settings().disabled_skills == []
    assert runner.invoke(app, ["skills", "disable", "ghost", "-w", str(ws)]).exit_code == 1


def test_end_to_end_run_with_mock_provider(ws, monkeypatch):
    """CLI `run` driven by a mock provider: the full path without any API."""
    from conftest import FakeProvider, text_resp, tool_call_resp

    monkeypatch.setenv("OPENAI_API_KEY", "sk-cli-0123456789abcdefghij")
    monkeypatch.setattr("cloudforge.runtime.build_provider", lambda n, k, s: FakeProvider([tool_call_resp("list_files", {}), text_resp("All good.")]))
    (ws / "hello.txt").write_text("x")
    runner.invoke(app, ["models", "set", "fake-model"])
    runner.invoke(app, ["config", "set", "setup_complete", "true"])
    r = runner.invoke(app, ["run", "list the files", "-w", str(ws), "--mode", "plan"])
    assert r.exit_code == 0, r.output
    assert "All good." in r.output and "PLAN mode" in r.output and "Run summary" in r.output
    r = runner.invoke(app, ["sessions", "list"])
    assert "list the files" in r.output
