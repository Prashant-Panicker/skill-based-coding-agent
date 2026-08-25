# Skill-Guided Coding Agent

A self-contained CLI coding agent that uses Azure OpenAI Foundry to map,
search, test, and edit a local repository. Repository-aware skills guide the
work, while checkpoints, explicit approvals, bounded tools, and post-edit
checks keep changes reviewable.

Semantic search is an optional embedding-backed tool enabled by an Azure
embedding deployment; exact repository search remains available without it.

## How it works

1. You authenticate once — either set `AZURE_OPENAI_API_KEY`, or run
   `az login` (Azure AD) as you likely already do.
2. `main.py` starts an agent loop: your task goes to the model along with
   tool definitions (`tools.py`).
3. The model decides which tools to call — `list_dir`, `search_repo`,
   `read_file`, `edit_file`, `edit_files`, `write_file`, `run_shell`, `run_tests`, `run_build`,
   `git_diff`, `list_skills`, `load_skill`, `fetch_url` — and the loop
   executes them locally and feeds results back.
4. This repeats until the model responds with a plain-text summary instead
   of another tool call.
5. Edits, writes, and shell commands ask for a `y/N` confirmation by default.
   Pass `--auto-approve` to skip that (do this only in a repo you don't
   mind the model touching freely, ideally with a clean git state so you
   can just `git checkout .` if it goes wrong). At any confirmation prompt,
   enter `a` to approve the current action and automatically approve all
   remaining confirmations for that process only.

After the first task completes, the process stays open as an interactive
session and reuses the same agent conversation. Enter another task, `/diff`
to inspect current changes, `/restore` to restore the latest pre-task
checkpoint, or `/exit`/`/quit` to leave. Starting without a task opens the
same prompt immediately. Ctrl+C and EOF exit cleanly.

## Setup

Install dependencies, then configure the agent with environment variables.
The quickest way is to copy the template and edit it:

```bash
pip install -r requirements.txt
cp .env.example .env   # then edit .env with your values
```

`config.py` reads every setting from the environment (no values are
hardcoded). You can either export the variables in your shell or keep them in
`.env` and source it. The real `.env` is git-ignored; only `.env.example`
(placeholders only) is committed.

### Required settings

```bash
export AZURE_OPENAI_ENDPOINT="https://<your-resource>.openai.azure.com"
export AZURE_OPENAI_DEPLOYMENT="<your-deployment-name>"   # not the base model name
```

### Authentication — choose one

**Option A — API key.** If `AZURE_OPENAI_API_KEY` is set, the agent uses it
and it takes precedence over Azure AD. The key is never logged, printed, or
committed:

```bash
export AZURE_OPENAI_API_KEY="<your-azure-openai-api-key>"
```

**Option B — Azure AD via `az login` (default fallback).** Leave
`AZURE_OPENAI_API_KEY` unset and sign in once; the agent authenticates as you
through `DefaultAzureCredential`:

```bash
az login
```

Your Azure AD identity needs the **Cognitive Services OpenAI User** (or
Contributor) role on the Azure OpenAI resource for token-based auth to work.
On startup the agent prints which method is in use (`api-key` or `azure-ad`).

### Optional settings

```bash
export AZURE_OPENAI_API_VERSION="2024-10-21"
export AGENT_MAX_TURNS=25
export AGENT_MAX_OUTPUT_TOKENS=30000  # per model turn; adjust for task/model/cost needs
export AGENT_SHELL_TIMEOUT=60
export AGENT_REQUEST_TIMEOUT=1800   # seconds to wait for one model response, for slow/reasoning models

# optional — enables the semantic_search tool for large repos:
export AZURE_OPENAI_EMBEDDING_DEPLOYMENT="<your-embedding-deployment-name>"
export AGENT_REPO_MAP_MAX_FILES=2000
export AGENT_REPO_MAP_MAX_CHARS=8000
export AGENT_CONTEXT_KEEP_FULL=8    # how many tool results stay un-trimmed in context
export AGENT_INPUT_COST_PER_1M=0    # your Azure deployment's input-token price
export AGENT_OUTPUT_COST_PER_1M=0   # your Azure deployment's output-token price

# optional — tune the fetch_url skill tool (see "Skills" below):
export AGENT_FETCH_TIMEOUT=20            # seconds before a fetch is killed
export AGENT_FETCH_MAX_CHARS=15000       # max chars of a fetched page kept before truncation
export AGENT_FETCH_ALLOWED_DOMAINS=""    # comma-separated — REPLACES the default domain allowlist
export AGENT_FETCH_EXTRA_DOMAINS=""      # comma-separated — ADDS to the default domain allowlist
```

See `.env.example` for the full list of settings with placeholder values.

## Large-repo features

