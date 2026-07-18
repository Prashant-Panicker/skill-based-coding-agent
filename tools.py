"""
Tool implementations the agent can call, plus their JSON schemas for
function-calling. Each tool function takes a dict of args (already parsed
from the model's tool_call) and the repo root, and returns a string that
gets fed back to the model as the tool result.

Destructive tools (write_file, edit_file, run_shell) go through
`confirm()` unless AGENT_AUTO_APPROVE=1.
"""

import os
import shutil
import subprocess
import fnmatch
import re
import difflib
import stat
import tempfile

from config import config
from skills import SKILL_TOOL_IMPLEMENTATIONS, SKILL_TOOL_SCHEMAS
from project import load_project_commands
from repo_files import iter_repo_files
from hooks import run_post_edit_hooks

IGNORE_DIRS = {".git", "node_modules", "bin", "obj", "__pycache__", ".venv", "venv", "dist", "build"}
FUZZY_EDIT_THRESHOLD = 0.85
FUZZY_EDIT_AMBIGUITY_MARGIN = 0.02


def _safe_path(repo_root, rel_path):
    """Resolve rel_path under repo_root and refuse to escape it."""
    full = os.path.abspath(os.path.join(repo_root, rel_path))
    root = os.path.abspath(repo_root)
    if not (full == root or full.startswith(root + os.sep)):
        raise ValueError(f"Path '{rel_path}' escapes the repo root — refused.")
    resolved_root = os.path.realpath(root)
    resolved_full = os.path.realpath(full)
    if os.path.commonpath([resolved_root, resolved_full]) != resolved_root:
        raise ValueError(f"Path '{rel_path}' escapes the repo root through a symlink — refused.")
    return full


def confirm(action_description: str) -> bool:
    if config.auto_approve:
        return True
    try:
        resp = input(
            f"\n[CONFIRM] {action_description}\n"
            "Proceed? [y/N/a = approve all for this session] "
        ).strip().lower()
    except (KeyboardInterrupt, EOFError):
        print()
        return False
    if resp in {"a", "all", "always"}:
        config.auto_approve = True
        print("[CONFIRM] Auto-approve enabled for the rest of this session.")
        return True
    return resp in {"y", "yes"}


def ask_user(args, repo_root):
    """Ask a focused question and return the user's free-text answer."""
    question = args["question"].strip()
    try:
        return input(f"\n[QUESTION] {question}\n> ").strip()
    except KeyboardInterrupt:
        return "CANCELLED: user interrupted the question."
    except EOFError:
        return "CANCELLED: no user input is available."


def _normalized_text_with_spans(text):
    """Collapse whitespace while retaining each normalized char's source span."""
    normalized = []
    spans = []
    i = 0
    while i < len(text):
        if text[i] in " \t":
            start = i
            while i < len(text) and text[i] in " \t":
                i += 1
            normalized.append(" ")
            spans.append((start, i))
        else:
            normalized.append(text[i])
            spans.append((i, i + 1))
            i += 1
    return "".join(normalized), spans


def _normalized_match_spans(content, old_str):
    normalized_content, spans = _normalized_text_with_spans(content)
    normalized_old, _ = _normalized_text_with_spans(old_str)
    if not normalized_old:
        return []
    matches = []
    start = 0
    while True:
        index = normalized_content.find(normalized_old, start)
        if index < 0:
            break
        end_index = index + len(normalized_old) - 1
        matches.append((spans[index][0], spans[end_index][1]))
        start = index + 1
    return matches


def _line_range_offsets(content, start_line=None, end_line=None):
    """Return the source offsets for an inclusive, 1-based line range."""
    if start_line is None and end_line is None:
        return 0, len(content), None
    if start_line is None:
        start_line = end_line
    if end_line is None:
        end_line = start_line
    start_line = int(start_line)
    end_line = int(end_line)
    lines = content.splitlines(keepends=True)
    if start_line < 1 or end_line < start_line or start_line > len(lines):
        raise ValueError(f"invalid line range {start_line}-{end_line} for a {len(lines)}-line file")
    end_line = min(end_line, len(lines))
    start_offset = sum(len(line) for line in lines[:start_line - 1])
    end_offset = sum(len(line) for line in lines[:end_line])
    return start_offset, end_offset, (start_line, end_line)


