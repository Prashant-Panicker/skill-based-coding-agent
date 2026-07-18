"""
"Skills" for the coding agent: bundled best-practice / code-review reference
docs for the stacks this agent is most often used on (.NET 8+, React 18+,
Angular 18+, Node.js 20+, Abyss Design System), plus a git CLI reference — and a `fetch_url` tool
so the model can pull current information straight from the internet (docs
sites, release notes, a package's README) via `curl` when the bundled docs
aren't enough or might be stale.

Two tools are exposed to the model:
  - list_skills  — see what's available, bundled + (optionally) repo-local.
  - load_skill   — read one skill doc in full.
  - fetch_url    — curl a URL and get back cleaned, truncated text.

Bundled skills live in ./skills/*.md next to this file. Repo-local skills
(optional) can live under <repo_root>/.agent_skills/*.md so a team can add
their own house-style conventions without touching this codebase; both are
merged, with repo-local names winning on collision.
"""

import os
import json
import re
import subprocess
import tempfile
import time
from urllib.parse import urlparse, urljoin

from config import config
from repo_files import iter_repo_files

SKILLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
REPO_LOCAL_SKILLS_DIRNAME = ".agent_skills"
FETCH_CACHE_TTL_SECONDS = 300
_FETCH_CACHE = {}

# fetch_url is locked to known software-development knowledge-base domains —
# official framework/runtime docs, package registries, source hosting, and
# the two general reference sites almost every developer ends up on — rather
# than being a general-purpose browser. Subdomains of any entry are allowed
# (e.g. "learn.microsoft.com" also covers "docs.learn.microsoft.com").
# Override entirely with AGENT_FETCH_ALLOWED_DOMAINS, or extend it with
# AGENT_FETCH_EXTRA_DOMAINS (see config.py).
DEFAULT_FETCH_ALLOWED_DOMAINS = [
    # .NET / C# / Azure
    "learn.microsoft.com",
    "docs.microsoft.com",
    "devblogs.microsoft.com",
    "dotnet.microsoft.com",
    "azure.microsoft.com",
    # React / JS ecosystem
    "react.dev",
    "developer.mozilla.org",
    "web.dev",
    "typescriptlang.org",
    # Angular
    "angular.dev",
    "angular.io",
    # Node.js
    "nodejs.org",
    # Package registries / source hosting
    "npmjs.com",
    "www.npmjs.com",
    "github.com",
    "raw.githubusercontent.com",
    "gist.githubusercontent.com",
    "docs.github.com",
    "pypi.org",
    "nuget.org",
    "www.nuget.org",
    # Git
    "git-scm.com",
    # Cloud platforms commonly paired with these stacks
    "docs.aws.amazon.com",
    "cloud.google.com",
    # General developer reference / Q&A
    "stackoverflow.com",
    "w3.org",
    # Internal Abyss Design System documentation
    "abyss.uhc.com",
]


def _fetch_allowed_domains():
    if config.fetch_allowed_domains_override is not None:
        return config.fetch_allowed_domains_override
    return DEFAULT_FETCH_ALLOWED_DOMAINS + config.fetch_extra_domains


def _host_allowed(url):
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False, host
    for domain in _fetch_allowed_domains():
        if host == domain or host.endswith("." + domain):
            return True, host
    return False, host

# name -> (filename, short description shown in list_skills)
BUNDLED_SKILLS = {
    "abyss_best_practices": (
        "abyss_best_practices.md",
        "Abyss Design System workflow for documented Web/Mobile components, tokens, forms, accessibility, and theming.",
    ),
    "dotnet_best_practices": (
        "dotnet_best_practices.md",
        ".NET 8+/ASP.NET Core engineering best practices (API design, async, EF Core, DI, security, testing).",
    ),
    "react_best_practices": (
        "react_best_practices.md",
        "React 18+/TypeScript best practices (hooks, state, performance, accessibility, testing).",
    ),
    "angular_best_practices": (
        "angular_best_practices.md",
        "Angular 18+ best practices (standalone APIs, signals, control flow, RxJS, forms, testing).",
    ),
    "nodejs_best_practices": (
        "nodejs_best_practices.md",
        "Node.js 20+ backend best practices (async patterns, security, package hygiene, observability).",
    ),
    "code_review_dotnet": (
        "code_review_dotnet.md",
        "Code review checklist for .NET/C# diffs.",
    ),
    "code_review_react": (
        "code_review_react.md",
        "Code review checklist for React/TypeScript diffs.",
    ),
    "code_review_angular": (
        "code_review_angular.md",
        "Code review checklist for Angular diffs.",
    ),
    "code_review_nodejs": (
        "code_review_nodejs.md",
        "Code review checklist for Node.js diffs.",
    ),
    "git_cli_best_practices": (
        "git_cli_best_practices.md",
        "Git CLI usage: inspecting history, committing, branching, and which commands need extra caution.",
    ),
}

