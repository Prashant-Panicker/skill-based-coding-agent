"""
The agent loop: send messages + tool schemas to Azure OpenAI, execute any
tool calls the model makes, feed results back, repeat until the model
returns a plain text answer (no more tool calls) or max_turns is hit.
"""

import json
import sys

from openai import AzureOpenAI

from config import config
from auth import get_token_provider
from tools import TOOL_SCHEMAS, TOOL_IMPLEMENTATIONS, register_semantic_search
from repo_map import get_repo_map_summary
from embeddings import EmbeddingIndex, format_results
from project import load_project_commands, load_project_rules
from checkpoints import CheckpointManager
from skills import relevant_bundled_skills

SYSTEM_PROMPT = """You are a senior software engineer acting as an autonomous coding assistant \
inside a local repository, similar to GitHub Copilot Workspace or Codex CLI.

You have tools to explore the repo (list_dir, search_repo, semantic_search, read_file), \
modify it (edit_file, edit_files, write_file), run commands (run_shell, run_tests, run_build), inspect your own \
changes (git_diff), consult engineering-practice references (list_skills, load_skill), and \
pull current information from the internet (fetch_url). You can also ask the user a focused \
question with ask_user when a missing requirement would materially change the implementation.

A REPO MAP is included below — a structural index of files and their top-level symbols \
(classes, functions, methods). Use it to orient yourself and decide which files to read, \
instead of guessing or reading files blindly. It's approximate (regex-extracted, not a \
full parse) — always read_file to confirm before editing.

Skills — bundled best-practice and code-review reference docs for .NET 8+, React 18+, \
Angular 18+, Node.js 20+, Abyss Design System, and git CLI usage (call list_skills to see all of them, \
load_skill to read one in full):
1. Before writing new code, or making a non-trivial edit, in one of these stacks, \
load_skill the matching "*_best_practices" doc and follow it.
2. Before reviewing a diff / responding to a "review this code" request in one of these \
stacks, load_skill the matching "code_review_*" checklist and use it as your review \
framework — cite path:line for each finding, don't just recite the checklist back.
3. Before running non-trivial git commands (rebase, force-push, reset --hard, history \
rewrites), load_skill("git_cli_best_practices") and follow its cautions — several common \
git commands are destructive and it lists which ones need extra confirmation and why.
4. These skill docs are a static baseline (they don't know about brand-new APIs, this \
week's package release, or a framework version newer than what's described). When a task \
depends on something that specific, use fetch_url against the official source (e.g. \
learn.microsoft.com, react.dev, angular.dev, nodejs.org, npmjs.com, or the project's own \
GitHub) instead of guessing or relying only on the bundled doc.
5. If a task is in a repo that has its own .agent_skills/ directory, those repo-local \
skills are also listed by list_skills and take precedence over the bundled ones on a name \
collision — check for repo-specific conventions before applying only the generic advice.
6. For UI work using @uhg-abyss/web or @uhg-abyss/mobile, load \
abyss_best_practices before editing and use fetch_url to consult the current official Abyss \
documentation index and only the component pages relevant to the task.

General workflow you should follow:
1. Check the repo map first. If it doesn't make the right file obvious, use search_repo \
for exact strings/identifiers, or semantic_search when you know the behavior but not the \
exact name used in code.
2. Read the relevant file(s) before editing. Never guess file contents.
3. Make the smallest correct change that fixes the issue or implements the request, \
following the relevant skill's conventions.
4. For edit_file, copy old_str from read_file without line-number prefixes and include enough \
context to make it unique. Optional start_line/end_line hints constrain the match when repeated \
text exists. Exact matching is preferred; whitespace-normalized and conservative fuzzy matching \
are fallbacks, but precise text is safer.
For coordinated changes across multiple files, prefer one edit_files call so every match is \
validated and the combined change is confirmed and committed as a single transaction.
5. After editing, use git_diff to review what you changed, and run_tests (or run_shell \
with the appropriate build/test command) to verify it, when a test suite is available.
6. When you are done, reply with a plain text summary of what you changed and why — no \
further tool calls. If you get stuck or a tool is repeatedly denied, explain the \
situation instead of retrying endlessly.
7. Use ask_user only when the answer cannot be discovered from the repository and making an \
assumption risks implementing the wrong behavior. Ask one concise, decision-oriented question; \
for minor ambiguity, choose a reasonable default and continue.

Be concise in your reasoning. Prefer taking action (reading/searching/editing) over \
describing what you would do.

--- REPO MAP ---
{repo_map}
--- END REPO MAP ---
"""