def _fuzzy_edit_candidates(search_content, old_str):
    """Score same-sized line windows as conservative fuzzy edit candidates."""
    if len(old_str.strip()) < 8:
        return []
    lines = search_content.splitlines(keepends=True)
    old_line_count = max(1, len(old_str.splitlines()))
    if not lines or old_line_count > len(lines):
        return []
    old_normalized, _ = _normalized_text_with_spans(old_str.strip())
    candidates = []
    offset = 0
    line_offsets = []
    for line in lines:
        line_offsets.append(offset)
        offset += len(line)
    for index in range(len(lines) - old_line_count + 1):
        candidate = "".join(lines[index:index + old_line_count])
        candidate_normalized, _ = _normalized_text_with_spans(candidate.strip())
        score = difflib.SequenceMatcher(None, old_normalized, candidate_normalized).ratio()
        start = line_offsets[index]
        end = start + len(candidate)
        candidates.append((score, start, end, candidate))
    return sorted(candidates, key=lambda item: item[0], reverse=True)


def _near_miss_diff(old_str, candidate):
    return "".join(difflib.unified_diff(
        old_str.splitlines(keepends=True),
        candidate.splitlines(keepends=True),
        fromfile="requested old_str",
        tofile="closest file text",
    ))


def _plan_text_edit(content, edit, rel_path):
    """Resolve one edit entirely in memory, returning (new_content, method, error)."""
    old_str = edit["old_str"]
    new_str = edit.get("new_str", "")
    if not isinstance(old_str, str) or not isinstance(new_str, str):
        return None, None, "old_str and new_str must both be strings."
    if not old_str:
        return None, None, "old_str must not be empty."
    try:
        range_start, range_end, line_range = _line_range_offsets(
            content, edit.get("start_line"), edit.get("end_line")
        )
    except (TypeError, ValueError) as error:
        return None, None, f"invalid line hints: {error}."

    search_content = content[range_start:range_end]
    count = search_content.count(old_str)
    if count > 1:
        return None, None, (
            f"old_str matches {count} times in '{rel_path}'. Include more context to make it unique."
        )
    if count == 1:
        local_start = search_content.index(old_str)
        match_start = range_start + local_start
        match_end = match_start + len(old_str)
        return content[:match_start] + new_str + content[match_end:], "exact", None

    normalized_matches = _normalized_match_spans(search_content, old_str)
    if normalized_matches:
        if len(normalized_matches) > 1:
            return None, None, (
                f"whitespace-normalized old_str matches {len(normalized_matches)} times in "
                f"'{rel_path}'. Include more context to make it unique."
            )
        match_start, match_end = normalized_matches[0]
        match_start += range_start
        match_end += range_start
        return (
            content[:match_start] + new_str + content[match_end:],
            "whitespace-normalized",
            None,
        )

    if line_range and (content.count(old_str) or _normalized_match_spans(content, old_str)):
        return None, None, (
            f"old_str matches in '{rel_path}', but not within the requested line range "
            f"{line_range[0]}-{line_range[1]}. Re-read the file and correct either the line hints or text."
        )

    fuzzy_candidates = _fuzzy_edit_candidates(search_content, old_str)
    if not fuzzy_candidates:
        return None, None, (
            f"old_str not found in '{rel_path}', including after whitespace normalization. "
            "Re-read the file to get current text."
        )
    best = fuzzy_candidates[0]
    next_score = fuzzy_candidates[1][0] if len(fuzzy_candidates) > 1 else 0.0
    near_miss = _near_miss_diff(old_str, best[3])
    if best[0] < FUZZY_EDIT_THRESHOLD:
        return None, None, (
            f"old_str not found in '{rel_path}'. Closest candidate scored {best[0]:.3f}, "
            f"below the fuzzy threshold {FUZZY_EDIT_THRESHOLD:.2f}:\n{near_miss}"
        )
    if best[0] - next_score < FUZZY_EDIT_AMBIGUITY_MARGIN:
        return None, None, (
            f"fuzzy old_str match is ambiguous in '{rel_path}' (top scores "
            f"{best[0]:.3f} and {next_score:.3f}). Include more context. Closest candidate:\n{near_miss}"
        )
    match_start = range_start + best[1]
    match_end = range_start + best[2]
    replacement = new_str
    if best[3].endswith(("\n", "\r")) and not replacement.endswith(("\n", "\r")):
        replacement += "\n"
    return (
        content[:match_start] + replacement + content[match_end:],
        f"fuzzy ({best[0]:.3f} similarity)",
        None,
    )