- **Repo map** (`repo_map.py`) — a regex-extracted symbol index (classes,
  interfaces, functions/methods) across the repo, built once at startup
  and injected into the system prompt. Gives the model a bird's-eye view
  so it doesn't have to blindly `read_file` its way around a big codebase.
  It's approximate, not a real parser — the model is instructed to always
  `read_file` to confirm before editing anything the map points at.
  Covers `.cs`, `.ts`/`.tsx`, `.js`/`.jsx`, `.py` out of the box; add a
  pattern to `LANGUAGE_PATTERNS` in `repo_map.py` for other languages. It also
  extracts compact `imports -> ...` dependency edges for C#, TypeScript/JS,
  and Python so related files and external dependencies are visible up front.

- **semantic_search** (`embeddings.py`) — a second search tool alongside
  `search_repo`, for "find the code that does X" queries where you don't
  know the exact string used. Requires
  `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` to be set (e.g. a
  `text-embedding-3-large` deployment); if it's not set, this tool simply
  isn't registered. The index is cached on disk at
  `<repo>/.agent_cache/embeddings_index.json`, keyed by file path + mtime,
  so re-running on an unchanged repo only re-embeds files that actually
  changed. First run on a large repo will take a while to embed
  everything — subsequent runs are fast.

- **Context trimming** — only the last `AGENT_CONTEXT_KEEP_FULL` tool
  results (default 8) are kept in full in the running conversation; older
  ones collapse to a one-line placeholder. This stops long sessions on
  large repos from silently filling up the context window with file reads
  that are no longer relevant. If the model needs that content again, it
  just re-calls the tool.

- **Git-aware file walking** — repository maps, semantic indexing, directory
  listings, and fallback content searches use `git ls-files` so ignored files
  stay out of model context. Non-Git directories retain the existing walk.

- **Repository rules and commands** — an `AGENTS.md` at the repository root is
  appended to the system prompt, with repository rules taking precedence over
  bundled skills. It can also declare default commands as plain lines:

  ```text
  agent.test_command: npm test
  agent.build_command: npm run build
  agent.format_command: npx prettier --write {path}
  agent.lint_command: npx eslint {path}
  ```

  `run_tests` and `run_build` use their configured defaults when the model does
  not pass an explicit command; both commands are also included in startup guidance.
  Explicit format/lint hooks support a `{path}` placeholder; when omitted,
  the safely quoted edited path is appended.

- **Post-edit checks** — after a successful edit or write, the agent runs
  file-scoped formatting before linting. `AGENTS.md` hooks take precedence;
  otherwise it conservatively detects already-installed Prettier/ESLint,
  configured Ruff, or a .NET project. Failures are returned to the model and
  do not silently undo the edit.

- **Atomic multi-file edits** — `edit_files` validates every requested match
  against in-memory planned content before touching disk. Multiple edits to
  one file run sequentially, one combined unified diff is confirmed, and
  same-directory temporary files preserve permissions during replacement.
  Concurrent changes abort the commit; a mid-commit filesystem failure rolls
  every previously replaced file back to its original bytes. Symlinks are
  refused. Post-edit hooks run only after the atomic commit and are reported
  separately because external commands are outside the file transaction.
  Automatic discovery walks upward from the edited file, so nested monorepo
  projects use their nearest `package.json`, `pyproject.toml`, or .NET project.

- **Pre-task checkpoints** — every task creates a non-mutating checkpoint.
  In an established Git repository this includes a `git stash create` object;
  a temporary shadow snapshot also preserves untracked files and covers
  unborn or non-Git repositories. Tracked and non-ignored untracked Git files
  are included even under generated-looking directory names. `/restore`
  restores the exact captured pre-task state after confirmation, including
  pre-existing dirty files.

- **Session telemetry** — every model turn logs input/output/total tokens.
  Estimated cost is logged when both deployment-specific price variables are
  configured. The agent also tracks up to 20 recently edited or written files,
  prints them each turn, and injects the list into the model context.

## Skills — best-practice & code-review references, plus internet lookups

Three tools (`skills.py`) give the agent a curated engineering baseline
instead of relying only on its own training data:

- **`list_skills`** — shows every available skill: bundled `.md` docs under
  `skills/` covering .NET 8+, React 18+, Angular 18+, Node.js 20+ (both a
  "best practices" doc and a "code review" checklist for each), and a git
  CLI reference. An Abyss Design System skill detects Web/Mobile packages and
  consults the current official Abyss documentation index before using component
  APIs. The agent also picks up repo-local skills the team adds under
  `<repo>/.agent_skills/*.md` — these take precedence on a name collision,
  so a project can override or extend the generic guidance with its own
  house style. Unlike `.agent_cache/` (see `GITIGNORE_SNIPPET.txt`),
  `.agent_skills/` should be committed to the repo — it's shared team
  convention, not a local cache.
- **Repository-aware skill filtering** — bundled skills are enabled only when
  their stack is detected from project/source files and package dependencies.
  For example, a pure .NET Git repository exposes only the .NET engineering,
  .NET review, and Git skills. Mixed repositories expose each detected stack;
  repo-local `.agent_skills/*.md` files remain available. Attempts to load an
  irrelevant bundled skill are rejected rather than added to model context.
