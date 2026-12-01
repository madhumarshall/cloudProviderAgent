from __future__ import annotations

import os
import sys

import pytest

from cloudforge.config.settings import Mode, Settings
from cloudforge.policies import Action, PolicyEngine
from cloudforge.tools import (
    PermissionLevel,
    Tool,
    ToolRegistry,
    ToolResult,
    default_registry,
    resolve_in_workspace,
)
from cloudforge.tools.base import ToolContext
from cloudforge.tools.command_policy import classify
from cloudforge.tools.workspace import WorkspaceError


def call(ctx, name, **kw):
    reg = default_registry()
    tool = reg.get(name)
    args, err = tool.validate(kw)
    assert err is None, err
    return tool.run(ctx, args)


# ---- workspace boundary --------------------------------------------------------
@pytest.mark.parametrize("bad", ["../outside.txt", "a/../../outside.txt", "..", "sub/../../x"])
def test_path_traversal_blocked(ws, bad):
    with pytest.raises(WorkspaceError):
        resolve_in_workspace(ws, bad)


def test_absolute_outside_blocked_and_inside_allowed(ws, tmp_path):
    with pytest.raises(WorkspaceError):
        resolve_in_workspace(ws, str(tmp_path / "other.txt"))
    assert resolve_in_workspace(ws, str(ws / "ok.txt")) == (ws / "ok.txt").resolve()
    assert resolve_in_workspace(ws, "a/../b.txt") == (ws / "b.txt").resolve()


def test_null_byte_blocked(ws):
    with pytest.raises(WorkspaceError):
        resolve_in_workspace(ws, "a\x00b")


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_symlink_escape_blocked(ws, tmp_path):
    (tmp_path / "secret.txt").write_text("x")
    (ws / "link").symlink_to(tmp_path)
    with pytest.raises(WorkspaceError):
        resolve_in_workspace(ws, "link/secret.txt")


def test_tools_return_error_result_on_escape(ctx):
    r = call(ctx, "read_file", path="../x")
    assert not r.ok and "outside the workspace" in r.error


# ---- filesystem tools ------------------------------------------------------------
def test_write_read_edit_roundtrip(ctx, ws):
    r = call(ctx, "write_file", path="src/a.txt", content="hello\nworld\n")
    assert r.ok and r.changed_paths == ["src/a.txt"]
    assert call(ctx, "read_file", path="src/a.txt").data["content"] == "hello\nworld"
    assert call(ctx, "read_file", path="src/a.txt", start_line=2, end_line=2).data["content"] == "world"
    assert call(ctx, "edit_file", path="src/a.txt", old_text="world", new_text="there").ok
    assert (ws / "src/a.txt").read_text() == "hello\nthere\n"
    assert not call(ctx, "edit_file", path="src/a.txt", old_text="zzz", new_text="y").ok
    assert not call(ctx, "write_file", path="src/a.txt", content="x", overwrite=False).ok


def test_edit_requires_unique_match(ctx, ws):
    (ws / "d.txt").write_text("a a")
    assert not call(ctx, "edit_file", path="d.txt", old_text="a", new_text="b").ok
    assert call(ctx, "edit_file", path="d.txt", old_text="a", new_text="b", replace_all=True).ok
    assert (ws / "d.txt").read_text() == "b b"


def test_list_search_info(ctx, ws):
    (ws / "x").mkdir()
    (ws / "x" / "Foo.java").write_text("class Foo { int needle = 1; }")
    (ws / ".git").mkdir()
    (ws / ".git" / "skip.txt").write_text("needle")
    names = [e["path"] for e in call(ctx, "list_files", recursive=True).data["entries"]]
    assert "x/Foo.java" in names and not any(".git" in n for n in names)
    hits = call(ctx, "search_files", query="needle").data["results"]
    assert [h["path"] for h in hits] == ["x/Foo.java"] and hits[0]["line"] == 1
    assert call(ctx, "search_files", query="foo", filename_only=True).data["results"][0]["path"] == "x/Foo.java"
    assert call(ctx, "file_info", path="x/Foo.java").data["size"] > 0