def _write_temp_replacement(target, content_bytes, mode):
    fd, temp_path = tempfile.mkstemp(prefix=".agent-edit-", dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, mode)
        return temp_path
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _commit_file_updates(plans):
    """Replace planned files with rollback of every committed file on failure."""
    temp_paths = {}
    committed = []
    try:
        # Detect concurrent changes before preparing or replacing any target.
        for target, plan in plans.items():
            with open(target, "rb") as handle:
                if handle.read() != plan["original_bytes"]:
                    return f"file changed after validation: '{plan['rel_path']}'"
            if stat.S_IMODE(os.stat(target).st_mode) != plan["mode"]:
                return f"file permissions changed after validation: '{plan['rel_path']}'"
        for target, plan in plans.items():
            temp_paths[target] = _write_temp_replacement(
                target, plan["new_content"].encode("utf-8"), plan["mode"]
            )
        for target in plans:
            os.replace(temp_paths[target], target)
            del temp_paths[target]
            committed.append(target)
        return None
    except Exception as error:
        rollback_errors = []
        for target in reversed(committed):
            plan = plans[target]
            try:
                rollback_temp = _write_temp_replacement(
                    target, plan["original_bytes"], plan["mode"]
                )
                try:
                    os.replace(rollback_temp, target)
                finally:
                    if os.path.exists(rollback_temp):
                        os.unlink(rollback_temp)
            except Exception as rollback_error:
                rollback_errors.append(f"{plan['rel_path']}: {rollback_error}")
        message = f"commit failed and {len(committed)} previously written file(s) were rolled back: {error}"
        if rollback_errors:
            message = (
                f"commit failed; rollback was incomplete after {len(committed)} file replacement(s): {error}; "
                "ROLLBACK ERRORS: " + "; ".join(rollback_errors)
            )
        return message
    finally:
        for temp_path in temp_paths.values():
            try:
                os.unlink(temp_path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def list_dir(args, repo_root):
    rel_path = args.get("path", ".")
    max_depth = int(args.get("max_depth", 3))
    target = _safe_path(repo_root, rel_path)
    if not os.path.isdir(target):
        return f"ERROR: '{rel_path}' is not a directory."

    files = []
    for path in iter_repo_files(repo_root, target=target, ignore_dirs=IGNORE_DIRS):
        rel_target = os.path.relpath(path, target)
        if rel_target.count(os.sep) <= max_depth:
            files.append(os.path.relpath(path, repo_root))
    lines = sorted(files)
    return "\n".join(lines[:2000]) if lines else "(empty)"


def search_repo(args, repo_root):
    pattern = args["pattern"]
    rel_path = args.get("path", ".")
    file_glob = args.get("file_glob")
    target = _safe_path(repo_root, rel_path)

    if shutil.which("rg"):
        cmd = ["rg", "-n", "--no-heading", "-S", pattern, target]
        if file_glob:
            cmd = ["rg", "-n", "--no-heading", "-S", "-g", file_glob, pattern, target]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        out = result.stdout.strip()
        return out if out else "(no matches)"

    # Fallback: manual grep-like walk (supports basic regex via re.search for consistency with rg)
    matches = []
    try:
        regex = re.compile(pattern)  # Treat pattern as regex like rg
    except re.error:
        regex = None  # fallback to substring
    for fpath in iter_repo_files(repo_root, target=target, ignore_dirs=IGNORE_DIRS):
        if file_glob and not fnmatch.fnmatch(os.path.basename(fpath), file_glob):
            continue
        try:
            with open(fpath, "r", errors="ignore") as f:
                for i, line in enumerate(f, 1):
                    if (regex and regex.search(line)) or (not regex and pattern in line):
                        rel = os.path.relpath(fpath, repo_root)
                        matches.append(f"{rel}:{i}:{line.rstrip()}")
                        if len(matches) >= 500:
                            return "\n".join(matches)
        except (UnicodeDecodeError, IsADirectoryError):
            continue
    return "\n".join(matches) if matches else "(no matches)"


def read_file(args, repo_root):
    rel_path = args["path"]
    start = args.get("start_line")
    end = args.get("end_line")
    target = _safe_path(repo_root, rel_path)
    if not os.path.isfile(target):
        return f"ERROR: '{rel_path}' does not exist."
    with open(target, "r", errors="ignore") as f:
        lines = f.readlines()
    n = len(lines)
    # Clamp to prevent index errors and handle edge cases from model (e.g. start=0)
    start_idx = max(0, int(start) - 1) if start is not None else 0
    end_idx = min(int(end), n) if end is not None else n
    if start_idx >= n or start_idx > end_idx:
        return "(empty slice or start beyond EOF)"
    numbered = [f"{i + start_idx + 1}: {line}" for i, line in enumerate(lines[start_idx:end_idx])]
    return "".join(numbered) if numbered else "(empty file)"


def write_file(args, repo_root):
    rel_path = args["path"]
    content = args["content"]
    overwrite = args.get("overwrite", False)
    target = _safe_path(repo_root, rel_path)
    exists = os.path.exists(target)
    if exists and not overwrite:
        return f"ERROR: '{rel_path}' already exists. Pass overwrite=true to replace it, or use edit_file instead."

    action = f"{'Overwrite' if exists else 'Create'} file '{rel_path}' ({len(content)} chars)"
    if not confirm(action):
        return "DENIED: user declined this write."

    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    try:
        with open(target, "w") as f:
            f.write(content)
    except Exception as e:
        return f"ERROR: failed to write file '{rel_path}': {e}"
    hook_report = run_post_edit_hooks(repo_root, rel_path)
    suffix = f"\nPOST-EDIT HOOKS:\n{hook_report}" if hook_report else ""
    return f"OK: wrote {len(content)} chars to '{rel_path}'.{suffix}"


def edit_file(args, repo_root):
    rel_path = args["path"]
    target = _safe_path(repo_root, rel_path)
    if not os.path.isfile(target):
        return f"ERROR: '{rel_path}' does not exist."

    with open(target, "r") as f:
        content = f.read()
    new_content, match_method, error = _plan_text_edit(content, args, rel_path)
    if error:
        return f"ERROR: {error}"
    diff = "".join(difflib.unified_diff(
        content.splitlines(keepends=True),
        new_content.splitlines(keepends=True),
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
    ))
    if not confirm(f"Edit '{rel_path}' using {match_method} matching:\n{diff}"):
        return "DENIED: user declined this edit."

    try:
        with open(target, "w") as f:
            f.write(new_content)
    except Exception as e:
        return f"ERROR: failed to write edit to '{rel_path}': {e}"
    hook_report = run_post_edit_hooks(repo_root, rel_path)
    suffix = f"\nPOST-EDIT HOOKS:\n{hook_report}" if hook_report else ""
    return f"OK: edited '{rel_path}'.{suffix}"


def edit_files(args, repo_root):
    edits = args.get("edits")
    if not isinstance(edits, list) or not edits:
        return "ERROR: edits must be a non-empty array."

    plans = {}
    methods = []
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            return f"ERROR: edit {index} must be an object; no files were written."
        missing = [key for key in ("path", "old_str", "new_str") if key not in edit]
        if missing:
            return f"ERROR: edit {index} is missing {', '.join(missing)}; no files were written."
        rel_path = edit["path"]
        try:
            target = _safe_path(repo_root, rel_path)
        except (TypeError, ValueError) as error:
            return f"ERROR: edit {index} has an invalid path: {error}; no files were written."
        if not os.path.isfile(target):
            return f"ERROR: edit {index}: '{rel_path}' does not exist; no files were written."
        if os.path.islink(target):
            return f"ERROR: edit {index}: '{rel_path}' is a symlink; atomic replacement is refused."

        if target not in plans:
            try:
                with open(target, "rb") as handle:
                    original_bytes = handle.read()
                original_content = original_bytes.decode("utf-8")
            except (OSError, UnicodeDecodeError) as error:
                return f"ERROR: edit {index}: failed to read UTF-8 file '{rel_path}': {error}; no files were written."
            plans[target] = {
                "rel_path": rel_path,
                "original_bytes": original_bytes,
                "original_content": original_content,
                "new_content": original_content,
                "mode": stat.S_IMODE(os.stat(target).st_mode),
            }

        plan = plans[target]
        new_content, method, error = _plan_text_edit(plan["new_content"], edit, rel_path)
        if error:
            return f"ERROR: edit {index} for '{rel_path}' failed validation: {error}\nNo files were written."
        plan["new_content"] = new_content
        methods.append(f"{index}:{rel_path}={method}")

    changed_plans = {
        target: plan for target, plan in plans.items()
        if plan["new_content"] != plan["original_content"]
    }
    if not changed_plans:
        args["_changed_paths"] = []
        return "OK: all edits validated but produced no content changes."
    args["_changed_paths"] = [plan["rel_path"] for plan in changed_plans.values()]

    diffs = []
    for plan in changed_plans.values():
        diffs.append("".join(difflib.unified_diff(
            plan["original_content"].splitlines(keepends=True),
            plan["new_content"].splitlines(keepends=True),
            fromfile=f"a/{plan['rel_path']}",
            tofile=f"b/{plan['rel_path']}",
        )))
    combined_diff = "\n".join(diff for diff in diffs if diff)
    if not confirm(
        f"Apply {len(edits)} validated edits across {len(changed_plans)} files atomically?\n"
        f"Match methods: {', '.join(methods)}\n{combined_diff}"
    ):
        return "DENIED: user declined the multi-file edit; no files were written."

    commit_error = _commit_file_updates(changed_plans)
    if commit_error:
        return f"ERROR: atomic multi-file edit failed: {commit_error}"

    hook_reports = []
    for plan in changed_plans.values():
        report = run_post_edit_hooks(repo_root, plan["rel_path"])
        if report:
            hook_reports.append(f"{plan['rel_path']}:\n{report}")
    suffix = "\nPOST-EDIT HOOKS (after atomic commit):\n" + "\n".join(hook_reports) if hook_reports else ""
    return f"OK: atomically applied {len(edits)} edits across {len(changed_plans)} files.{suffix}"


def run_shell(args, repo_root):
    command = args["command"]
    if not confirm(f"Run shell command: `{command}`"):
        return "DENIED: user declined this command."
    try:
        result = subprocess.run(
            command, shell=True, cwd=repo_root, capture_output=True, text=True,
            timeout=config.shell_timeout,
        )
        out = f"exit_code: {result.returncode}\nSTDOUT:\n{result.stdout[-4000:]}\nSTDERR:\n{result.stderr[-4000:]}"
        out += f"\n\nGIT DIFF AFTER COMMAND:\n{git_diff({}, repo_root)}"
        return out
    except subprocess.TimeoutExpired:
        return f"ERROR: command timed out after {config.shell_timeout}s."


def run_tests(args, repo_root):
    commands = load_project_commands(repo_root)
    command = args.get("command") or commands.get("test_command", "dotnet test")
    return run_shell({"command": command}, repo_root)


def run_build(args, repo_root):
    commands = load_project_commands(repo_root)
    command = args.get("command") or commands.get("build_command")
    if not command:
        return "ERROR: no build command was provided and AGENTS.md has no agent.build_command setting."
    return run_shell({"command": command}, repo_root)


def git_diff(args, repo_root):
    path = args.get("path")
    cmd = ["git", "diff"] + ([path] if path else [])
    result = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, timeout=30)
    return result.stdout.strip() or "(no changes)"