SKILL_GROUPS = {
    "dotnet": {"dotnet_best_practices", "code_review_dotnet"},
    "react": {"react_best_practices", "code_review_react"},
    "angular": {"angular_best_practices", "code_review_angular"},
    "nodejs": {"nodejs_best_practices", "code_review_nodejs"},
    "abyss": {"abyss_best_practices"},
    "git": {"git_cli_best_practices"},
}
NODE_BACKEND_PACKAGES = {
    "express", "fastify", "koa", "hapi", "@hapi/hapi", "@nestjs/core",
    "next", "nuxt", "socket.io", "apollo-server", "@apollo/server",
}


def _is_git_repo(repo_root):
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False


def detect_repo_technologies(repo_root):
    """Detect only stacks for which bundled guidance is relevant."""
    technologies = set()
    package_files = []
    for path in iter_repo_files(repo_root, ignore_dirs={".git", "node_modules", "bin", "obj", "__pycache__", ".venv", "venv", "dist", "build"}):
        name = os.path.basename(path)
        extension = os.path.splitext(name)[1].lower()
        if extension == ".cs" or name.endswith((".csproj", ".sln")):
            technologies.add("dotnet")
        if name == "package.json":
            package_files.append(path)

    for package_path in package_files:
        try:
            with open(package_path, "r", errors="ignore") as handle:
                package = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        dependencies = {
            **package.get("dependencies", {}),
            **package.get("devDependencies", {}),
            **package.get("peerDependencies", {}),
        }
        names = set(dependencies)
        has_react = "react" in names or "react-dom" in names
        has_angular = "@angular/core" in names
        has_abyss = "@uhg-abyss/web" in names or "@uhg-abyss/mobile" in names
        if has_react:
            technologies.add("react")
        if has_angular:
            technologies.add("angular")
        if has_abyss:
            technologies.add("abyss")
        if names & NODE_BACKEND_PACKAGES or not (has_react or has_angular or has_abyss):
            technologies.add("nodejs")

    if _is_git_repo(repo_root):
        technologies.add("git")
    return technologies


def relevant_bundled_skills(repo_root):
    names = set()
    for technology in detect_repo_technologies(repo_root):
        names.update(SKILL_GROUPS[technology])
    return names


def _repo_local_skills(repo_root):
    """Discover *.md skill files under <repo_root>/.agent_skills, if present."""
    found = {}
    local_dir = os.path.join(repo_root, REPO_LOCAL_SKILLS_DIRNAME)
    if os.path.isdir(local_dir):
        for fname in sorted(os.listdir(local_dir)):
            if fname.endswith(".md"):
                name = fname[:-3]
                found[name] = (os.path.join(local_dir, fname), "(repo-local skill)")
    return found


def list_skills(args, repo_root):
    relevant = relevant_bundled_skills(repo_root)
    lines = ["Relevant bundled skills detected for this repository:"]
    for name, (_, desc) in sorted(BUNDLED_SKILLS.items()):
        if name not in relevant:
            continue
        lines.append(f"  - {name}: {desc}")
    if not relevant:
        lines.append("  (none detected)")

    local = _repo_local_skills(repo_root)
    if local:
        lines.append(f"\nRepo-local skills (from {REPO_LOCAL_SKILLS_DIRNAME}/):")
        for name, (_, desc) in sorted(local.items()):
            lines.append(f"  - {name}: {desc}")

    lines.append(
        "\nUse load_skill with one of these names before writing or reviewing code in the "
        "relevant stack. If you need information newer than what's bundled here (a new API, "
        "a package's current version), use fetch_url against the official docs instead of "
        "guessing — fetch_url is restricted to: " + ", ".join(_fetch_allowed_domains()) + "."
    )
    return "\n".join(lines)


