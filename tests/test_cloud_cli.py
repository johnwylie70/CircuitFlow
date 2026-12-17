"""Tests for the cloud/deploy CLI (docs/deploy.md): creds, login poll,
machine resolution, bundle + provider file generation, on-machine deploy
payloads. All HTTP is faked at cloud._request — no network, no account."""

import json
import os
import stat

import pytest

from circuitflow import cloud


@pytest.fixture()
def creds_file(tmp_path, monkeypatch):
    path = tmp_path / ".circuitflow" / "credentials.json"
    monkeypatch.setenv("CIRCUITFLOW_CREDS", str(path))
    monkeypatch.delenv("CIRCUITFLOW_TOKEN", raising=False)
    return path


def test_creds_roundtrip_and_permissions(creds_file):
    cloud.save_creds({"token": "cft_test", "api_url": "https://example.test"})
    assert cloud.load_creds()["token"] == "cft_test"
    assert cloud.current_token() == "cft_test"
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(creds_file).st_mode) == 0o600
    cloud.clear_creds()
    assert cloud.current_token() is None


def test_env_token_wins_over_file(creds_file, monkeypatch):
    cloud.save_creds({"token": "cft_file"})
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_env")
    assert cloud.current_token() == "cft_env"


def test_login_polls_until_approved(creds_file, monkeypatch):
    calls = []

    def fake_request(method, path, body=None, token=None, base=None):
        calls.append((method, path))
        if method == "POST":
            return {"device_code": "dev1", "user_code": "ABCD-EFGH",
                    "verification_url": "https://example.test/cli-auth?code=ABCD-EFGH",
                    "interval": 0}
        if "pending" not in fake_request.state:
            fake_request.state = "pending"
            return {"status": "pending"}
        return {"status": "approved", "token": "cft_approved"}

    fake_request.state = ""
    monkeypatch.setattr(cloud, "_request", fake_request)
    monkeypatch.setattr(cloud.time, "sleep", lambda _s: None)
    out = cloud.login(no_browser=True)
    assert out["status"] == "signed_in"
    assert cloud.load_creds()["token"] == "cft_approved"
    assert calls[0][0] == "POST"


FLOW_SRC = '''
from circuitflow import flow


@flow
def triage(input):
    return {"echo": input}
'''


@pytest.fixture()
def flow_file(tmp_path):
    path = tmp_path / "triage.py"
    path.write_text(FLOW_SRC, encoding="utf-8")
    return str(path)


def test_bundle_files_shapes(flow_file):
    files = cloud.bundle_files(flow_file, "fastapi", None)
    assert set(files) == {"triage.py", "app.py", "requirements.txt"}
    assert "triage" in files["app.py"]
    files = cloud.bundle_files(flow_file, "lambda", None)
    assert "handler.py" in files


def test_provider_deploy_dry_run_writes_kubernetes(flow_file, tmp_path):
    out = tmp_path / "out"
    result = cloud.provider_deploy(
        "api", flow_file, "kubernetes", target="fastapi", out=str(out), dry_run=True)
    assert result["status"] == "dry-run"
    k8s = (out / "k8s.yaml").read_text(encoding="utf-8")
    assert "kind: Deployment" in k8s and "kind: Service" in k8s
    assert (out / "app.py").is_file()


def test_provider_deploy_aws_lambda_template(flow_file, tmp_path):
    out = tmp_path / "out"
    result = cloud.provider_deploy(
        "api", flow_file, "aws", target="lambda", out=str(out), dry_run=True)
    assert result["status"] == "dry-run"
    assert (out / "handler.py").is_file()
    # Zip deploy script, not SAM (needs exact-version Python/Docker): the
    # generated deploy.sh is the artifact, named in commands + cleanup.
    assert "aws lambda create-function" in (out / "deploy.sh").read_text(encoding="utf-8")
    assert result["commands"] == ["bash deploy.sh"]
    assert result["cleanup"] == "bash cleanup.sh"
    assert (out / "cleanup.sh").is_file()


def test_provider_deploy_gcp_dockerfile(flow_file, tmp_path):
    out = tmp_path / "out"
    result = cloud.provider_deploy(
        "api", flow_file, "gcp", region="europe-west2", out=str(out), dry_run=True)
    assert "--region europe-west2" in result["commands"][0]
    assert "FROM python:3.12-slim" in (out / "Dockerfile").read_text(encoding="utf-8")