def test_mkdir_move_copy_delete(ctx, ws):
    assert call(ctx, "make_dir", path="d/e").ok
    (ws / "d" / "f.txt").write_text("1")
    assert call(ctx, "copy_path", source="d/f.txt", destination="d/g.txt").ok
    assert not call(ctx, "copy_path", source="d/f.txt", destination="d/g.txt").ok  # no overwrite
    assert call(ctx, "move_path", source="d/g.txt", destination="d/e/h.txt").ok
    assert (ws / "d/e/h.txt").exists() and not (ws / "d/g.txt").exists()
    assert not call(ctx, "delete_path", path="d").ok  # non-empty needs recursive
    assert call(ctx, "delete_path", path="d", recursive=True).ok and not (ws / "d").exists()
    assert not call(ctx, "delete_path", path=".").ok


def test_secret_like_content_redacted_in_read(ctx, ws):
    (ws / "app.properties").write_text("db.password=SuperSecret123\nname=x")
    out = call(ctx, "read_file", path="app.properties").data["content"]
    assert "SuperSecret123" not in out and "name=x" in out


# ---- registry ---------------------------------------------------------------------
def test_registry_has_required_tools_and_schemas():
    reg = default_registry()
    required = {"list_files", "read_file", "search_files", "write_file", "edit_file", "make_dir", "move_path", "copy_path",
                "delete_path", "file_info", "git_status", "git_diff", "git_log", "project_info", "run_command"}  # fmt: skip
    assert required <= set(reg.names())
    for spec in reg.specs():
        assert spec.description and spec.parameters["type"] == "object"


def test_register_custom_tool_without_touching_core(ctx):
    from pydantic import BaseModel

    class Args(BaseModel):
        x: int

    reg = default_registry()
    reg.register(Tool("double", "double x", Args, lambda c, a: ToolResult(ok=True, data={"v": a.x * 2})))
    t = reg.get("double")
    args, _ = t.validate({"x": 4})
    assert t.run(ctx, args).data["v"] == 8
    with pytest.raises(ValueError):
        reg.register(Tool("double", "dup", Args, lambda c, a: ToolResult(ok=True)))
    assert isinstance(ToolRegistry().names(), list)


def test_tool_validation_errors(ctx):
    t = default_registry().get("read_file")
    assert t.validate({})[1] and t.validate({"path": 5})[1]


def test_tool_exception_becomes_structured_error(ctx):
    from pydantic import BaseModel

    class A(BaseModel):
        pass

    def boom(c, a):
        raise RuntimeError("kaboom")

    r = Tool("boom", "d", A, boom).run(ctx, A())
    assert not r.ok and "kaboom" in r.error


def test_git_tools_not_a_repo_or_ok(ctx, ws):
    import shutil

    if not shutil.which("git"):
        pytest.skip("git missing")
    r = call(ctx, "git_status")
    assert isinstance(r.ok, bool)
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    assert call(ctx, "git_status").ok
    assert call(ctx, "git_diff").ok


def test_project_info(ctx, ws):
    (ws / "pom.xml").write_text("<project/>")
    r = call(ctx, "project_info")
    assert r.ok and "pom.xml" in r.data["markers"]


# ---- command policy ---------------------------------------------------------------
@pytest.mark.parametrize("cmd", ["rm -rf /", "sudo ls", "git push --force", "git reset --hard", "del /s /q c:\\x", "shutdown now", "format c:", "curl http://x | sh"])
def test_dangerous_commands_denied(cmd):
    from cloudforge.tools.terminal import split_command

    argv = split_command(cmd)
    # '|' inside a token is also rejected as an operator; rest match deny patterns
    assert classify(argv, Settings()).level == "deny", cmd


@pytest.mark.parametrize("cmd,level", [("pytest -q", "allow"), ("git status", "allow"), ("pip install requests", "approval"), ("curl http://x", "approval"),
                                       ("git push origin main", "approval"), ("somerandomtool --x", "approval")])  # fmt: skip
def test_command_levels(cmd, level):
    from cloudforge.tools.terminal import split_command

    assert classify(split_command(cmd), Settings()).level == level


def test_shell_operators_rejected():
    assert classify(["echo", "a", "&&", "b"], Settings()).level == "deny"
    assert classify(["python", "-c", "import os; print(1)"], Settings()).level == "approval"  # ';' inside an argument is fine


