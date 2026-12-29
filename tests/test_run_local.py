"""The local start path never talks to production by accident."""

import subprocess
import sys
from pathlib import Path

import pytest

from scripts import run_local
from web21.config import Settings

ROOT = Path(__file__).parents[1]


def test_every_address_is_local_without_any_configuration():
    settings = run_local.local_settings({})
    assert run_local.outside(settings) == {}
    assert settings.hydra_public.startswith("http://127.0.0.1:")
    assert settings.portal_origin.startswith("http://localhost:")


def test_a_new_setting_with_an_outside_default_is_noticed():
    class Later(Settings):
        new_service: str = "https://api.21id.uz"

    settings = run_local.local_settings({}, Later)
    assert run_local.outside(settings) == {"new_service": "api.21id.uz"}


@pytest.mark.parametrize(
    "name,value,host",
    [
        ("HYDRA_PUBLIC", "https://auth.21id.uz", "auth.21id.uz"),
        ("hydra_public", "https://auth.21id.uz", "auth.21id.uz"),
        ("PORTAL_ORIGIN", "https://localhost.21id.uz", "localhost.21id.uz"),
        ("PORTAL_ORIGIN", "https://localhost@app.21id.uz", "app.21id.uz"),
        ("MONGO_URI", "mongodb://u:p@127.0.0.1:1,db.21id.uz:27017/x", "db.21id.uz"),
        ("MONGO_URI", "mongodb+srv://cluster.example.net/x", "cluster.example.net"),
        ("REDIS_URL", "redis://:p@redis:6379/0", "redis"),
        ("SMTP_HOST", "smtp.example.net", "smtp.example.net"),
        ("MINI_HOSTING_DOMAIN", "21app.uz", "21app.uz"),
        ("MULTICARD_LIVE_ENABLED", "true", "mesh.multicard.uz"),
    ],
)
def test_an_outside_host_needs_to_be_named(name, value, host):
    settings = run_local.local_settings({name: value})
    assert host in run_local.outside(settings).values()
    with pytest.raises(SystemExit) as refused:
        run_local.check(settings, allowed=[])
    assert host in str(refused.value)
    # Never the whole address: it may hold a password.
    assert "u:p" not in str(refused.value) and "://" not in str(refused.value)
    run_local.check(settings, allowed=[host])
    with pytest.raises(SystemExit):
        run_local.check(settings, allowed=["other.example"])


def test_dotenv_files_are_not_read(tmp_path, monkeypatch):
    """A copied `.env.example` names production."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text((ROOT / ".env.example").read_text())
    assert run_local.outside(run_local.local_settings({})) == {}


def test_the_command_stops_before_the_server_starts(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "scripts.run_local"],
        cwd=ROOT,
        env={"HYDRA_PUBLIC": "https://auth.21id.uz", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert "hydra_public: auth.21id.uz" in result.stderr
    assert "--allow-host" in result.stderr


def test_production_defaults_are_unchanged():
    fields = Settings.model_fields
    assert fields["hydra_public"].default == "https://auth.21id.uz"
    assert fields["portal_origin"].default == "https://app.21id.uz"


def test_no_value_is_taken_from_env_files(tmp_path, monkeypatch):
    """A harmless marker: a secret in `.env` must not reach a local run."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("SMTP_LOGIN=marker-from-env\n")
    (tmp_path / ".telegram.env").write_text("SMTP_SENDER=marker-from-telegram-env\n")
    settings = run_local.local_settings({})
    assert (settings.smtp_login, settings.smtp_sender) == ("", "")