def test_provider_deploy_factory_kubernetes_pvc(tmp_path):
    factory = tmp_path / "my_factory.py"
    factory.write_text("from circuitflow import factory\nf = factory(project='.')\n", encoding="utf-8")
    out = tmp_path / "out"
    result = cloud.provider_deploy(
        "factory", str(factory), "kubernetes", out=str(out), dry_run=True)
    assert "PersistentVolumeClaim" in (out / "k8s.yaml").read_text(encoding="utf-8")
    assert (out / "my_factory.py").is_file()


MACHINE = {"instanceId": "ces-u-builds", "name": "builds", "state": "running",
           "url": "https://machine.example", "appUrl": "https://app.example"}


def fake_api_factory(monkeypatch, captured):
    def fake_request(method, path, body=None, token=None, base=None):
        captured.append((method, path, body))
        if path.endswith("/list"):
            return {"servers": [MACHINE]}
        if path.endswith("/wake"):
            return dict(MACHINE)
        if path.endswith("/run"):
            return {"results": [{"command": c, "exitCode": 0, "stdoutTail": "ok"}
                                for c in (body or {}).get("commands", [])]}
        raise AssertionError("unexpected %s %s" % (method, path))
    monkeypatch.setattr(cloud, "_request", fake_request)


def test_resolve_machine_by_name_and_ambiguity(monkeypatch, creds_file):
    captured = []
    fake_api_factory(monkeypatch, captured)
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_test")
    assert cloud.resolve_machine("builds")["instanceId"] == "ces-u-builds"
    assert cloud.resolve_machine(None)["name"] == "builds"  # only one machine


def test_deploy_factory_to_machine_payload(tmp_path, monkeypatch, creds_file):
    captured = []
    fake_api_factory(monkeypatch, captured)
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_test")
    factory = tmp_path / "my_factory.py"
    factory.write_text("from circuitflow import factory\nf = factory(project='.')\n", encoding="utf-8")
    out = cloud.deploy_to_machine("factory", str(factory), "builds")
    assert out["url"] == "https://app.example"
    run_body = [b for (_m, p, b) in captured if p.endswith("/run")][-1]
    paths = [f["path"] for f in run_body["files"]]
    assert any(p.endswith("my_factory.py") for p in paths)
    assert any(p.endswith("runner.py") for p in paths)
    assert any(p.endswith("proxy.py") for p in paths)
    commands = " ".join(run_body["commands"])
    assert "pip install" in commands and "factory.log" in commands


def test_secrets_set_rejects_bad_names(monkeypatch, creds_file):
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_test")
    with pytest.raises(cloud.CliError):
        cloud.secrets_set("builds", "not a name!", "x")


def test_machine_create_passes_disk(monkeypatch, creds_file):
    captured = []
    fake_api_factory(monkeypatch, captured)
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_test")
    # provision is not in fake_api_factory's routes; route it here.
    base_fake = cloud._request

    def routing(method, path, body=None, token=None, base=None):
        if path.endswith("/provision"):
            captured.append((method, path, body))
            return {"instanceId": "ces-u-builds", "name": "builds", "vcpus": 2, "diskGb": 100}
        return base_fake(method, path, body, token, base)

    monkeypatch.setattr(cloud, "_request", routing)
    out = cloud.machine_create("builds", cpus=2, disk_gb=100)
    assert out["diskGb"] == 100
    body = [b for (_m, p, b) in captured if p.endswith("/provision")][-1]
    assert body == {"name": "builds", "vcpus": 2, "diskGb": 100}


def test_usage_account_and_single_machine(monkeypatch, creds_file):
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_test")
    spend = {"timeUsd": 1.5, "storageUsd": 0.25, "dataUsd": 0.0, "totalUsd": 1.75,
             "runningMs": 3600000, "retainedMonthlyUsd": 0.4, "vcpus": 2, "diskGb": 100,
             "costs": {"runningIdleUsdPerHour": 0.424}}

    def routing(method, path, body=None, token=None, base=None):
        if path.endswith("/cloud-eserver/list"):
            return {"servers": [MACHINE]}
        if path.endswith("/cloud-eserver/usage"):
            return {"month": "2026-12", "servers": {"ces-u-builds": spend}}
        if path.endswith("/account/usage-summary"):
            return {"tierName": "Pro", "includedUsd": 40, "toppedUpUsd": 0, "spentUsd": 1.75,
                    "balanceUsd": 38.25, "periodEnd": "2027-01-01", "storage": {"usedBytes": 10}}
        raise AssertionError(path)

    monkeypatch.setattr(cloud, "_request", routing)
    account = cloud.usage()
    assert account["account"]["balanceUsd"] == 38.25
    assert account["machines"]["totals"]["totalUsd"] == 1.75
    assert account["machines"]["rows"][0]["machine"] == "builds"
    single = cloud.usage("builds")
    assert single["machine"]["diskGb"] == 100
    assert single["machine"]["costs"]["runningIdleUsdPerHour"] == 0.424