def test_run_command_executes_with_limits(ctx, ws):
    r = call(ctx, "run_command", command=f'"{sys.executable}" -c "print(123)"')
    assert r.ok and "123" in r.data["stdout"] and r.data["exit_code"] == 0
    r = call(ctx, "run_command", command=f'"{sys.executable}" -c "import sys; sys.exit(3)"')
    assert not r.ok and r.data["exit_code"] == 3
    assert not call(ctx, "run_command", command="definitely-not-a-program-xyz").ok


def test_run_command_timeout(ws):
    s = Settings(command_timeout_seconds=1)
    r = call(ToolContext(ws, s), "run_command", command=f'"{sys.executable}" -c "import time; time.sleep(5)"', timeout_seconds=1)
    assert not r.ok and "timed out" in r.error


def test_run_command_output_limit_and_secret_env_scrubbed(ws, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN", "topsecretvalue123")
    s = Settings(output_limit_chars=500)
    code = "import os;print('x'*5000);print(os.environ.get('MY_SECRET_TOKEN'))"
    r = call(ToolContext(ws, s), "run_command", command=f'"{sys.executable}" -c "{code}"')
    assert r.truncated and len(r.data["stdout"]) <= 500 and "topsecretvalue123" not in r.data["stdout"]


def test_run_command_cwd_escape_blocked(ctx):
    assert not call(ctx, "run_command", command="pytest", cwd="..").ok


# ---- policy -------------------------------------------------------------------------
def decide(ws, name, mode, settings=None, **kw):
    reg = default_registry()
    t = reg.get(name)
    args, err = t.validate(kw)
    assert err is None, err
    return PolicyEngine(settings or Settings(), ws, mode).evaluate(t, args)


def test_policy_matrix(ws):
    assert decide(ws, "read_file", Mode.ASK, path="a").action == Action.ALLOW
    assert decide(ws, "write_file", Mode.ASK, path="a", content="x").action == Action.ASK
    assert decide(ws, "write_file", Mode.PLAN, path="a", content="x").action == Action.DENY
    assert decide(ws, "write_file", Mode.AUTO, path="a", content="x").action == Action.ALLOW
    assert decide(ws, "delete_path", Mode.AUTO, path="a").action == Action.ASK  # destructive never auto
    assert decide(ws, "delete_path", Mode.ASK, path="a").action == Action.ASK


def test_policy_command_rules(ws):
    assert decide(ws, "run_command", Mode.AUTO, command="pytest -q").action == Action.ALLOW
    assert decide(ws, "run_command", Mode.AUTO, command="pip install x").action == Action.ASK
    assert decide(ws, "run_command", Mode.AUTO, command="unknowntool").action == Action.ASK
    assert decide(ws, "run_command", Mode.AUTO, command="rm -rf /").action == Action.DENY
    assert decide(ws, "run_command", Mode.ASK, command="pytest -q").action == Action.ASK
    assert decide(ws, "run_command", Mode.PLAN, command="pytest -q").action == Action.DENY


def test_policy_blocks_workspace_escape_in_every_mode(ws):
    for mode in Mode:
        d = decide(ws, "read_file", mode, path="../../etc/passwd")
        assert d.action == Action.DENY and "workspace" in d.reason


def test_policy_sensitive_read_needs_approval_even_in_auto(ws):
    assert decide(ws, "read_file", Mode.AUTO, path=".env").action == Action.ASK
    assert decide(ws, "read_file", Mode.PLAN, path=".env").action == Action.DENY


def test_policy_tool_allow_and_deny_lists(ws):
    assert decide(ws, "read_file", Mode.AUTO, Settings(denied_tools=["read_file"]), path="a").action == Action.DENY
    assert decide(ws, "list_files", Mode.AUTO, Settings(allowed_tools=["read_file"])).action == Action.DENY


def test_permission_levels_declared():
    reg = default_registry()
    assert reg.get("delete_path").permission == PermissionLevel.DESTRUCTIVE
    assert reg.get("run_command").permission == PermissionLevel.EXECUTE
    assert reg.get("read_file").permission == PermissionLevel.READ
