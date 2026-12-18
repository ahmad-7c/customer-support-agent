"""Shared helpers for the Claude Code hooks.

Standard library only, so the hooks never depend on the project's virtual environment.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR", Path(__file__).resolve().parents[2]))
PR_DIR = ROOT / ".claude" / "pr"
PR_BODY = PR_DIR / "PR_BODY.md"
PRE_HEAD = PR_DIR / ".pre_head"
# The ONE repo this project pushes to. Commits are blocked if origin points anywhere else.
PROJECT_REPO = "ahmad-7c/customer-support-agent"
WORK_BRANCH = "developing"
BASE_BRANCH = "main"

# `git commit`, also with global options before it (git -c x=y commit, git -C dir commit).
GIT_COMMIT_RE = re.compile(r"\bgit(?:\s+-[cC]\s+\S+)*\s+commit\b")

# Sections every PR body must contain. Kept in sync with .github/pull_request_template.md.
REQUIRED_SECTIONS = (
    "## Purpose",
    "## How I built it",
    "## Why these tools",
    "## Security measures",
    "## Outcome",
    "## Claude SDK lesson",
    "## How to try it",
)

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")


def read_hook_input() -> dict[str, object]:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def bash_command(payload: dict[str, object]) -> str:
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        cmd = tool_input.get("command")
        if isinstance(cmd, str):
            return cmd
    return ""


def is_git_commit(command: str) -> bool:
    return bool(GIT_COMMIT_RE.search(command))


def tool(name: str) -> str:
    """Resolve an executable, with Windows install locations as a fallback for a stale PATH."""
    found = shutil.which(name)
    if found:
        return found
    fallbacks = {"gh": [r"C:\Program Files\GitHub CLI\gh.exe"]}
    for candidate in fallbacks.get(name, []):
        if Path(candidate).exists():
            return candidate
    return name


def run(args: list[str], *, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [tool(args[0]), *args[1:]],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def git(*args: str) -> str:
    return run(["git", *args]).stdout.strip()


def origin_repo() -> str:
    """'owner/name' of the origin remote, from an https or ssh URL ('' if there is none)."""
    url = git("remote", "get-url", "origin")
    match = re.search(r"github\.com[/:]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return match.group(1).lower() if match else ""
