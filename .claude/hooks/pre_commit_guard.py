"""PreToolUse hook (Bash): runs before every `git commit` Claude makes, and can block it.

Exit 0 = allow. Exit 2 = block; stderr is shown to Claude as the reason, so it can fix and retry.

Checks, cheapest first:
  1. not bypassing git hooks (--no-verify)
  2. on the `developing` branch
  3. no .env file and no secret-looking string is staged
  4. a complete PR description exists in .claude/pr/PR_BODY.md
  5. ruff (lint + format), mypy, and unit tests pass
"""

from __future__ import annotations

import re
import sys

from _common import (
    PR_BODY,
    PR_DIR,
    PRE_HEAD,
    PROJECT_REPO,
    REQUIRED_SECTIONS,
    WORK_BRANCH,
    bash_command,
    git,
    is_git_commit,
    origin_repo,
    read_hook_input,
    run,
)

# High-signal secret shapes. gitleaks (git pre-commit) and GitHub push protection are the
# broader nets; this one exists so Claude gets a clear reason *before* anything is written.
SECRET_PATTERNS = {
    "Anthropic API key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "Google/Gemini API key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "GitHub token": re.compile(
        r"\b(ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}"
    ),
    "OpenAI-style key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}"),
    "Private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}


def is_env_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (name == ".env" or name.startswith(".env.")) and name != ".env.example"


def block(reason: str) -> None:
    print(f"BLOCKED by pre_commit_guard: {reason}", file=sys.stderr)
    sys.exit(2)


def main() -> None:
    command = bash_command(read_hook_input())
    if not is_git_commit(command):
        return

    if "--no-verify" in command or re.search(r"\s-n(\s|$)", command):
        block("never bypass git hooks with --no-verify (work-ethics rule).")

    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != WORK_BRANCH:
        block(f"commits go on '{WORK_BRANCH}', not '{branch}'. Run: git switch {WORK_BRANCH}")

    if origin_repo() != PROJECT_REPO.lower():
        block(
            f"origin is '{origin_repo() or 'missing'}', but this project pushes only to "
            f"{PROJECT_REPO}. Run: git remote set-url origin https://github.com/{PROJECT_REPO}.git"
        )

    # `git commit -a` stages tracked changes at commit time; include them in the scan.
    staged = [p for p in git("diff", "--cached", "--name-only").splitlines() if p]
    if re.search(r"\s-a\b|--all\b", command):
        staged += [p for p in git("diff", "--name-only").splitlines() if p]
    if not staged:
        block("nothing is staged. `git add` the milestone's files first.")

    env_files = [p for p in staged if is_env_file(p)]
    if env_files:
        block(
            f"{env_files} must never be committed. Run: git restore --staged {' '.join(env_files)}"
        )

    diff = git("diff", "--cached", "-U0", "--no-color")
    added = "\n".join(line for line in diff.splitlines() if line.startswith("+"))
    for label, pattern in SECRET_PATTERNS.items():
        if pattern.search(added):
            block(
                f"a staged change looks like a {label}. Move it to .env and reference it by name."
            )

    if not PR_BODY.exists():
        block(f"write the PR description to {PR_BODY.relative_to(PR_BODY.parents[2])} first.")
    body = PR_BODY.read_text(encoding="utf-8")
    missing = [s for s in REQUIRED_SECTIONS if s not in body]
    if missing:
        block(f"PR_BODY.md is missing sections: {missing}")

    checks = [
        ["uv", "run", "ruff", "check", "."],
        ["uv", "run", "ruff", "format", "--check", "."],
        ["uv", "run", "mypy"],
        # Integration tests need Docker Postgres; CI runs them on every push.
        ["uv", "run", "pytest", "-m", "not integration"],
    ]
    for check in checks:
        result = run(check)
        if result.returncode != 0:
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-25:])
            block(f"`{' '.join(check[2:])}` failed:\n{tail}")

    # Remember HEAD so the PostToolUse hook can tell whether the commit actually happened.
    PR_DIR.mkdir(parents=True, exist_ok=True)
    PRE_HEAD.write_text(git("rev-parse", "HEAD"), encoding="utf-8")


if __name__ == "__main__":
    main()
