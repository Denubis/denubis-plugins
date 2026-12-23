#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# dependencies = []
# [tool.ty.environment]
# python-version = "3.14"
# ///

"""
PreToolUse hook that blocks a gh command naming a repository other than yours.

Yours, the allowed repository, is ALLOWED_GH_REPO if set, otherwise the `origin` remote.
With neither, the hook does nothing.

A command is denied, whether it reads or writes, when it names another repository in one
of the places where gh looks for one:
- a GH_REPO= assignment in front of gh;
- a --repo or -R option;
- a repos/OWNER/REPO path of `gh api`, before or after its options. The {owner}/{repo}
  placeholders are denied too: gh fills them from its own default repository;
- the first argument of `gh repo <verb>`;
- a github.com URL given to `gh pr` or `gh issue`, which gh follows even when --repo
  names the allowed repository.

Every other command runs. For `gh pr`, `gh issue` and the rest of REPO_SUBCOMMANDS the
hook adds advice to check `gh repo set-default`.

A command is read once, from left to right, as the shell's words and operators, so text
inside a title or body chooses no repository. The hook reads each `gh` that starts a
line, follows an operator, or follows a `$(` inside a word, even in single quotes. It
does not read here-documents, a `gh` after any other word (`env gh ...`), the text given
to `bash -c`, an exported GH_REPO, or a repository named in a GraphQL query. Nor does it
read a command whose quote never closes: the shell runs only the lines before that one.
A quoted word of nothing but operators, such as '&', ends a command here.
"""

import json
import os
import re
import shlex
import subprocess
import sys
from itertools import pairwise, takewhile

OPERATORS = "();<>|&\n"
REDIRECTION = re.compile(r"&?[<>]+[&|]?")
ASSIGNMENT = re.compile(r"\w+=")
HERE_DOCUMENT = re.compile(
    r"""(?<!<)<<-?[ \t]*['"\\]?(\w++)['"]?(.*)\n"""
    r"""(?:.*\n)*?[ \t]*\1[ \t]*(?=\n|$)"""
)

REPO_OPTIONS = frozenset(["--repo", "-R"])
# The options of `gh api --help` that take their value from the next word.
API_VALUE_OPTIONS = frozenset(
    [
        "--cache",
        "--field",
        "-F",
        "--header",
        "-H",
        "--hostname",
        "--input",
        "--jq",
        "-q",
        "--method",
        "-X",
        "--preview",
        "-p",
        "--raw-field",
        "-f",
        "--template",
        "-t",
    ]
)
# The same for `gh repo <verb> --help`. --template takes a value too, except in `edit`.
REPO_VALUE_OPTIONS = frozenset(
    [
        "--add-topic",
        "--branch",
        "-b",
        "--default-branch",
        "--description",
        "-d",
        "--fork-name",
        "--gitignore",
        "-g",
        "--homepage",
        "-h",
        "--jq",
        "-q",
        "--json",
        "--language",
        "--license",
        "-l",
        "--limit",
        "-L",
        "--org",
        "--remote",
        "-r",
        "--remote-name",
        "--remove-topic",
        "--source",
        "-s",
        "--squash-merge-commit-message",
        "--team",
        "-t",
        "--topic",
        "--upstream-remote-name",
        "-u",
        "--visibility",
    ]
)
# The `gh pr` and `gh issue` options whose value is never the pull request or issue.
URL_VALUE_OPTIONS = REPO_OPTIONS | {"--body", "-b", "--subject", "--title", "-t"}


def repository_name(text: str) -> str:
    """Reduce a repository's URL or [HOST/]OWNER/REPO to OWNER/REPO."""
    name = re.split(r"[\s'\")]", text.strip("'\""), maxsplit=1)[0]
    name = re.sub(r"^(?:https?://|(?:ssh://)?git@)?github\.com[/:]", "", name)
    return re.sub(r"\.git$", "", name)


def get_allowed_repo() -> str | None:
    """Get the allowed repo from env var or git remote origin."""
    env_repo = os.environ.get("ALLOWED_GH_REPO")
    if env_repo:
        return repository_name(env_repo)

    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None  # Without git there is no remote, so nothing to guard.
    name = repository_name(result.stdout.strip())
    return name if result.returncode == 0 and "/" in name else None


ALLOWED_REPO = get_allowed_repo()

# gh subcommands that interact with a specific repo
REPO_SUBCOMMANDS = {
    "issue",
    "pr",
    "release",
    "run",
    "workflow",
    "label",
    "milestone",
    "project",
    "variable",
    "secret",
    "cache",
    "ruleset",
    "deploy-key",
}


def repo_is_allowed(repo: str) -> bool:
    """Check if a repo string matches the allowed fork, ignoring case."""
    return (
        ALLOWED_REPO is not None
        and repository_name(repo).lower() == ALLOWED_REPO.lower()
    )


def simple_commands(command: str) -> list[list[str]]:
    """Split a command at its operators into lists of words, without redirections."""
    command = HERE_DOCUMENT.sub(r"\2", command).replace("\\\n", "")
    # The number in 2>&1 belongs to the redirection.
    command = re.sub(r"(?<!\S)\d+(?=[<>])", "", command)
    # shlex starts a comment even at a # inside a word, and drops the newline after it.
    command = re.sub(rf"(?<=[^\s{OPERATORS}])#", "", command).replace("\n", "\n\n")

    commands: list[list[str]] = []
    texts = [command]
    for text in texts:  # texts grows by what follows a $( inside a word.
        lexer = shlex.shlex(text, posix=True, punctuation_chars=OPERATORS)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        commands.append([])
        try:
            for word in lexer:
                if REDIRECTION.fullmatch(word):
                    next(lexer, None)
                elif word and not word.strip(OPERATORS):
                    commands.append([])
                else:
                    commands[-1].append(word)
                    texts += re.split(r"(?<!\\)\$\(", word, maxsplit=1)[1:]
        except ValueError:  # The last quote never closes.
            if text is command:  # Text from inside a word is only cut short by a quote.
                commands.pop()
    return commands


