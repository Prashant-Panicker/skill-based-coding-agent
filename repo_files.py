"""Gitignore-aware repository file enumeration with an os.walk fallback."""

import os
import subprocess


def _git_files(repo_root):
    try:
        probe = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if probe.returncode != 0 or probe.stdout.strip() != "true":
            return None
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=repo_root,
            capture_output=True,
            timeout=30,
        )
        if result.returncode != 0:
            return None
        return [part.decode(errors="surrogateescape") for part in result.stdout.split(b"\0") if part]
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None


def iter_repo_files(repo_root, target=None, ignore_dirs=()):
    """Yield absolute files under target, honoring .gitignore in Git repos."""
    repo_root = os.path.abspath(repo_root)
    target = os.path.abspath(target or repo_root)
    git_files = _git_files(repo_root)
    if git_files is not None:
        for rel in git_files:
            path = os.path.abspath(os.path.join(repo_root, rel))
            if (path == target or path.startswith(target + os.sep)) and os.path.isfile(path):
                yield path
        return

    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in ignore_dirs and not d.startswith(".")]
        for filename in filenames:
            yield os.path.join(dirpath, filename)
