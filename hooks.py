"""Conservative, file-scoped post-edit formatter and linter detection."""

import json
import os
import shlex
import shutil
import subprocess

from config import config
from project import load_project_commands


def _configured_hook(command, rel_path):
    quoted_path = shlex.quote(rel_path)
    return command.replace("{path}", quoted_path) if "{path}" in command else f"{command} {quoted_path}"


def _ancestor_dirs(repo_root, rel_path):
    root = os.path.abspath(repo_root)
    current = os.path.dirname(os.path.abspath(os.path.join(root, rel_path)))
    while current == root or current.startswith(root + os.sep):
        yield current
        if current == root:
            break
        current = os.path.dirname(current)


def _nearest_file(repo_root, rel_path, filename):
    for directory in _ancestor_dirs(repo_root, rel_path):
        path = os.path.join(directory, filename)
        if os.path.isfile(path):
            return path
    return None


def _nearest_dotnet_project(repo_root, rel_path):
    for directory in _ancestor_dirs(repo_root, rel_path):
        try:
            projects = sorted(name for name in os.listdir(directory) if name.endswith((".sln", ".csproj")))
            if projects:
                return os.path.join(directory, projects[0])
        except OSError:
            continue
    return None


def _node_hooks(repo_root, rel_path):
    if os.path.splitext(rel_path)[1].lower() not in {".js", ".jsx", ".ts", ".tsx", ".json", ".css", ".scss"}:
        return []
    package_path = _nearest_file(repo_root, rel_path, "package.json")
    if not package_path:
        return []
    try:
        with open(package_path) as handle:
            package = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    dependencies = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    project_root = os.path.dirname(package_path)
    bin_dirs = [os.path.join(project_root, "node_modules", ".bin")]
    root_bin = os.path.join(repo_root, "node_modules", ".bin")
    if root_bin not in bin_dirs:
        bin_dirs.append(root_bin)
    hooks = []
    prettier = next((os.path.join(path, "prettier") for path in bin_dirs if os.path.isfile(os.path.join(path, "prettier"))), None)
    eslint = next((os.path.join(path, "eslint") for path in bin_dirs if os.path.isfile(os.path.join(path, "eslint"))), None)
    if "prettier" in dependencies and prettier:
        hooks.append(("format", [prettier, "--write", rel_path], False))
    if "eslint" in dependencies and eslint:
        hooks.append(("lint", [eslint, rel_path], False))
    return hooks


def _python_hooks(repo_root, rel_path):
    if not rel_path.endswith(".py"):
        return []
    pyproject = _nearest_file(repo_root, rel_path, "pyproject.toml")
    if not pyproject:
        return []
    try:
        with open(pyproject, "r", errors="ignore") as handle:
            configured = "[tool.ruff" in handle.read()
    except OSError:
        configured = False
    if not configured:
        return []
    project_root = os.path.dirname(pyproject)
    candidates = [
        os.path.join(project_root, ".venv", "bin", "ruff"),
        os.path.join(repo_root, ".venv", "bin", "ruff"),
    ]
    ruff = next((path for path in candidates if os.path.isfile(path)), None)
    if not ruff:
        ruff = shutil.which("ruff")
    if not ruff:
        return []
    return [
        ("format", [ruff, "format", rel_path], False),
        ("lint", [ruff, "check", rel_path], False),
    ]


def _dotnet_hooks(repo_root, rel_path):
    if not rel_path.endswith(".cs") or not shutil.which("dotnet"):
        return []
    project = _nearest_dotnet_project(repo_root, rel_path)
    if not project:
        return []
    return [(
        "format",
        ["dotnet", "format", os.path.relpath(project, repo_root), "--include", rel_path, "--no-restore"],
        False,
    )]


def detect_post_edit_hooks(repo_root, rel_path):
    configured = load_project_commands(repo_root)
    hooks = []
    if configured.get("format_command"):
        hooks.append(("format", _configured_hook(configured["format_command"], rel_path), True))
    if configured.get("lint_command"):
        hooks.append(("lint", _configured_hook(configured["lint_command"], rel_path), True))
    if hooks:
        return hooks
    return _node_hooks(repo_root, rel_path) + _python_hooks(repo_root, rel_path) + _dotnet_hooks(repo_root, rel_path)


def run_post_edit_hooks(repo_root, rel_path):
    reports = []
    for kind, command, use_shell in detect_post_edit_hooks(repo_root, rel_path):
        try:
            result = subprocess.run(
                command,
                shell=use_shell,
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=config.shell_timeout,
            )
            output = (result.stdout + result.stderr).strip()
            status = "passed" if result.returncode == 0 else f"FAILED (exit {result.returncode})"
            report = f"{kind}: {status}"
            if output:
                report += f"\n{output[-2000:]}"
            reports.append(report)
        except subprocess.TimeoutExpired:
            reports.append(f"{kind}: FAILED (timed out after {config.shell_timeout}s)")
    return "\n".join(reports)