def load_skill(args, repo_root):
    name = args["name"]

    local = _repo_local_skills(repo_root)
    if name in local:
        path, _ = local[name]
    elif name in BUNDLED_SKILLS and name in relevant_bundled_skills(repo_root):
        path = os.path.join(SKILLS_DIR, BUNDLED_SKILLS[name][0])
    elif name in BUNDLED_SKILLS:
        available = ", ".join(sorted(relevant_bundled_skills(repo_root) | set(local))) or "(none)"
        return f"ERROR: skill '{name}' is not relevant to the detected repository stacks. Available: {available}"
    else:
        available = ", ".join(sorted(relevant_bundled_skills(repo_root) | set(local)))
        return f"ERROR: no skill named '{name}'. Available: {available}"

    try:
        with open(path, "r", errors="ignore") as f:
            return f.read()
    except OSError as e:
        return f"ERROR: failed to read skill '{name}': {e}"


_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_ANY_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"[ \t]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


def _strip_html(text):
    """Crude HTML->text: drop script/style blocks, strip remaining tags,
    collapse whitespace. Not a real HTML parser — good enough to make a
    docs page readable to the model without pulling in an extra dependency.
    """
    text = _TAG_RE.sub(" ", text)
    text = _ANY_TAG_RE.sub(" ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    text = _WHITESPACE_RE.sub(" ", text)
    text = _BLANK_LINES_RE.sub("\n\n", text)
    return text.strip()


def fetch_url(args, repo_root):
    """
    Fetch a URL with curl and return cleaned, size-capped text. Intended for
    pulling current best-practice info (official docs, release notes, a
    package README) that may be newer than this agent's bundled skill docs
    or its own training data — NOT a general browser replacement.

    Safety notes:
    - Only http(s) schemes are allowed.
    - Only hosts on the software-development knowledge-base allowlist are
      allowed (see DEFAULT_FETCH_ALLOWED_DOMAINS above) — this is not a
      general-purpose browser.
    - Response body is capped (config.fetch_max_bytes) before it ever reaches
      the model, to avoid blowing up context on a large page.
    - Runs curl as an argument list (no shell=True), so the URL can't break
      out into an arbitrary shell command.
    - Still counts as outbound network access — if this agent is running
      with network egress disabled/restricted, this tool will simply fail;
      that's expected in locked-down environments.
    """
    url = args["url"]
    raw = args.get("raw", False)

    if not re.match(r"^https?://", url, re.IGNORECASE):
        return "ERROR: only http:// and https:// URLs are allowed."

    allowed, host = _host_allowed(url)
    if not allowed:
        allowed_list = ", ".join(_fetch_allowed_domains())
        return (
            f"ERROR: '{host or url}' is not on the fetch_url allowlist. "
            f"Allowed domains: {allowed_list}. "
            "If this task genuinely needs another domain, tell the user which one and why "
            "so they can add it via AGENT_FETCH_EXTRA_DOMAINS — don't try to work around this."
        )

    now = time.monotonic()
    cached = _FETCH_CACHE.get(url)
    if cached and now - cached[0] < FETCH_CACHE_TTL_SECONDS:
        body = cached[1]
    else:
        body, error = _fetch_with_validated_redirects(url)
        if error:
            return error
        _FETCH_CACHE[url] = (now, body)
    if not body:
        return "(empty response)"

    truncated = False
    if len(body) > config.fetch_max_bytes:
        body = body[: config.fetch_max_bytes]
        truncated = True

    if not raw:
        body = _strip_html(body)
        if len(body) > config.fetch_max_bytes:
            body = body[: config.fetch_max_bytes]
            truncated = True

    if truncated:
        body += f"\n\n[truncated to {config.fetch_max_bytes} chars — refine the URL/query for more specific content if needed]"

    return body


_STATUS_LINE_RE = re.compile(r"^HTTP/\S+\s+(\d+)", re.IGNORECASE)
_LOCATION_RE = re.compile(r"^location:\s*(.+)$", re.IGNORECASE)


def _fetch_with_validated_redirects(url, max_redirects=5):
    """
    Fetches a URL WITHOUT letting curl auto-follow redirects (`-L`), because
    a redirect can land on a host outside the allowlist. Instead this
    manually follows redirects one hop at a time, re-checking every
    intermediate URL against `_host_allowed` before continuing — an
    allowlisted docs page that 302s to a tracking/CDN/off-allowlist domain
    gets stopped rather than silently fetched.
    Returns (body_text_or_None, error_message_or_None).
    """
    current_url = url
    for _ in range(max_redirects + 1):
        allowed, host = _host_allowed(current_url)
        if not allowed:
            allowed_list = ", ".join(_fetch_allowed_domains())
            return None, (
                f"ERROR: redirected to '{host or current_url}', which is not on the fetch_url "
                f"allowlist. Allowed domains: {allowed_list}."
            )

        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            body_path = tmp.name
        try:
            result = subprocess.run(
                [
                    "curl",
                    "-s",  # silent, no -L: we handle redirects ourselves
                    "-D", "-",  # headers to stdout, body goes to -o file below
                    "-o", body_path,
                    "--max-time", str(config.fetch_timeout),
                    "--max-filesize", str(config.fetch_max_bytes * 4),
                    "-A", "azure-code-agent/1.0 (+skills fetch_url tool)",
                    current_url,
                ],
                capture_output=True,
                text=True,
                timeout=config.fetch_timeout + 5,
            )
            if result.returncode != 0:
                stderr = (result.stderr or "").strip()
                return None, f"ERROR: curl exited with code {result.returncode}. {stderr}"

            status = None
            location = None
            for line in result.stdout.splitlines():
                m = _STATUS_LINE_RE.match(line)
                if m:
                    status = int(m.group(1))
                    location = None  # reset on each status line (through redirect chains curl itself didn't follow, only one here)
                    continue
                m = _LOCATION_RE.match(line)
                if m:
                    location = m.group(1).strip()

            with open(body_path, "r", errors="ignore") as f:
                body = f.read()
        except subprocess.TimeoutExpired:
            return None, f"ERROR: fetch timed out after {config.fetch_timeout}s."
        except FileNotFoundError:
            return None, "ERROR: curl is not available in this environment."
        finally:
            try:
                os.unlink(body_path)
            except OSError:
                pass

        if status is not None and 300 <= status < 400 and location:
            current_url = urljoin(current_url, location)
            continue

        return body, None

    return None, f"ERROR: too many redirects (>{max_redirects})."


SKILL_TOOL_IMPLEMENTATIONS = {
    "list_skills": list_skills,
    "load_skill": load_skill,
    "fetch_url": fetch_url,
}

SKILL_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": (
                "List repository-relevant 'skills' — detected bundled best-practice and code-review reference docs "
                "for .NET, React, Angular, Node.js, Abyss Design System, and git CLI usage, plus any repo-local skills "
                "under .agent_skills/. Call this when the task involves writing, reviewing, or "
                "refactoring code in one of these stacks, or when you need to decide how to use git."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_skill",
            "description": (
                "Load the full text of one skill by name (see list_skills for names). Read the "
                "relevant best-practice or code-review skill before writing new code or reviewing "
                "a diff in that stack, and the git skill before running non-trivial git commands."
            ),
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Skill name, e.g. 'react_best_practices'."}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": (
                "Fetch a URL over the internet with curl and return cleaned text (HTML tags "
                "stripped, size-capped). Use this to pull current best practices, release notes, "
                "or a package's docs when the bundled skills might be stale or don't cover "
                "something version-specific. Restricted to a fixed allowlist of software-"
                "development knowledge-base domains (e.g. learn.microsoft.com, react.dev, "
                "angular.dev, nodejs.org, npmjs.com, github.com, developer.mozilla.org, "
                "stackoverflow.com) — call list_skills or just try the URL to see the current "
                "list if a fetch is rejected. Not a general browser — for exploring a site, fetch "
                "its docs index page first, then fetch the specific page it links to."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full http(s) URL to fetch. Must be on the allowlisted domains."},
                    "raw": {
                        "type": "boolean",
                        "description": "If true, skip HTML-tag stripping and return the raw response body. Default false.",
                    },
                },
                "required": ["url"],
            },
        },
    },
]