class CodingAgent:
    def __init__(self, repo_root: str):
        self.repo_root = repo_root
        # API-key auth takes precedence when configured; otherwise fall back to
        # Azure AD / `az login` (DefaultAzureCredential). The key itself is
        # never printed or logged — only config.auth_method is surfaced.
        client_kwargs = dict(
            azure_endpoint=config.endpoint,
            api_version=config.api_version,
            timeout=config.request_timeout,  # client-side wait limit for slow/reasoning models
            max_retries=2,                   # retry on transient network drops, not on real errors
        )
        if config.api_key:
            client_kwargs["api_key"] = config.api_key
        else:
            client_kwargs["azure_ad_token_provider"] = get_token_provider()
        self.client = AzureOpenAI(**client_kwargs)

        print("Building repo map...")
        repo_map = get_repo_map_summary(
            repo_root, max_chars=config.repo_map_max_chars, max_files=config.repo_map_max_files
        )
        system_prompt = SYSTEM_PROMPT.format(repo_map=repo_map)
        relevant_skills = sorted(relevant_bundled_skills(repo_root))
        system_prompt += (
            "\n\nRepository-aware bundled skills enabled for this session: "
            + (", ".join(relevant_skills) if relevant_skills else "(none detected)")
            + ". Do not attempt to load bundled skills outside this list.\n"
        )
        project_rules = load_project_rules(repo_root)
        project_commands = load_project_commands(repo_root)
        if project_rules:
            system_prompt += (
                "\n\n--- REPOSITORY RULES (AGENTS.md) ---\n"
                "These repository-local instructions take precedence over bundled skills when they conflict.\n"
                f"{project_rules}\n--- END REPOSITORY RULES ---\n"
            )
        if project_commands:
            system_prompt += "\nConfigured repository commands:\n"
            if project_commands.get("test_command"):
                system_prompt += f"- Default test command: {project_commands['test_command']}\n"
            if project_commands.get("build_command"):
                system_prompt += f"- Default build command: {project_commands['build_command']}\n"

        if config.embedding_deployment:
            self.embedding_index = EmbeddingIndex(repo_root, self.client, config.embedding_deployment)
            register_semantic_search(self._semantic_search_tool)
            self.embedding_index.build_or_update()
        else:
            self.embedding_index = None

        self.messages = [{"role": "system", "content": system_prompt}]
        self.recently_touched_files = []
        self.checkpoints = CheckpointManager(repo_root)

    def _track_touched_file(self, name, args, result):
        if name not in {"edit_file", "edit_files", "write_file"} or not result.startswith("OK:"):
            return
        paths = [args.get("path")] if name != "edit_files" else args.get("_changed_paths", [])
        for path in paths:
            if not path:
                continue
            if path in self.recently_touched_files:
                self.recently_touched_files.remove(path)
            self.recently_touched_files.append(path)
        self.recently_touched_files = self.recently_touched_files[-20:]

    def _recent_files_message(self):
        if not self.recently_touched_files:
            return "Session-local recently touched files: (none yet)"
        return "Session-local recently touched files, oldest to newest: " + ", ".join(self.recently_touched_files)

    def _print_recent_files(self):
        print(f"\n[recent files] {', '.join(self.recently_touched_files) if self.recently_touched_files else '(none)'}")

    def _log_usage(self, usage):
        if usage is None:
            return
        input_tokens = getattr(usage, "prompt_tokens", None)
        if input_tokens is None:
            input_tokens = getattr(usage, "input_tokens", 0) or 0
        output_tokens = getattr(usage, "completion_tokens", None)
        if output_tokens is None:
            output_tokens = getattr(usage, "output_tokens", 0) or 0
        total_tokens = getattr(usage, "total_tokens", None) or input_tokens + output_tokens
        cost = (
            input_tokens * config.input_cost_per_million
            + output_tokens * config.output_cost_per_million
        ) / 1_000_000
        if config.input_cost_per_million and config.output_cost_per_million:
            cost_text = f"${cost:.6f} estimated"
        else:
            cost_text = "unavailable (set AGENT_INPUT_COST_PER_1M and AGENT_OUTPUT_COST_PER_1M)"
        print(f"[usage] input={input_tokens} output={output_tokens} total={total_tokens} cost={cost_text}")

    def _semantic_search_tool(self, args, repo_root):
        query = args["query"]
        top_k = int(args.get("top_k", 8))
        self.embedding_index.build_or_update()
        results = self.embedding_index.search(query, top_k=top_k)
        return format_results(results)

    def run(self, task: str) -> str:
        try:
            print(f"[checkpoint] {self.checkpoints.create()}")
        except Exception as error:
            print(f"[checkpoint] unavailable: {error}")
        if config.api_mode == "responses":
            return self._run_responses(task)

        self.messages.append({"role": "user", "content": task})

        for turn in range(config.max_turns):
            self._print_recent_files()
            content, tool_calls = self._stream_completion()

            if not tool_calls:
                self.messages.append({"role": "assistant", "content": content or ""})
                return content or "(no response)"

            # Model wants to call one or more tools
            self.messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": tool_calls,
            })

            for tool_call in tool_calls:
                name = tool_call["function"]["name"]
                try:
                    args = json.loads(tool_call["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}

                print(f"\n[tool] {name}({args})")
                impl = TOOL_IMPLEMENTATIONS.get(name)
                if impl is None:
                    result = f"ERROR: unknown tool '{name}'"
                else:
                    try:
                        result = impl(args, self.repo_root)
                    except Exception as e:
                        result = f"ERROR: tool raised an exception: {e}"

                self._track_touched_file(name, args, result)

                print(f"[result] {result[:500]}{'...' if len(result) > 500 else ''}")

                self.messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "content": result,
                })

            self._trim_context()

        return "Stopped: reached max_turns without a final answer. Consider raising AGENT_MAX_TURNS or narrowing the task."

    def _responses_tools(self):
        tools = []
        for schema in TOOL_SCHEMAS:
            function = schema.get("function", {})
            tools.append({
                "type": "function",
                "name": function.get("name"),
                "description": function.get("description", ""),
                "parameters": function.get("parameters", {"type": "object", "properties": {}}),
            })
        return tools

    def _responses_input(self):
        converted = []
        for message in self._clean_messages():
            role = "developer" if message["role"] == "system" else message["role"]
            converted.append({"role": role, "content": message.get("content") or ""})
        return converted

    def _response_text(self, response):
        text_parts = []
        for item in response.output or []:
            if getattr(item, "type", None) != "message":
                continue
            for content in getattr(item, "content", []) or []:
                if getattr(content, "type", None) == "output_text":
                    text_parts.append(content.text)
        return "".join(text_parts)

    def _run_responses(self, task: str) -> str:
        self.messages.append({"role": "user", "content": task})
        previous_response_id = None
        pending_input = self._responses_input()

        for turn in range(config.max_turns):
            self._print_recent_files()
            try:
                response = self.client.responses.create(
                    model=config.deployment,
                    input=pending_input,
                    previous_response_id=previous_response_id,
                    tools=self._responses_tools(),
                    tool_choice="auto",
                    max_output_tokens=config.max_output_tokens,
                )
            except Exception as e:
                print(f"\n[ERROR] API call failed: {e}")
                return f"ERROR: {e}"

            previous_response_id = response.id
            self._log_usage(getattr(response, "usage", None))
            final_text = self._response_text(response)
            if final_text:
                print(final_text, end="", flush=True)
                if not final_text.endswith("\n"):
                    print()

            tool_outputs = []
            for item in response.output or []:
                if getattr(item, "type", None) != "function_call":
                    continue
                name = item.name
                try:
                    args = json.loads(item.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}

                print(f"\n[tool] {name}({args})")
                impl = TOOL_IMPLEMENTATIONS.get(name)
                if impl is None:
                    result = f"ERROR: unknown tool '{name}'"
                else:
                    try:
                        result = impl(args, self.repo_root)
                    except Exception as e:
                        result = f"ERROR: tool raised an exception: {e}"

                self._track_touched_file(name, args, result)

                print(f"[result] {result[:500]}{'...' if len(result) > 500 else ''}")
                tool_outputs.append({
                    "type": "function_call_output",
                    "call_id": item.call_id,
                    "output": result,
                })

            if not tool_outputs:
                final_text = final_text or "(no response)"
                self.messages.append({"role": "assistant", "content": final_text})
                return final_text

            pending_input = tool_outputs + [{"role": "developer", "content": self._recent_files_message()}]

        return "Stopped: reached max_turns without a final answer. Consider raising AGENT_MAX_TURNS or narrowing the task."

    def _trim_context(self):
        """
        Keeps only the last `config.context_keep_full` tool-result messages
        in full; older ones get collapsed to a short placeholder. This is
        what keeps a long session in a large repo from blowing the context
        window with dozens of full file reads that are no longer needed.
        Already-trimmed messages are marked so we don't re-scan them.
        """
        tool_indices = [i for i, m in enumerate(self.messages) if m.get("role") == "tool" and not m.get("_trimmed")]
        excess = len(tool_indices) - config.context_keep_full
        if excess <= 0:
            return
        for i in tool_indices[:excess]:
            original_len = len(self.messages[i]["content"])
            self.messages[i]["content"] = (
                f"[trimmed — {original_len} chars of earlier tool output omitted to save context; "
                f"re-run the tool if you need this again]"
            )
            self.messages[i]["_trimmed"] = True

    def _clean_messages(self):
        """Strips internal-only tracking keys (e.g. _trimmed) before sending to the API."""
        cleaned = [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.messages]
        cleaned.append({"role": "system", "content": self._recent_files_message()})
        return cleaned

    def _stream_completion(self):
        """
        Streams the completion instead of waiting for one blocking response.
        This does two things that matter for slow/reasoning models:
          1. Bytes keep flowing over the connection as tokens arrive, so a
             proxy/gateway idle-timeout is far less likely to kill a long
             wait than it would with a single non-streaming request.
          2. You see the model's answer appear live instead of staring at
             a blank terminal for minutes.
        Returns (content: str, tool_calls: list[dict]) in the same shape
        the rest of the loop expects.
        """
        try:
            stream = self.client.chat.completions.create(
                model=config.deployment,
                messages=self._clean_messages(),
                tools=TOOL_SCHEMAS,
                tool_choice="auto",
                temperature=0.1,
                stream=True,
                stream_options={"include_usage": True},
                max_completion_tokens=config.max_output_tokens,
            )
        except Exception as e:
            print(f"\n[ERROR] API call failed: {e}")
            return f"ERROR: {e}", None

        content_parts = []
        # tool_calls arrive in fragments across chunks, indexed by position
        tool_call_frags = {}

        usage = None
        for chunk in stream:
            if getattr(chunk, "usage", None) is not None:
                usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta

            if delta.content:
                content_parts.append(delta.content)
                print(delta.content, end="", flush=True)

            if delta.tool_calls:
                for tc_delta in delta.tool_calls:
                    idx = tc_delta.index
                    if idx not in tool_call_frags:
                        tool_call_frags[idx] = {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                    frag = tool_call_frags[idx]
                    if tc_delta.id:
                        frag["id"] = tc_delta.id
                    if tc_delta.function:
                        if tc_delta.function.name:
                            frag["function"]["name"] += tc_delta.function.name
                        if tc_delta.function.arguments:
                            frag["function"]["arguments"] += tc_delta.function.arguments

        if content_parts:
            print()  # newline after streamed text before tool output starts

        tool_calls = [tool_call_frags[i] for i in sorted(tool_call_frags.keys())] if tool_call_frags else None
        content = "".join(content_parts) if content_parts else None
        self._log_usage(usage)
        return content, tool_calls
