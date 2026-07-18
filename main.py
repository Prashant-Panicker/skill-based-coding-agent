#!/usr/bin/env python3
"""
CLI entry point.

Usage:
    python main.py --repo /path/to/repo "Find and fix the null reference bug in OrderService"
    python main.py --repo . --auto-approve "Add unit tests for PaymentValidator"

Auth: set AZURE_OPENAI_API_KEY to authenticate with an API key, or run
`az login` once in this shell/environment to use Azure AD instead. When no
API key is set, it authenticates as you via Azure AD. Keys are never logged.
"""

import argparse
import os
import sys

from config import config
from agent import CodingAgent
from tools import confirm, git_diff


def main():
    parser = argparse.ArgumentParser(description="Azure OpenAI coding agent (Copilot-style CLI).")
    parser.add_argument("task", nargs="?", help="Natural-language description of what you want done.")
    parser.add_argument("--repo", default=".", help="Path to the repository root. Default: current dir.")
    parser.add_argument("--auto-approve", action="store_true", help="Skip confirmation prompts for edits/shell commands.")
    args = parser.parse_args()

    config.validate()
    if args.auto_approve:
        config.auto_approve = True

    repo_root = os.path.abspath(args.repo)
    if not os.path.isdir(repo_root):
        print(f"Repo path '{repo_root}' does not exist.", file=sys.stderr)
        sys.exit(1)

    print(f"Repo:       {repo_root}")
    print(f"Deployment: {config.deployment}")
    print(f"Endpoint:   {config.endpoint}")
    print(f"Auth:       {config.auth_method}")
    print(f"Auto-approve: {config.auto_approve}")
    print(f"Max output tokens: {config.max_output_tokens}")
    agent = CodingAgent(repo_root)

    pending_task = args.task
    while True:
        if pending_task is None:
            try:
                pending_task = input("\nTask> ").strip()
            except KeyboardInterrupt:
                print("\nExiting.")
                break
            except EOFError:
                print("\nExiting.")
                break

        if not pending_task:
            pending_task = None
            continue
        if pending_task.lower() in {"/exit", "/quit"}:
            break
        if pending_task.lower() == "/diff":
            print(git_diff({}, repo_root))
            pending_task = None
            continue
        if pending_task.lower() == "/restore":
            if confirm("Restore the repository to its state immediately before the latest task?"):
                print(agent.checkpoints.restore())
            else:
                print("Restore cancelled.")
            pending_task = None
            continue

        print(f"Task: {pending_task}\n")
        final_answer = agent.run(pending_task)

        print("\n" + "=" * 60)
        print("AGENT SUMMARY")
        print("=" * 60)
        print(final_answer)
        pending_task = None


if __name__ == "__main__":
    main()
