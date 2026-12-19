"""PostToolUse hook (Bash): after a successful `git commit`, push and open (or update) the PR.

  - push `developing` to origin
  - no open PR developing -> main?  create one, titled with the commit subject, body = PR_BODY.md
  - one already open?  (GitHub allows one per branch pair) post the body as a new comment
  - archive PR_BODY.md so the next milestone must write a fresh one

The result is fed back to Claude as additional context, so it can report the PR link.
"""

from __future__ import annotations

import json
import sys

from _common import (
    BASE_BRANCH,
    PR_BODY,
    PR_DIR,
    PRE_HEAD,
    PROJECT_REPO,
    WORK_BRANCH,
    bash_command,
    git,
    is_git_commit,
    read_hook_input,
    run,
)


def report(message: str, *, failed: bool = False) -> None:
    if failed:
        # Exit 2 in PostToolUse shows stderr to Claude so it can fix the push/PR by hand.
        print(f"post_commit_pr: {message}", file=sys.stderr)
        sys.exit(2)
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": f"post_commit_pr: {message}",
                }
            }
        )
    )


def main() -> None:
    command = bash_command(read_hook_input())
    if not is_git_commit(command) or not PRE_HEAD.exists():
        return

    before = PRE_HEAD.read_text(encoding="utf-8").strip()
    PRE_HEAD.unlink()
    head = git("rev-parse", "HEAD")
    if head == before:
        return  # the commit failed (e.g. git pre-commit hook rejected it): nothing to publish

    push = run(["git", "push", "-u", "origin", WORK_BRANCH], timeout=180)
    if push.returncode != 0:
        report(f"push failed:\n{push.stderr.strip()}", failed=True)

    subject = git("log", "-1", "--format=%s")
    open_prs = run(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            PROJECT_REPO,
            "--head",
            WORK_BRANCH,
            "--base",
            BASE_BRANCH,
            "--state",
            "open",
            "--json",
            "number,url",
            "--jq",
            '.[0] // empty | "\\(.number) \\(.url)"',
        ]
    ).stdout.strip()

    if open_prs:
        number, url = open_prs.split(" ", 1)
        result = run(
            ["gh", "pr", "comment", number, "--repo", PROJECT_REPO, "--body-file", str(PR_BODY)]
        )
        action = f"PR #{number} was still open, so this milestone was added as a comment: {url}"
    else:
        result = run(
            [
                "gh",
                "pr",
                "create",
                "--repo",
                PROJECT_REPO,
                "--base",
                BASE_BRANCH,
                "--head",
                WORK_BRANCH,
                "--title",
                subject,
                "--body-file",
                str(PR_BODY),
            ]
        )
        action = f"opened PR: {result.stdout.strip()}"

    if result.returncode != 0:
        report(f"pushed, but the PR step failed:\n{result.stderr.strip()}", failed=True)

    sent = PR_DIR / "sent"
    sent.mkdir(parents=True, exist_ok=True)
    PR_BODY.replace(sent / f"{head[:10]}.md")
    report(action)


if __name__ == "__main__":
    main()
