"""
Builds a lightweight "repo map" — a bird's-eye index of files and their
top-level symbols (classes, interfaces, functions/methods) — so the model
gets structural awareness of a large repo without having to read_file
every single thing to find where things live.

This is regex-based on purpose (no ctags/LSP dependency to install), tuned
for the languages in your stack: C#, TypeScript/TSX, JavaScript, Python.
It's approximate, not a real parser — good enough to point the model at
the right file, not a substitute for read_file.
"""

import os
import re

from repo_files import iter_repo_files

IGNORE_DIRS = {".git", "node_modules", "bin", "obj", "__pycache__", ".venv", "venv", "dist", "build", ".agent_cache"}
MAX_FILE_BYTES = 300_000  # skip huge generated files

LANGUAGE_PATTERNS = {
    ".cs": [
        re.compile(r"^\s*(?:public|private|protected|internal)?\s*(?:static\s+)?(?:partial\s+)?(class|interface|record|struct)\s+(\w+)"),
        re.compile(r"^\s*(?:public|private|protected|internal)\s+(?:static\s+|async\s+|override\s+|virtual\s+)*[\w<>\[\],\s]+\s+(\w+)\s*\("),
    ],
    ".ts": [
        re.compile(r"^\s*export\s+(?:default\s+)?(class|interface|function|const|type)\s+(\w+)"),
        re.compile(r"^\s*(?:public|private)?\s*(?:async\s+)?(\w+)\s*\([^)]*\)\s*[:{]"),
    ],
    ".tsx": None,  # reuse .ts patterns below
    ".js": [
        re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:class|function)\s+(\w+)"),
        re.compile(r"^\s*const\s+(\w+)\s*=\s*(?:\(.*\)\s*=>|function)"),
    ],
    ".jsx": None,  # reuse .js patterns below
    ".py": [
        re.compile(r"^(class)\s+(\w+)"),
        re.compile(r"^(?:async\s+)?def\s+(\w+)"),
    ],
}
LANGUAGE_PATTERNS[".tsx"] = LANGUAGE_PATTERNS[".ts"]
LANGUAGE_PATTERNS[".jsx"] = LANGUAGE_PATTERNS[".js"]

IMPORT_PATTERNS = {
    ".cs": [
        re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?(?:\w+\s*=\s*)?([\w.]+)\s*;"),
    ],
    ".ts": [
        re.compile(r"^\s*(?:import|export)\b.*?\bfrom\s+['\"]([^'\"]+)['\"]"),
        re.compile(r"^\s*import\s+['\"]([^'\"]+)['\"]"),
        re.compile(r"\brequire\(\s*['\"]([^'\"]+)['\"]\s*\)"),
        re.compile(r"\bimport\(\s*['\"]([^'\"]+)['\"]\s*\)"),
    ],
    ".js": None,
    ".py": [
        re.compile(r"^\s*from\s+([.\w]+)\s+import\s+"),
        re.compile(r"^\s*import\s+([\w.]+)"),
    ],
}
IMPORT_PATTERNS[".tsx"] = IMPORT_PATTERNS[".ts"]
IMPORT_PATTERNS[".js"] = IMPORT_PATTERNS[".ts"]
IMPORT_PATTERNS[".jsx"] = IMPORT_PATTERNS[".ts"]


def _extract_symbols(filepath, ext):
    patterns = LANGUAGE_PATTERNS.get(ext)
    if not patterns:
        return []
    symbols = []
    try:
        with open(filepath, "r", errors="ignore") as f:
            for i, line in enumerate(f, 1):
                for pat in patterns:
                    m = pat.search(line)
                    if m:
                        name = m.group(m.lastindex)
                        symbols.append((i, line.strip()[:100]))
                        break
    except (UnicodeDecodeError, PermissionError):
        pass
    return symbols


def _extract_imports(filepath, ext):
    patterns = IMPORT_PATTERNS.get(ext) or []
    imports = []
    seen = set()
    try:
        with open(filepath, "r", errors="ignore") as handle:
            for line in handle:
                for pattern in patterns:
                    match = pattern.search(line)
                    if match:
                        dependency = match.group(1)
                        if dependency not in seen:
                            seen.add(dependency)
                            imports.append(dependency)
                        break
    except (UnicodeDecodeError, PermissionError):
        pass
    return imports


def build_repo_map(repo_root: str, max_files: int = 2000, max_symbols_per_file: int = 40) -> str:
    """
    Returns a compact text map like:

        src/OrderService.cs
          12: public class OrderService
          34: public async Task<Order> ValidateCheckout(...)
        src/components/Cart.tsx
          8: export function Cart(...)
    """
    lines = []
    file_count = 0

    for fpath in sorted(iter_repo_files(repo_root, ignore_dirs=IGNORE_DIRS)):
        ext = os.path.splitext(fpath)[1]
        if ext not in LANGUAGE_PATTERNS:
            continue
        try:
            if os.path.getsize(fpath) > MAX_FILE_BYTES:
                continue
        except OSError:
            continue

        symbols = _extract_symbols(fpath, ext)
        imports = _extract_imports(fpath, ext)
        if not symbols and not imports:
            continue

        rel = os.path.relpath(fpath, repo_root)
        lines.append(rel)
        if imports:
            shown = ", ".join(imports[:12])
            suffix = f" (+{len(imports) - 12} more)" if len(imports) > 12 else ""
            lines.append(f"  imports -> {shown}{suffix}")
        for lineno, text in symbols[:max_symbols_per_file]:
            lines.append(f"  {lineno}: {text}")
        if len(symbols) > max_symbols_per_file:
            lines.append(f"  ... ({len(symbols) - max_symbols_per_file} more symbols truncated)")

        file_count += 1
        if file_count >= max_files:
            lines.append(f"\n[repo map truncated at {max_files} files — use search_repo/list_dir for the rest]")
            return "\n".join(lines)

    return "\n".join(lines) if lines else "(no recognized source files found for repo map)"


def get_repo_map_summary(repo_root: str, max_chars: int = 8000, max_files: int = 2000) -> str:
    """Same as build_repo_map but hard-capped in characters for safe system-prompt injection."""
    full = build_repo_map(repo_root, max_files=max_files)
    if len(full) <= max_chars:
        return full
    return full[:max_chars] + f"\n[... truncated, {len(full) - max_chars} more chars — use list_dir/search_repo to explore further]"