# semantic_search is registered lazily by agent.py only if an embedding
# deployment is configured — it needs a live client, so its implementation
# is injected at agent construction time via register_semantic_search().
def register_semantic_search(search_fn):
    TOOL_IMPLEMENTATIONS["semantic_search"] = search_fn
    TOOL_SCHEMAS.append({
        "type": "function",
        "function": {
            "name": "semantic_search",
            "description": (
                "Search the repo by meaning rather than exact text — use this when you know "
                "what the code should DO but not the exact names/strings used (e.g. 'where is "
                "checkout payment validation handled'). Complements search_repo, which only "
                "matches literal text. The cached embedding index is warmed at startup and "
                "updated again before each semantic search."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Natural-language description of the code you're looking for."},
                    "top_k": {"type": "integer", "description": "Number of results to return. Default 8."},
                },
                "required": ["query"],
            },
        },
    })


TOOL_IMPLEMENTATIONS = {
    "ask_user": ask_user,
    "list_dir": list_dir,
    "search_repo": search_repo,
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "edit_files": edit_files,
    "run_shell": run_shell,
    "run_tests": run_tests,
    "run_build": run_build,
    "git_diff": git_diff,
    **SKILL_TOOL_IMPLEMENTATIONS,
}


# ---------------------------------------------------------------------------
# JSON schemas for function-calling
# ---------------------------------------------------------------------------

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": (
                "Ask the user one focused question and return their free-text answer. Use sparingly: "
                "only when repository inspection cannot resolve a requirement and guessing could "
                "materially change the result; do not use it for minor choices with safe defaults."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "A concise, decision-oriented question."},
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories under a path in the repo, up to a max depth. Use this first to understand repo structure.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from repo root. Default '.'"},
                    "max_depth": {"type": "integer", "description": "Max directory depth to descend. Default 3."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_repo",
            "description": "Search file contents for a text pattern (like grep/ripgrep) across the repo or a subfolder. Returns file:line:match results.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Text or regex pattern to search for."},
                    "path": {"type": "string", "description": "Relative path to search under. Default '.'"},
                    "file_glob": {"type": "string", "description": "Optional filename glob filter, e.g. '*.cs'"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file's contents with line numbers. Use start_line/end_line to read a slice of a large file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to the file."},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create a new file with the given content, or overwrite an existing one if overwrite=true. Prefer edit_file for modifying existing files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "overwrite": {"type": "boolean", "description": "Set true to replace an existing file. Default false."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace a unique block of text in an existing file. Matching proceeds through exact, horizontal-whitespace-normalized, then conservative fuzzy comparison (minimum 0.85 similarity, with ambiguous near-ties rejected). Optional inclusive line hints constrain every pass and take precedence over text found elsewhere.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_str": {"type": "string"},
                    "new_str": {"type": "string"},
                    "start_line": {"type": "integer", "description": "Optional 1-based first line that may contain the match."},
                    "end_line": {"type": "integer", "description": "Optional 1-based inclusive last line that may contain the match; defaults to start_line."},
                },
                "required": ["path", "old_str", "new_str"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_files",
            "description": (
                "Atomically apply multiple edits after validating every match in memory. Edits to the same file "
                "are applied sequentially to the planned content. Shows one combined multi-file diff, writes only "
                "after confirmation, detects concurrent changes, and rolls back already-replaced files if commit fails."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "edits": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "old_str": {"type": "string"},
                                "new_str": {"type": "string"},
                                "start_line": {"type": "integer"},
                                "end_line": {"type": "integer"},
                            },
                            "required": ["path", "old_str", "new_str"],
                        },
                    },
                },
                "required": ["edits"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run an arbitrary shell command in the repo root (e.g. build, install, ls). Requires user confirmation unless auto-approve is on.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Run the project's test suite. Uses agent.test_command from AGENTS.md when present, otherwise defaults to 'dotnet test'; an explicit command overrides either. Use this to verify a fix before finishing.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Test command to run. Default 'dotnet test'."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_build",
            "description": "Run the project's build. Uses agent.build_command from AGENTS.md unless an explicit command is supplied.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Optional build command overriding AGENTS.md."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Show the current uncommitted git diff, optionally scoped to one path. Use this to review your own changes before declaring done.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    },
] + SKILL_TOOL_SCHEMAS