def extract_gh_commands(command: str) -> list[list[str]]:
    """Return the words after each gh, with a GH_REPO= in front of it as a --repo."""
    gh_commands = []
    for words in simple_commands(command):
        assignments = list(takewhile(ASSIGNMENT.match, words))
        after = words[len(assignments) :]
        if after[:1] == ["gh"]:
            named = [word for word in assignments if word.startswith("GH_REPO=")]
            gh_commands.append(after[1:] + [f"--repo{word[7:]}" for word in named])
    return gh_commands


def takes_next_word(option: str, value_options: frozenset[str]) -> bool:
    """Say whether an option's value is the next word, as in -X POST but not -XPOST."""
    if not option.startswith("-"):
        return False
    if option.startswith("--"):
        return option in value_options
    for position, letter in enumerate(option[1:], start=2):
        if f"-{letter}" in value_options:
            return position == len(option)
    return False


def arguments(words: list[str], value_options: frozenset[str]) -> list[str]:
    """Drop the options, and the values that value_options take, from a command."""
    kept = []
    remaining = iter(words)
    for word in remaining:
        if not word.startswith("-"):
            kept.append(word)
        elif takes_next_word(word, value_options):
            next(remaining, None)
    return kept


def first_other_repo(repos: list[str]) -> str | None:
    """Return the first repository that is not the allowed one."""
    return next((repo for repo in repos if repo and not repo_is_allowed(repo)), None)


def check_repo_flag(words: list[str]) -> str | None:
    """Check --repo or -R flag value. Returns the repo if non-allowed, else None."""
    repos = []
    for word, following in pairwise([*words, ""]):
        if takes_next_word(word, REPO_OPTIONS):
            repos.append(following)
        elif match := re.match(r"(?:--repo=|-R=?)(.+)", word):
            repos.append(match[1])
    return first_other_repo(repos)


def check_api_path(words: list[str]) -> str | None:
    """Check the path given to gh api. Returns the repo if non-allowed, else None."""
    named = arguments(words, API_VALUE_OPTIONS)
    if named[:1] != ["api"]:
        return None
    path = re.compile(r"(?:https?://[^/]+)?/?repos/([^/]+/[^/?#]+)")
    return first_other_repo([found[1] for found in map(path.match, named) if found])


def check_explicit_repo_arg(words: list[str]) -> str | None:
    """Check the first argument of gh repo <verb> when it is an OWNER/REPO."""
    template = {"--template"} if words[1:2] != ["edit"] else set()
    named = arguments(words, REPO_VALUE_OPTIONS | template)
    if named[:1] != ["repo"]:
        return None
    return first_other_repo([repo for repo in named[2:3] if "/" in repo])


def check_url(words: list[str]) -> str | None:
    """Check a URL given to gh pr or gh issue, outside the options that hold text."""
    named = arguments(words, URL_VALUE_OPTIONS)
    if named[:1] not in (["pr"], ["issue"]):
        return None
    url = re.compile(r"https?://github\.com/([^/]+/[^/?#]+)")
    return first_other_repo([found[1] for found in map(url.match, named) if found])


CHECKS = (check_repo_flag, check_api_path, check_explicit_repo_arg, check_url)


def deny(reason: str) -> dict:
    """Build a deny response."""
    output = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }
    if os.environ.get("DENUBIS_HOOK_PROVIDER") != "codex":
        output["systemMessage"] = reason
    return output


def main():
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(0)

    tool_name = input_data.get("tool_name", "")
    if tool_name != "Bash":
        sys.exit(0)

    if ALLOWED_REPO is None:
        # No env var and not in a git repo with a remote — nothing to protect.
        sys.exit(0)

    command = input_data.get("tool_input", {}).get("command", "")
    gh_commands = extract_gh_commands(command)

    # First pass: check ALL commands for deny-worthy violations.
    # A single bad command in a compound expression blocks the entire thing.
    for words in gh_commands:
        if bad_repo := next(filter(None, (check(words) for check in CHECKS)), None):
            reason = (
                f"BLOCKED: gh command targets '{bad_repo}', which is not the allowed"
                f" repository '{ALLOWED_REPO}'. You may ONLY interact with"
                f" {ALLOWED_REPO}. Name {ALLOWED_REPO} instead, or name no repository."
            )
            print(json.dumps(deny(reason)))
            sys.exit(0)

    # Second pass: no violations found. Advise once if a command works on a repo.
    for words in gh_commands:
        if words and words[0] in REPO_SUBCOMMANDS:
            output = {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "additionalContext": (
                        f"FORK POLICY: This gh command will use the default repo. "
                        f"Verify that `gh repo set-default` points to {ALLOWED_REPO}. "
                        f"You may ONLY interact with {ALLOWED_REPO}, never upstream."
                    ),
                }
            }
            print(json.dumps(output))
            sys.exit(0)


if __name__ == "__main__":
    main()
