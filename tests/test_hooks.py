"""The commit guard is a security control, so it gets tests like any other code.

Each test builds a throwaway git repo in tmp_path, points the hook at it through
CLAUDE_PROJECT_DIR, and feeds it the same JSON Claude Code sends on stdin.
Every case here is blocked before the slow checks (ruff/mypy/pytest) would run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "pre_commit_guard.py"
COMMIT = "git " + "commit"  # split so this file's own text never looks like a commit command


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "developing")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    git(
        tmp_path,
        "remote",
        "add",
        "origin",
        "https://github.com/ahmad-7c/customer-support-agent.git",
    )
    (tmp_path / "README.md").write_text("x\n")
    git(tmp_path, "add", "README.md")
    git(tmp_path, COMMIT.split()[1], "-q", "-m", "init")
    return tmp_path


def run_guard(repo: Path, command: str) -> subprocess.CompletedProcess[str]:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(repo)}
    return subprocess.run(
        [sys.executable, str(GUARD)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=repo,
        check=False,
    )


def test_non_commit_commands_pass_through(repo: Path) -> None:
    result = run_guard(repo, "git status")
    assert result.returncode == 0


def test_blocks_no_verify(repo: Path) -> None:
    result = run_guard(repo, f"{COMMIT} --no-verify -m x")
    assert result.returncode == 2
    assert "--no-verify" in result.stderr


def test_blocks_commits_outside_developing(repo: Path) -> None:
    git(repo, "switch", "-q", "-c", "main-ish")
    result = run_guard(repo, f'{COMMIT} -m "feat: x"')
    assert result.returncode == 2
    assert "developing" in result.stderr


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/ahmad-7c/support-agent.git",
        "git@github.com:someone-else/customer-support-agent.git",
    ],
)
def test_blocks_commits_when_origin_is_not_the_project_repo(repo: Path, url: str) -> None:
    git(repo, "remote", "set-url", "origin", url)
    result = run_guard(repo, f'{COMMIT} -m "feat: x"')
    assert result.returncode == 2
    assert "ahmad-7c/customer-support-agent" in result.stderr


def test_accepts_ssh_form_of_the_project_repo(repo: Path) -> None:
    git(repo, "remote", "set-url", "origin", "git@github.com:ahmad-7c/customer-support-agent.git")
    result = run_guard(repo, f'{COMMIT} -m "feat: x"')
    assert "origin" not in result.stderr  # blocked later (nothing staged), not by the remote check


@pytest.mark.parametrize("name", [".env", ".env.local", "config/.env.production"])
def test_blocks_staged_env_files(repo: Path, name: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("DATABASE_URL=postgres://x\n")
    git(repo, "add", "-f", name)

    result = run_guard(repo, f'{COMMIT} -m "feat: x"')

    assert result.returncode == 2
    assert "must never be committed" in result.stderr


def test_allows_env_example_but_still_requires_pr_body(repo: Path) -> None:
    (repo / ".env.example").write_text("GROQ_API_KEY=\n")
    git(repo, "add", ".env.example")

    result = run_guard(repo, f'{COMMIT} -m "docs: env template"')

    assert result.returncode == 2
    assert "must never be committed" not in result.stderr
    assert "PR description" in result.stderr


def test_blocks_secret_in_staged_code(repo: Path) -> None:
    fake_key = "sk-ant-" + "A" * 30  # built at runtime: no key-shaped literal in this file
    (repo / "settings.py").write_text(f'KEY = "{fake_key}"\n')
    git(repo, "add", "settings.py")

    result = run_guard(repo, f'{COMMIT} -m "feat: x"')

    assert result.returncode == 2
    assert "Anthropic API key" in result.stderr


def test_pr_body_needs_the_agents_sdk_lesson_not_the_old_claude_heading(repo: Path) -> None:
    """The agent moved to the OpenAI Agents SDK, so PRs teach that SDK now."""
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "app.py")
    pr_dir = repo / ".claude" / "pr"
    pr_dir.mkdir(parents=True)
    old_headings = [
        "## Purpose",
        "## How I built it",
        "## Why these tools",
        "## Security measures",
        "## Outcome",
        "## Claude SDK lesson",
        "## How to try it",
    ]
    (pr_dir / "PR_BODY.md").write_text("\n\nx\n".join(old_headings))

    result = run_guard(repo, f'{COMMIT} -m "feat: x"')

    assert result.returncode == 2
    assert "## Agents SDK lesson" in result.stderr


def test_blocks_incomplete_pr_body(repo: Path) -> None:
    (repo / "app.py").write_text("x = 1\n")
    git(repo, "add", "app.py")
    pr_dir = repo / ".claude" / "pr"
    pr_dir.mkdir(parents=True)
    (pr_dir / "PR_BODY.md").write_text("## Purpose\nstuff\n")

    result = run_guard(repo, f'{COMMIT} -m "feat: x"')

    assert result.returncode == 2
    assert "## Security measures" in result.stderr