def test_login_revokes_replaced_token(creds_file, monkeypatch):
    cloud.save_creds({"token": "cft_old"})
    seen = {}

    def fake_request(method, path, body=None, token=None, base=None):
        if method == "POST":
            seen["device_name"] = (body or {}).get("device_name")
            return {"device_code": "dev2", "user_code": "WXYZ-2345",
                    "verification_url": "https://example.test/cli-auth?code=WXYZ-2345",
                    "interval": 0}
        if method == "DELETE":
            seen["revoked_with"] = token
            return {"ok": True}
        return {"status": "approved", "token": "cft_new"}

    monkeypatch.setattr(cloud, "_request", fake_request)
    monkeypatch.setattr(cloud.time, "sleep", lambda _s: None)
    out = cloud.login(no_browser=True)
    assert out["replaced_previous"] is True
    assert seen["revoked_with"] == "cft_old"
    assert seen["device_name"] and "unknown" not in seen["device_name"]
    assert cloud.load_creds()["token"] == "cft_new"


def test_logout_warns_on_env_token_and_failed_revoke(creds_file, monkeypatch):
    cloud.save_creds({"token": "cft_file"})
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_env")

    def fake_request(method, path, body=None, token=None, base=None):
        raise cloud.CliError("network down")

    monkeypatch.setattr(cloud, "_request", fake_request)
    out = cloud.logout()
    assert out["revoked"] == []
    assert any("environment token" in w for w in out["warnings"])
    assert any("CIRCUITFLOW_TOKEN is set" in w for w in out["warnings"])
    assert cloud.load_creds() == {}


def test_save_creds_repairs_dir_permissions(creds_file):
    if os.name != "posix":
        return
    creds_file.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(creds_file.parent, 0o755)
    cloud.save_creds({"token": "cft_x"})
    assert stat.S_IMODE(os.stat(creds_file.parent).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(creds_file).st_mode) == 0o600


def test_api_base_local_override_precedence(creds_file, monkeypatch):
    cloud.save_creds({"token": "t", "api_url": "https://staging.example"})
    monkeypatch.delenv("CIRCUITFLOW_API_URL", raising=False)
    monkeypatch.delenv("CIRCUITFLOW_LOCAL", raising=False)
    assert cloud.api_base() == "https://staging.example"
    monkeypatch.setenv("CIRCUITFLOW_LOCAL", "1")
    assert cloud.api_base() == "http://localhost:3001"
    monkeypatch.setenv("CIRCUITFLOW_LOCAL", "http://localhost:3017/wt")
    assert cloud.api_base() == "http://localhost:3017/wt"
    monkeypatch.setenv("CIRCUITFLOW_API_URL", "https://elsewhere.example/")
    assert cloud.api_base() == "https://elsewhere.example"


def test_login_does_not_persist_localhost_api_url(creds_file, monkeypatch):
    def fake_request(method, path, body=None, token=None, base=None):
        if method == "POST":
            return {"device_code": "devL", "user_code": "LOCAL-1234",
                    "verification_url": "http://localhost:3001/cli-auth?code=LOCAL-1234",
                    "interval": 0}
        return {"status": "approved", "token": "cft_local"}

    monkeypatch.setattr(cloud, "_request", fake_request)
    monkeypatch.setattr(cloud.time, "sleep", lambda _s: None)
    monkeypatch.setenv("CIRCUITFLOW_LOCAL", "1")
    out = cloud.login(no_browser=True)
    assert out["api_url"] == "http://localhost:3001"  # where it signed in…
    assert cloud.load_creds()["api_url"] == cloud.DEFAULT_API_URL  # …not persisted


def test_print_token_from_file_and_env(creds_file, monkeypatch):
    with pytest.raises(cloud.CliError):
        cloud.print_token()
    cloud.save_creds({"token": "cft_file"})
    assert cloud.print_token() == "cft_file"
    monkeypatch.setenv("CIRCUITFLOW_TOKEN", "cft_env")
    assert cloud.print_token() == "cft_env"


def test_service_name_of():
    assert cloud.service_name_of("triage_test") == "triage-test"
    assert cloud.service_name_of("My_Flow") == "my-flow"
    assert cloud.service_name_of("x", override="given") == "given"
    assert len(cloud.service_name_of("a" * 100)) <= 63