- **`load_skill`** — reads one skill doc in full by name. The system prompt
  instructs the model to load the matching best-practices doc before
  writing non-trivial code, and the matching code-review checklist before
  reviewing a diff, in any of the four stacks above.
- **`fetch_url`** — runs `curl` (as an argument list, not a shell string —
  the URL itself can't inject shell commands) against an http(s) URL and
  returns cleaned, size-capped text (HTML tags stripped, response truncated
  to `AGENT_FETCH_MAX_CHARS`, default 15000 chars). Restricted to a fixed
  allowlist of software-development knowledge-base domains — official
  framework/runtime docs, package registries, and source hosting: Microsoft
  Learn/devblogs/dotnet/Azure docs, react.dev, angular.dev/angular.io,
  nodejs.org, npmjs.com, GitHub (incl. raw/gist content), PyPI, NuGet,
  git-scm.com, AWS/Google Cloud docs, MDN, Stack Overflow, W3C, and the internal
  Abyss documentation at `abyss.uhc.com`. Redirects
  are followed manually one hop at a time (not via curl's `-L`), re-checking
  every intermediate URL against the same allowlist — a docs page that
  redirects off-allowlist gets stopped rather than silently followed.
  Override the list entirely with `AGENT_FETCH_ALLOWED_DOMAINS`
  (comma-separated), or add a few extra domains on top of the default list
  with `AGENT_FETCH_EXTRA_DOMAINS`. This tool is for when the bundled skill
  docs are a static snapshot and the task depends on something more current
  — a brand-new API, this week's package release, a framework version newer
  than what's described. If the agent's environment has restricted/no
  network egress, `fetch_url` will just return an error — same as any other
  outbound call would. Successful responses are cached in memory by URL for
  five minutes to avoid repeated network calls during a session.

Add or edit the `.md` files under `skills/` (or drop new ones into a repo's
`.agent_skills/`) to extend this — no code changes needed, `list_skills` and
`load_skill` pick up new files automatically by filename.

### Notes on slow models (e.g. gpt-5.4 pro)

- Responses stream token-by-token as they arrive, so you'll see output
  live instead of a long silent wait, and a proxy/gateway in between is
  far less likely to kill the connection for being idle.
- `AGENT_REQUEST_TIMEOUT` (default 30 min) is how long the client will
  wait for one turn before giving up — raise it if a single reasoning
  turn regularly takes longer than that.
- If you're behind a corporate proxy or API gateway with its own
  idle-connection timeout, that's outside this script's control — check
  with whoever manages it if you still see drops despite streaming.

`AGENT_MAX_OUTPUT_TOKENS` controls the maximum output requested on every model
turn in both Responses and Chat Completions modes. It defaults to 30,000. Raise
it for tasks that genuinely need long generated output, or lower it to reduce
latency and cost. The value must be supported by the deployed model.

Your Azure AD identity (the one behind `az login`) needs the
**Cognitive Services OpenAI User** (or Contributor) role on the Azure
OpenAI resource for token-based auth to work — check this in the Azure
Portal under the resource's Access Control (IAM) if you get 401s.

## Usage

```bash
python main.py --repo /path/to/your/repo "Find why OrderService throws a null reference exception on checkout and fix it"
```

```bash
python main.py --repo . --auto-approve "Add unit tests for PaymentValidator covering the edge cases in ValidateCard"
```

```bash
python main.py --repo .
Task> Find and fix the checkout bug
Task> /diff
Task> /exit
```

The agent prints every tool call and its result as it works, then a final
summary of what it changed.

## Extending it

- **New tools**: add an implementation function + JSON schema entry in
  `tools.py`, then add it to `TOOL_IMPLEMENTATIONS`. Nothing else needs
  to change — `agent.py` dispatches generically by name.
- **Repo-specific test command**: pass a different `command` when the
  model calls `run_tests`, or just hardcode a default in `tools.run_tests`
  for your usual repo (e.g. `dotnet test MySolution.sln`).
- **C# port**: the same architecture (system prompt + tool schemas + loop
  that dispatches on `tool_calls`) works identically in C# using
  `Azure.AI.OpenAI` + `Azure.Identity`'s `DefaultAzureCredential` if you'd
  rather keep this in your main stack. Ask if you want that version.

## Known limitations

- No semantic/embedding-based repo index — `search_repo` is plain
  text/grep matching. Fine for small-to-medium repos; for very large
  monorepos you'll want to add a symbol index or embeddings search as a
  new tool.
- Single-repo, single-process session — conversation history persists across
  tasks entered in one invocation, but not across separate runs.
- `edit_file` prefers an exact, unique text match, then makes a second
  string-based pass with horizontal whitespace normalized, then a conservative
  `difflib` pass at 0.85 similarity. Optional `start_line`/`end_line` anchors
  constrain matching; conflicting hints and ambiguous fuzzy matches are
  rejected with near-miss diff output.
