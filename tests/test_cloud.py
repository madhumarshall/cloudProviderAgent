from __future__ import annotations

import json

import pytest

from cloudforge.cloud import active_clouds, cloud_env, detect_clouds
from cloudforge.cloud.login import METHODS, LoginError, method, run_login
from cloudforge.cloud.ops import cloud_command
from cloudforge.cloud.policy import classify_cloud
from cloudforge.config.settings import Settings
from cloudforge.mcp.catalog import CATALOG
from cloudforge.skills import SkillManager
from cloudforge.tools import cloud_tools
from cloudforge.tools.base import ToolContext
from cloudforge.tools.command_policy import classify
from cloudforge.tools.plugin_tools import builtin_plugin_dir


def test_detect_and_active_clouds():
    assert detect_clouds("list my S3 buckets") == ["aws"]
    assert detect_clouds("compare AKS and GKE") == ["azure", "gcp"]
    assert detect_clouds("fix the unit tests") == []
    assert active_clouds(Settings(default_cloud="gcp"), "hello") == ["gcp"]
    assert active_clouds(Settings(default_cloud="gcp"), "aws iam") == ["aws"]


def test_cloud_skills_filtered(ws, settings):
    mgr = SkillManager(ws, settings, user_dir=ws / "n")
    assert {s.name for s, _ in mgr.select("check my gcp project")} >= {"gcp"}
    assert "aws" not in {s.name for s, _ in mgr.select("check my gcp project")}
    assert mgr.get("aws").cloud == "aws"


@pytest.mark.parametrize("cloud,args,kind", [
    ("aws", ["ec2", "describe-instances"], "read"),
    ("aws", ["s3api", "list-buckets"], "read"),
    ("aws", ["ec2", "terminate-instances", "--instance-ids", "i-1"], "change"),
    ("aws", ["secretsmanager", "get-secret-value", "--secret-id", "x"], "secret"),
    ("azure", ["vm", "list"], "read"),
    ("azure", ["group", "delete", "-n", "rg"], "change"),
    ("azure", ["keyvault", "secret", "show", "--name", "a", "--vault-name", "v"], "secret"),
    ("gcp", ["compute", "instances", "list"], "read"),
    ("gcp", ["projects", "delete", "p"], "change"),
])
def test_policy_classification(cloud, args, kind):
    assert classify_cloud(cloud, args).kind == kind


def test_policy_denies_token_and_login_commands():
    assert classify_cloud("gcp", ["auth", "print-access-token"]).kind == "deny"
    assert classify_cloud("azure", ["login"]).kind == "deny"
    assert classify_cloud("aws", ["sso", "login"]).kind == "deny"


def test_cloud_cli_risk(ws, settings):
    ctx = ToolContext(ws, settings)
    a = cloud_tools.CloudCliArgs(cloud="aws", args=["ec2", "describe-instances"])
    assert not cloud_tools._assess(ctx, a).force_approval
    b = cloud_tools.CloudCliArgs(cloud="aws", args=["ec2", "terminate-instances"])
    assert cloud_tools._assess(ctx, b).force_approval
    c = cloud_tools.CloudCliArgs(cloud="gcp", args=["auth", "print-access-token"])
    assert cloud_tools._assess(ctx, c).deny
    settings.cloud_readonly_auto = False
    assert cloud_tools._assess(ctx, a).force_approval


def test_cloud_cli_missing_cli_is_clear_error(ws, settings, monkeypatch):
    monkeypatch.setattr(cloud_tools, "find_cli", lambda c: None)
    res = cloud_tools.cloud_cli(ToolContext(ws, settings), cloud_tools.CloudCliArgs(cloud="azure", args=["account", "show"]))
    assert not res.ok and "not installed" in res.error


def test_cloud_cli_redacts_output(ws, settings, monkeypatch):
    class P:
        returncode, stdout, stderr = 0, "key AKIAIOSFODNN7EXAMPLE ok", ""

    monkeypatch.setattr(cloud_tools, "find_cli", lambda c: "aws")
    monkeypatch.setattr(cloud_tools.subprocess, "run", lambda *a, **k: P())
    res = cloud_tools.cloud_cli(ToolContext(ws, settings), cloud_tools.CloudCliArgs(cloud="aws", args=["iam", "list-users"]))
    assert res.ok and "AKIAIOSFODNN7EXAMPLE" not in json.dumps(res.data)


def test_run_command_refuses_cloud_clis(ws, settings):
    for cmd in (["aws", "s3", "ls"], ["az", "group", "list"], ["gcloud", "projects", "list"]):
        assert classify(cmd, settings).level == "deny"


