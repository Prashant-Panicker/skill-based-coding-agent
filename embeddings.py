"""
Embeddings-based semantic search — a second search tool alongside grep,
for queries like "where do we validate a payment" where the exact string
isn't known. Uses your Azure OpenAI embeddings deployment.

Index is cached to disk at <repo_root>/.agent_cache/embeddings_index.json,
keyed by (relative path, mtime, chunk range), so re-running on an unchanged
repo doesn't re-embed everything — only new/changed files get re-embedded.

Requires AZURE_OPENAI_EMBEDDING_DEPLOYMENT to be set. If it's not set,
semantic_search is simply not registered as a tool (see tools.py).
"""

import os
import json
import math

from repo_files import iter_repo_files

IGNORE_DIRS = {".git", "node_modules", "bin", "obj", "__pycache__", ".venv", "venv", "dist", "build", ".agent_cache"}
SOURCE_EXTS = {".cs", ".ts", ".tsx", ".js", ".jsx", ".py", ".java", ".go", ".sql", ".razor", ".cshtml"}
MAX_FILE_BYTES = 300_000
CHUNK_LINES = 60
CHUNK_OVERLAP = 10
CACHE_DIR = ".agent_cache"
CACHE_FILE = "embeddings_index.json"


def _chunk_file(filepath, repo_root):
    rel = os.path.relpath(filepath, repo_root)
    try:
        with open(filepath, "r", errors="ignore") as f:
            lines = f.readlines()
    except (UnicodeDecodeError, PermissionError):
        return []
    chunks = []
    i = 0
    while i < len(lines):
        end = min(i + CHUNK_LINES, len(lines))
        text = "".join(lines[i:end])
        if text.strip():
            chunks.append({"path": rel, "start_line": i + 1, "end_line": end, "text": text})
        if end == len(lines):
            break
        i += CHUNK_LINES - CHUNK_OVERLAP
    return chunks


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class EmbeddingIndex:
    def __init__(self, repo_root, client, embedding_deployment):
        self.repo_root = repo_root
        self.client = client
        self.embedding_deployment = embedding_deployment
        self.cache_path = os.path.join(repo_root, CACHE_DIR, CACHE_FILE)
        self.entries = []  # list of {path, start_line, end_line, mtime, text, vector}
        self._load_cache()

    def _load_cache(self):
        if os.path.isfile(self.cache_path):
            try:
                with open(self.cache_path, "r") as f:
                    self.entries = json.load(f)
            except (json.JSONDecodeError, OSError):
                self.entries = []

    def _save_cache(self):
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        with open(self.cache_path, "w") as f:
            json.dump(self.entries, f)

    def _embed_batch(self, texts):
        resp = self.client.embeddings.create(model=self.embedding_deployment, input=texts)
        return [d.embedding for d in resp.data]

    def build_or_update(self, max_files=3000, progress=True):
        """Re-embeds only files that are new or changed since the last build."""
        cached_by_path_mtime = {(e["path"], e["mtime"]) for e in self.entries}
        kept_entries = []
        to_embed_chunks = []

        current_files = []
        file_count = 0
        for fpath in iter_repo_files(self.repo_root, ignore_dirs=IGNORE_DIRS):
            ext = os.path.splitext(fpath)[1]
            if ext not in SOURCE_EXTS:
                continue
            try:
                size = os.path.getsize(fpath)
                mtime = os.path.getmtime(fpath)
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                continue
            current_files.append((fpath, mtime))
            file_count += 1
            if file_count >= max_files:
                break

        current_paths = set()
        for fpath, mtime in current_files:
            rel = os.path.relpath(fpath, self.repo_root)
            current_paths.add(rel)
            if (rel, mtime) in cached_by_path_mtime:
                # unchanged — keep existing cached entries for this path
                kept_entries.extend(e for e in self.entries if e["path"] == rel and e["mtime"] == mtime)
            else:
                for chunk in _chunk_file(fpath, self.repo_root):
                    chunk["mtime"] = mtime
                    to_embed_chunks.append(chunk)

        if progress and to_embed_chunks:
            print(f"[semantic index] embedding {len(to_embed_chunks)} changed/new chunks...")

        BATCH = 96
        for i in range(0, len(to_embed_chunks), BATCH):
            batch = to_embed_chunks[i:i + BATCH]
            vectors = self._embed_batch([c["text"] for c in batch])
            for c, v in zip(batch, vectors):
                c["vector"] = v
                kept_entries.append(c)

        # drop entries for files that no longer exist
        self.entries = [e for e in kept_entries if e["path"] in current_paths]
        self._save_cache()

    def search(self, query, top_k=8):
        if not self.entries:
            return []
        query_vec = self._embed_batch([query])[0]
        scored = [(_cosine(query_vec, e["vector"]), e) for e in self.entries]
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:top_k]


def format_results(scored):
    if not scored:
        return "(no index built yet, or no matches — semantic_search builds/updates the index on first call, which may take a moment on a large repo)"
    lines = []
    for score, e in scored:
        lines.append(f"{e['path']}:{e['start_line']}-{e['end_line']}  (score {score:.3f})")
        snippet = e["text"].strip().splitlines()
        lines.append("  " + "\n  ".join(snippet[:6]))
    return "\n".join(lines)