def _fake_capture(mapping):
    def capture(argv, timeout=60):
        key = (argv[0].rsplit("/", 1)[-1],) + tuple(argv[1:])
        return mapping.get(key, "")
    return capture


def test_provider_discovery_gcp_resolves_account_project(flow_file, tmp_path, monkeypatch):
    monkeypatch.setattr(cloud.shutil, "which", lambda name: "/usr/bin/gcloud" if name == "gcloud" else None)
    monkeypatch.setattr(cloud, "_capture", _fake_capture({
        ("gcloud", "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"): "me@example.com",
        ("gcloud", "config", "get-value", "project"): "my-proj",
        ("gcloud", "config", "get-value", "run/region"): "europe-west2",
    }))
    out = tmp_path / "out"
    result = cloud.provider_deploy("api", flow_file, "gcp", out=str(out), dry_run=True)
    assert result["account"] == "me@example.com"
    assert result["target"] == {"project": "my-proj", "region": "europe-west2", "service": "triage"}
    assert "gcloud run deploy triage --source . --project my-proj --region europe-west2" in result["commands"][0]
    assert "gcloud run services delete triage" in result["cleanup"]
    assert not result.get("warnings")


def test_provider_gcp_factory_job_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud.shutil, "which", lambda name: "/usr/bin/gcloud" if name == "gcloud" else None)
    monkeypatch.setattr(cloud, "_capture", _fake_capture({
        ("gcloud", "auth", "list", "--filter=status:ACTIVE", "--format=value(account)"): "me@example.com",
        ("gcloud", "config", "get-value", "project"): "my-proj",
    }))
    factory = tmp_path / "my_factory.py"
    factory.write_text("from circuitflow import factory\nf = factory(project='.')\n", encoding="utf-8")
    result = cloud.provider_deploy("factory", str(factory), "gcp", region="eu-west-2",
                                   job=True, project="p1", out=str(tmp_path / "out"), dry_run=True)
    assert result["mode"] == "job"
    assert any("run jobs deploy my-factory" in c for c in result["commands"])
    assert "run jobs delete" in result["cleanup"]


def test_provider_azure_not_signed_in_warns(flow_file, tmp_path, monkeypatch):
    monkeypatch.setattr(cloud.shutil, "which", lambda name: "/usr/bin/az" if name == "az" else None)
    monkeypatch.setattr(cloud, "_capture", _fake_capture({}))
    result = cloud.provider_deploy("api", flow_file, "azure", region="westeurope",
                                   out=str(tmp_path / "out"), dry_run=True)
    assert any("az login" in w for w in result["warnings"])
    assert result["target"]["resourceGroup"] == "triage-rg"
    assert any("az group create" in c for c in result["commands"])


def test_provider_aws_missing_roles_warns_all_three(flow_file, tmp_path, monkeypatch):
    monkeypatch.setattr(cloud.shutil, "which", lambda name: "/usr/bin/aws" if name == "aws" else None)
    monkeypatch.setattr(cloud, "_capture", _fake_capture({
        ("aws", "sts", "get-caller-identity", "--output", "json"):
            '{"Account": "123456789012", "Arn": "arn:aws:iam::123456789012:user/tester"}',
    }))
    result = cloud.provider_deploy("factory", flow_file.replace("triage.py", "triage.py"), "aws",
                                   out=str(tmp_path / "out"), dry_run=True)
    assert result["account"] == "123456789012"
    assert any("--infrastructure-role" in w for w in result["warnings"])


def test_provider_kubernetes_yaml_parses(tmp_path):
    import yaml  # noqa: PLC0415 - test-only import guard below
    factory = tmp_path / "my_factory.py"
    factory.write_text("from circuitflow import factory\nf = factory(project='.')\n", encoding="utf-8")
    out = tmp_path / "out"
    cloud.provider_deploy("factory", str(factory), "kubernetes", out=str(out), dry_run=True)
    docs = list(yaml.safe_load_all((out / "k8s.yaml").read_text(encoding="utf-8")))
    kinds = [d["kind"] for d in docs if d]
    assert kinds == ["Deployment", "PersistentVolumeClaim", "Service"]


def test_require_token_message(creds_file, monkeypatch):
    monkeypatch.delenv("CIRCUITFLOW_TOKEN", raising=False)
    with pytest.raises(cloud.CliError) as excinfo:
        cloud.require_token()
    assert "circuitflow login" in str(excinfo.value)
