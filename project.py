"""Repository-local agent rules and lightweight command configuration."""

import os
import re

RULES_FILENAME = "AGENTS.md"
_COMMAND_RE = re.compile(
    r"^\s*agent\.(test_command|build_command|format_command|lint_command)\s*:\s*(.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def load_project_rules(repo_root):
    path = os.path.join(repo_root, RULES_FILENAME)
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", errors="ignore") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def load_project_commands(repo_root):
    rules = load_project_rules(repo_root)
    return {match.group(1).lower(): match.group(2) for match in _COMMAND_RE.finditer(rules)}
