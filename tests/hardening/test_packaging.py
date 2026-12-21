"""Production packaging: the image holds no secrets and does not run as root."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _dockerfile() -> str:
    return (ROOT / "Dockerfile").read_text(encoding="utf-8")


def test_dockerfile_is_multi_stage_with_uv() -> None:
    text = _dockerfile()
    assert len(re.findall(r"^FROM ", text, re.MULTILINE)) >= 2
    assert "uv" in text


def test_dockerfile_runs_as_non_root() -> None:
    users = re.findall(r"^USER\s+(\S+)", _dockerfile(), re.MULTILINE)
    assert users
    assert users[-1] not in {"root", "0"}


def test_dockerfile_never_copies_env_files() -> None:
    for line in _dockerfile().splitlines():
        if re.match(r"\s*(COPY|ADD)\b", line):
            assert ".env" not in line


def test_dockerfile_has_a_healthcheck() -> None:
    text = _dockerfile()
    assert "HEALTHCHECK" in text
    assert "/health" in text


def test_dockerignore_excludes_env_files() -> None:
    lines = {ln.strip() for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()}
    assert ".env" in lines
    assert ".env.*" in lines


def test_compose_app_service_uses_env_file_and_waits_for_db() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    app = compose["services"]["app"]
    env_file = app["env_file"]
    assert ".env" in ([env_file] if isinstance(env_file, str) else env_file)
    assert app["depends_on"]["db"]["condition"] == "service_healthy"


@pytest.mark.parametrize("key", ["environment"])
def test_compose_app_service_embeds_no_secret_values(key: str) -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    env = compose["services"]["app"].get(key, {})
    blob = str(env)
    for marker in ("AIza", "gsk_", "sk-"):
        assert marker not in blob