def test_cloud_env_keeps_cloud_vars_only(settings, monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-pass")
    monkeypatch.setenv("AWS_PROFILE", "other")
    env = cloud_env(Settings(aws_profile="dev", aws_region="eu-west-1"))
    assert env["AWS_SECRET_ACCESS_KEY"] == "x" and "OPENAI_API_KEY" not in env
    assert env["AWS_PROFILE"] == "dev" and env["AWS_REGION"] == "eu-west-1"


def test_login_methods_and_errors(monkeypatch):
    assert {"sso-login", "device"} <= {m.id for m in METHODS["aws"]} | {m.id for m in METHODS["azure"]}
    with pytest.raises(LoginError):
        method("aws", "nope")
    said: list[str] = []
    assert run_login("aws", "env", {}, said.append) == 0 and "AWS_ACCESS_KEY_ID" in said[0]  # info-only
    monkeypatch.setattr("cloudforge.cloud.login.find_cli", lambda c: None)
    with pytest.raises(LoginError, match="not installed"):
        run_login("azure", "device", {}, said.append)


def test_login_runs_expected_argv(monkeypatch):
    calls = []
    monkeypatch.setattr("cloudforge.cloud.login.find_cli", lambda c: "/bin/gcloud")
    monkeypatch.setattr("cloudforge.cloud.login.subprocess.run", lambda argv, **k: calls.append(argv) or type("R", (), {"returncode": 0})())
    assert run_login("gcp", "headless", {}, lambda m: None) == 0
    assert calls == [["/bin/gcloud", "auth", "login", "--no-launch-browser"]]


class _P:
    def __init__(self, answers=()):
        self.answers = list(answers)

    def text(self, prompt, default=""):
        return self.answers.pop(0) if self.answers else default

    def confirm(self, prompt, default=False):
        return False


def test_cloud_use_saves_scope(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFORGE_HOME", str(tmp_path))
    s = Settings()
    out: list[str] = []
    cloud_command(s, _P(), ["use", "aws", "--profile", "dev", "--region", "eu-west-1"], out.append)
    assert (s.default_cloud, s.aws_profile, s.aws_region) == ("aws", "dev", "eu-west-1")
    from cloudforge.config.settings import load_settings

    assert load_settings().aws_profile == "dev"
    cloud_command(s, _P(), ["clear"], out.append)
    assert s.default_cloud is None


def test_cloud_setup_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFORGE_HOME", str(tmp_path))
    monkeypatch.setattr("cloudforge.cloud.ops.find_cli", lambda c: None)
    s = Settings()
    cloud_command(s, _P(["aws,gcp", "gcp", "prof", "us-east-1", "my-proj"]), ["setup"], lambda m: None)
    assert s.clouds == ["aws", "gcp"] and s.default_cloud == "gcp" and s.gcp_project == "my-proj" and s.aws_profile == "prof"


def test_catalog_has_cloud_servers():
    assert {"aws-docs", "aws-iam", "gcloud", "terraform"} <= set(CATALOG)


def load_plugin(name):
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, builtin_plugin_dir() / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_iam_plugin_flags_admin_and_public():
    m = load_plugin("iam_policy_analyzer")
    pol = {"Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}, {"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*", "Principal": "*"}]}
    sev = [f["severity"] for f in m.run({"cloud": "aws", "policy": json.dumps(pol)})["findings"]]
    assert sev[0] == "critical" and sev.count("critical") == 2
    gcp = {"bindings": [{"role": "roles/owner", "members": ["allUsers"]}]}
    assert len(m.run({"cloud": "gcp", "policy": json.dumps(gcp)})["findings"]) >= 2
    clean = {"Statement": [{"Effect": "Allow", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::b/*"}]}
    assert m.run({"cloud": "aws", "policy": json.dumps(clean)})["findings"] == []


def test_cidr_plugin():
    m = load_plugin("cidr_planner")
    assert not m.run({"op": "overlap", "cidrs": ["10.0.0.0/16", "10.0.1.0/24"]})["ok"]
    assert m.run({"op": "overlap", "cidrs": ["10.0.0.0/16", "10.1.0.0/16"]})["ok"]
    assert m.run({"op": "split", "cidrs": ["10.0.0.0/16"], "new_prefix": 18})["count"] == 4


def test_open_ingress_plugin():
    m = load_plugin("open_ingress_check")
    sg = {"SecurityGroups": [{"GroupId": "sg-1", "GroupName": "web", "IpPermissions": [
        {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
        {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "10.0.0.0/8"}]}]}]}
    r = m.run({"cloud": "aws", "json": json.dumps(sg)})
    assert r["count"] == 1 and "SSH" in r["findings"][0]["ports"]


def test_terraform_plugin():
    m = load_plugin("terraform_plan_summary")
    plan = {"resource_changes": [{"address": "aws_iam_role.x", "type": "aws_iam_role", "change": {"actions": ["delete", "create"]}},
                                 {"address": "aws_s3_bucket.b", "type": "aws_s3_bucket", "change": {"actions": ["create"]}}]}
    r = m.run({"json": json.dumps(plan)})
    assert r["counts"]["replace"] == 1 and r["counts"]["create"] == 1 and r["warning"]
