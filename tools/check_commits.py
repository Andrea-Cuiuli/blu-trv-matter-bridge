# SPDX-License-Identifier: Apache-2.0
"""Check Conventional Commit subjects and author DCO trailers for one Git range."""

import os
import re
import subprocess
import sys

SUBJECT = re.compile(
    r"(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)"
    r"(?:\([^()\s]+\))?!?: \S.*"
)


def check_commits(base, head, *, pull_request):
    if not all(re.fullmatch(r"[0-9a-f]{40}", rev) for rev in (base, head)):
        raise ValueError("Expected full base and head commit hashes")
    commits = subprocess.check_output(
        ["git", "rev-list", "--reverse", f"{base}..{head}"], text=True
    ).splitlines()
    errors = []
    for commit in commits:
        parents, author, subject, trailers = subprocess.check_output(
            [
                "git",
                "show",
                "-s",
                "--format=%P%x00%an <%ae>%x00%s%x00%(trailers:key=Signed-off-by,valueonly)",
                commit,
            ],
            text=True,
        ).split("\0", 3)
        merge = len(parents.split()) > 1
        if not merge and not SUBJECT.fullmatch(subject):
            errors.append(
                f"{commit[:12]}: expected a Conventional Commit, e.g. fix(manager): refresh TRVs"
            )
        if (pull_request or not merge) and author.casefold() not in {
            line.strip().casefold() for line in trailers.splitlines()
        }:
            errors.append(
                f"{commit[:12]}: missing Signed-off-by trailer matching the author"
            )
    return errors


if __name__ == "__main__":
    problems = check_commits(
        os.environ["BASE_SHA"],
        os.environ["HEAD_SHA"],
        pull_request=os.environ.get("GITHUB_EVENT_NAME") == "pull_request",
    )
    if problems:
        sys.exit("\n".join(problems))
    print("Commit subjects and author sign-offs verified")
