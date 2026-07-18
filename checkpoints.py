"""Non-mutating pre-task checkpoints with safe shadow-snapshot restoration."""

import hashlib
import os
import shutil
import subprocess
import tempfile

CHECKPOINT_IGNORE_DIRS = {
    ".git", "node_modules", "bin", "obj", "__pycache__", ".venv", "venv", "dist", "build", ".agent_cache"
}


def _walk_checkpoint_files(repo_root):
    """Include ignored/hidden user files outside known heavyweight generated trees."""
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = [name for name in dirnames if name not in CHECKPOINT_IGNORE_DIRS]
        for filename in filenames:
            yield os.path.join(dirpath, filename)


def _git_checkpoint_files(repo_root):
    """Return every tracked and non-ignored untracked path, including generated-looking dirs."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=repo_root,
            capture_output=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return []
    if result.returncode != 0:
        return []
    return [
        os.path.join(repo_root, part.decode(errors="surrogateescape"))
        for part in result.stdout.split(b"\0") if part
    ]


def _iter_checkpoint_files(repo_root, is_git):
    paths = set(_walk_checkpoint_files(repo_root))
    if is_git:
        paths.update(_git_checkpoint_files(repo_root))
    for path in sorted(paths):
        if os.path.isfile(path) or os.path.islink(path):
            yield path


def _file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class TaskCheckpoint:
    def __init__(self, repo_root):
        self.repo_root = os.path.abspath(repo_root)
        self._temp_dir = tempfile.TemporaryDirectory(prefix="azure-code-agent-checkpoint-")
        self.shadow_root = self._temp_dir.name
        self.files = {}
        self.stash_commit = None
        self.kind = "shadow"
        self.is_git = False

    def create(self):
        try:
            probe = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=self.repo_root,
                capture_output=True,
                text=True,
            )
            self.is_git = probe.returncode == 0 and probe.stdout.strip() == "true"
        except (FileNotFoundError, OSError):
            self.is_git = False
        if self.is_git:
            head = subprocess.run(
                ["git", "rev-parse", "--verify", "HEAD"],
                cwd=self.repo_root,
                capture_output=True,
                text=True,
            )
            if head.returncode == 0:
                stash = subprocess.run(
                    ["git", "stash", "create", "azure-code-agent pre-task checkpoint"],
                    cwd=self.repo_root,
                    capture_output=True,
                    text=True,
                )
                self.stash_commit = stash.stdout.strip() or None
                self.kind = "git+shadow"
            else:
                self.kind = "unborn-git+shadow"
        else:
            self.kind = "non-git shadow"

        for path in _iter_checkpoint_files(self.repo_root, self.is_git):
            rel = os.path.relpath(path, self.repo_root)
            destination = os.path.join(self.shadow_root, rel)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            if os.path.islink(path):
                os.symlink(os.readlink(path), destination)
                self.files[rel] = ("symlink", os.readlink(path))
            else:
                shutil.copy2(path, destination)
                self.files[rel] = ("file", _file_hash(path))
        return f"{self.kind} checkpoint ({len(self.files)} files)"

    def restore(self):
        current = {
            os.path.relpath(path, self.repo_root)
            for path in _iter_checkpoint_files(self.repo_root, self.is_git)
        }
        removed = 0
        restored = 0
        for rel in sorted(current - set(self.files), reverse=True):
            path = os.path.join(self.repo_root, rel)
            if os.path.isfile(path) or os.path.islink(path):
                os.unlink(path)
                removed += 1
        for rel, (kind, value) in self.files.items():
            source = os.path.join(self.shadow_root, rel)
            destination = os.path.join(self.repo_root, rel)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            if os.path.lexists(destination):
                if os.path.isdir(destination) and not os.path.islink(destination):
                    shutil.rmtree(destination)
                else:
                    os.unlink(destination)
            if kind == "symlink":
                os.symlink(value, destination)
            else:
                shutil.copy2(source, destination)
            restored += 1
        return f"restored {restored} files and removed {removed} files created after the checkpoint"

    def close(self):
        self._temp_dir.cleanup()


class CheckpointManager:
    def __init__(self, repo_root):
        self.repo_root = repo_root
        self.latest = None

    def create(self):
        if self.latest:
            self.latest.close()
        checkpoint = TaskCheckpoint(self.repo_root)
        description = checkpoint.create()
        self.latest = checkpoint
        return description

    def restore(self):
        if not self.latest:
            return "ERROR: no task checkpoint is available."
        return "OK: " + self.latest.restore()

    def close(self):
        if self.latest:
            self.latest.close()
            self.latest = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass
