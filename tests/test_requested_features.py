import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import skills
import tools
from project import load_project_commands, load_project_rules
from repo_files import iter_repo_files
from hooks import detect_post_edit_hooks, run_post_edit_hooks
from checkpoints import CheckpointManager
from repo_map import build_repo_map
from config import Config, config


class RequestedFeatureTests(unittest.TestCase):
    def setUp(self):
        self.original_auto_approve = config.auto_approve

    def tearDown(self):
        config.auto_approve = self.original_auto_approve
        skills._FETCH_CACHE.clear()

    def test_ask_user_returns_free_text(self):
        with patch("builtins.input", return_value="use SQLite"):
            self.assertEqual(
                tools.ask_user({"question": "Which database?"}, "."),
                "use SQLite",
            )

    def test_max_output_tokens_defaults_to_30000_and_accepts_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Config().max_output_tokens, 30000)
        with patch.dict(os.environ, {"AGENT_MAX_OUTPUT_TOKENS": "126140"}, clear=True):
            self.assertEqual(Config().max_output_tokens, 126140)

    def test_max_output_tokens_rejects_non_positive_values(self):
        for value in ("0", "-1", "not-a-number"):
            with self.subTest(value=value), patch.dict(
                os.environ, {"AGENT_MAX_OUTPUT_TOKENS": value}, clear=True
            ):
                with self.assertRaisesRegex(ValueError, "must be a positive integer"):
                    Config()

    def test_confirmation_can_enable_session_auto_approve(self):
        config.auto_approve = False
        with patch("builtins.input", return_value="a") as user_input:
            self.assertTrue(tools.confirm("first action"))
            self.assertTrue(tools.confirm("second action"))
        self.assertTrue(config.auto_approve)
        user_input.assert_called_once()

    def test_confirmation_interrupt_is_a_denial(self):
        config.auto_approve = False
        with patch("builtins.input", side_effect=EOFError):
            self.assertFalse(tools.confirm("action"))

    def test_edit_confirmation_contains_unified_diff(self):
        config.auto_approve = False
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "example.txt")
            with open(path, "w") as handle:
                handle.write("before\n")

            with patch("builtins.input", return_value="n") as mocked_input:
                result = tools.edit_file(
                    {"path": "example.txt", "old_str": "before", "new_str": "after"},
                    repo,
                )

            prompt = mocked_input.call_args.args[0]
            self.assertEqual(result, "DENIED: user declined this edit.")
            self.assertIn("--- a/example.txt", prompt)
            self.assertIn("+++ b/example.txt", prompt)
            self.assertIn("-before", prompt)
            self.assertIn("+after", prompt)

    def test_run_shell_appends_git_diff(self):
        config.auto_approve = True
        command_result = subprocess.CompletedProcess([], 0, "done\n", "")
        diff_result = subprocess.CompletedProcess([], 0, "diff --git a/x b/x\n", "")
        with patch("tools.subprocess.run", side_effect=[command_result, diff_result]):
            result = tools.run_shell({"command": "example"}, ".")

        self.assertIn("STDOUT:\ndone", result)
        self.assertIn("GIT DIFF AFTER COMMAND:\ndiff --git a/x b/x", result)

    def test_fetch_url_reuses_cached_body(self):
        skills._FETCH_CACHE.clear()
        with patch("skills._fetch_with_validated_redirects", return_value=("<p>Hello</p>", None)) as fetch:
            first = skills.fetch_url({"url": "https://github.com/example/repo"}, ".")
            second = skills.fetch_url({"url": "https://github.com/example/repo"}, ".")

        self.assertEqual(first, "Hello")
        self.assertEqual(second, "Hello")
        fetch.assert_called_once()

    def test_abyss_skill_is_registered_loadable_and_fetch_allowed(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "package.json"), "w") as handle:
                handle.write('{"dependencies":{"@uhg-abyss/web":"1.0.0"}}')
            listing = skills.list_skills({}, repo)
            content = skills.load_skill({"name": "abyss_best_practices"}, repo)
            allowed, host = skills._host_allowed("https://abyss.uhc.com/llms/llms.txt")
            self.assertIn("abyss_best_practices", listing)
            self.assertNotIn("react_best_practices", listing)
            self.assertIn("@uhg-abyss/web", content)
            self.assertIn("https://abyss.uhc.com/llms/llms.txt", content)
            self.assertTrue(allowed)
            self.assertEqual(host, "abyss.uhc.com")

    def test_dotnet_repo_only_exposes_dotnet_and_git_bundled_skills(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            with open(os.path.join(repo, "App.csproj"), "w") as handle:
                handle.write('<Project Sdk="Microsoft.NET.Sdk" />')
            with open(os.path.join(repo, "Program.cs"), "w") as handle:
                handle.write("public class Program {}")

            relevant = skills.relevant_bundled_skills(repo)
            listing = skills.list_skills({}, repo)
            rejected = skills.load_skill({"name": "react_best_practices"}, repo)

            self.assertEqual(relevant, {
                "dotnet_best_practices", "code_review_dotnet", "git_cli_best_practices"
            })
            self.assertIn("dotnet_best_practices", listing)
            self.assertIn("git_cli_best_practices", listing)
            self.assertNotIn("react_best_practices", listing)
            self.assertNotIn("angular_best_practices", listing)
            self.assertNotIn("nodejs_best_practices", listing)
            self.assertIn("not relevant", rejected)

    def test_mixed_repo_exposes_each_detected_stack(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "App.csproj"), "w") as handle:
                handle.write('<Project Sdk="Microsoft.NET.Sdk" />')
            with open(os.path.join(repo, "package.json"), "w") as handle:
                handle.write('{"dependencies":{"react":"18.0.0","express":"5.0.0"}}')
            relevant = skills.relevant_bundled_skills(repo)
            self.assertIn("dotnet_best_practices", relevant)
            self.assertIn("react_best_practices", relevant)
            self.assertIn("nodejs_best_practices", relevant)
            self.assertNotIn("angular_best_practices", relevant)

    def test_edit_file_falls_back_to_whitespace_normalized_match(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "example.py")
            with open(path, "w") as handle:
                handle.write("def example():\n    return  value\n")

            result = tools.edit_file(
                {"path": "example.py", "old_str": "\treturn value", "new_str": "    return fixed"},
                repo,
            )

            with open(path) as handle:
                content = handle.read()
            self.assertEqual(result, "OK: edited 'example.py'.")
            self.assertEqual(content, "def example():\n    return fixed\n")

    def test_git_file_walk_excludes_gitignored_files(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            with open(os.path.join(repo, ".gitignore"), "w") as handle:
                handle.write("ignored.txt\n")
            with open(os.path.join(repo, "visible.txt"), "w") as handle:
                handle.write("visible")
            with open(os.path.join(repo, "ignored.txt"), "w") as handle:
                handle.write("ignored")

            files = {os.path.relpath(path, repo) for path in iter_repo_files(repo)}

            self.assertIn("visible.txt", files)
            self.assertNotIn("ignored.txt", files)

    def test_non_git_file_walk_falls_back_to_os_walk(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "visible.txt"), "w") as handle:
                handle.write("visible")
            files = {os.path.relpath(path, repo) for path in iter_repo_files(repo)}
            self.assertEqual(files, {"visible.txt"})

    def test_agents_rules_and_commands_are_loaded(self):
        with tempfile.TemporaryDirectory() as repo:
            rules = "# Rules\nUse strict typing.\nagent.test_command: npm test\nagent.build_command: npm run build\n"
            with open(os.path.join(repo, "AGENTS.md"), "w") as handle:
                handle.write(rules)

            self.assertEqual(load_project_rules(repo), rules.strip())
            self.assertEqual(
                load_project_commands(repo),
                {"test_command": "npm test", "build_command": "npm run build"},
            )

    def test_run_tests_uses_agents_default(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "AGENTS.md"), "w") as handle:
                handle.write("agent.test_command: pytest -q\n")
            with patch("tools.run_shell", return_value="ok") as run_shell:
                self.assertEqual(tools.run_tests({}, repo), "ok")
            run_shell.assert_called_once_with({"command": "pytest -q"}, repo)

    def test_run_build_uses_agents_default(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "AGENTS.md"), "w") as handle:
                handle.write("agent.build_command: npm run build\n")
            with patch("tools.run_shell", return_value="ok") as run_shell:
                self.assertEqual(tools.run_build({}, repo), "ok")
            run_shell.assert_called_once_with({"command": "npm run build"}, repo)

    def test_edit_file_can_anchor_match_to_line_range(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "example.txt")
            with open(path, "w") as handle:
                handle.write("same\nkeep\nsame\n")
            result = tools.edit_file(
                {
                    "path": "example.txt",
                    "old_str": "same",
                    "new_str": "changed",
                    "start_line": 3,
                    "end_line": 3,
                },
                repo,
            )
            with open(path) as handle:
                content = handle.read()
            self.assertEqual(result, "OK: edited 'example.txt'.")
            self.assertEqual(content, "same\nkeep\nchanged\n")

    def test_edit_file_rejects_disagreeing_line_hint(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "example.txt"), "w") as handle:
                handle.write("target\nother\n")
            result = tools.edit_file(
                {
                    "path": "example.txt",
                    "old_str": "target",
                    "new_str": "changed",
                    "start_line": 2,
                },
                repo,
            )
            self.assertIn("but not within the requested line range 2-2", result)

    def test_edit_file_uses_high_confidence_fuzzy_match(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "example.txt")
            with open(path, "w") as handle:
                handle.write("return customer_identifier\n")
            result = tools.edit_file(
                {
                    "path": "example.txt",
                    "old_str": "return customer_identifer",
                    "new_str": "return account_id",
                },
                repo,
            )
            with open(path) as handle:
                content = handle.read()
            self.assertEqual(result, "OK: edited 'example.txt'.")
            self.assertEqual(content, "return account_id\n")

    def test_edit_file_reports_low_confidence_near_miss(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "example.txt"), "w") as handle:
                handle.write("completely different content\n")
            result = tools.edit_file(
                {"path": "example.txt", "old_str": "expected target value", "new_str": "replacement"},
                repo,
            )
            self.assertIn("below the fuzzy threshold 0.85", result)
            self.assertIn("--- requested old_str", result)
            self.assertIn("+++ closest file text", result)

    def test_configured_post_edit_hooks_are_file_scoped_and_ordered(self):
        with tempfile.TemporaryDirectory() as repo:
            with open(os.path.join(repo, "AGENTS.md"), "w") as handle:
                handle.write(
                    "agent.format_command: formatter --write {path}\n"
                    "agent.lint_command: linter\n"
                )
            hooks = detect_post_edit_hooks(repo, "src/my file.py")
            self.assertEqual(hooks[0], ("format", "formatter --write 'src/my file.py'", True))
            self.assertEqual(hooks[1], ("lint", "linter 'src/my file.py'", True))

    def test_post_edit_hook_detection_uses_nearest_nested_project(self):
        with tempfile.TemporaryDirectory() as repo:
            project = os.path.join(repo, "apps", "web")
            bin_dir = os.path.join(project, "node_modules", ".bin")
            os.makedirs(os.path.join(project, "src"))
            os.makedirs(bin_dir)
            with open(os.path.join(project, "package.json"), "w") as handle:
                handle.write('{"devDependencies":{"prettier":"1.0.0"}}')
            prettier = os.path.join(bin_dir, "prettier")
            with open(prettier, "w") as handle:
                handle.write("#!/bin/sh\n")
            hooks = detect_post_edit_hooks(repo, "apps/web/src/component.ts")
            self.assertEqual(
                hooks,
                [("format", [prettier, "--write", "apps/web/src/component.ts"], False)],
            )

    def test_post_edit_hook_failure_is_surfaced(self):
        with tempfile.TemporaryDirectory() as repo:
            with patch("hooks.detect_post_edit_hooks", return_value=[("lint", ["lint", "x.py"], False)]), patch(
                "hooks.subprocess.run",
                return_value=subprocess.CompletedProcess([], 2, "", "bad syntax"),
            ):
                report = run_post_edit_hooks(repo, "x.py")
            self.assertIn("lint: FAILED (exit 2)", report)
            self.assertIn("bad syntax", report)

    def test_non_git_checkpoint_restores_pre_task_dirty_state(self):
        with tempfile.TemporaryDirectory() as repo:
            original = os.path.join(repo, "existing.txt")
            with open(original, "w") as handle:
                handle.write("user's uncommitted content")
            manager = CheckpointManager(repo)
            description = manager.create()
            with open(original, "w") as handle:
                handle.write("agent changed it")
            with open(os.path.join(repo, "created.txt"), "w") as handle:
                handle.write("agent created it")

            result = manager.restore()

            with open(original) as handle:
                restored = handle.read()
            self.assertIn("non-git shadow checkpoint", description)
            self.assertEqual(restored, "user's uncommitted content")
            self.assertFalse(os.path.exists(os.path.join(repo, "created.txt")))
            self.assertIn("removed 1 files", result)
            manager.close()

    def test_unborn_git_checkpoint_handles_untracked_files(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            path = os.path.join(repo, "untracked.txt")
            with open(path, "w") as handle:
                handle.write("before")
            manager = CheckpointManager(repo)
            description = manager.create()
            with open(path, "w") as handle:
                handle.write("after")
            manager.restore()
            with open(path) as handle:
                restored = handle.read()
            self.assertIn("unborn-git+shadow", description)
            self.assertEqual(restored, "before")
            manager.close()

    def test_checkpoint_preserves_gitignored_user_file(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            with open(os.path.join(repo, ".gitignore"), "w") as handle:
                handle.write(".env\n")
            env_path = os.path.join(repo, ".env")
            with open(env_path, "w") as handle:
                handle.write("USER_VALUE=before\n")
            manager = CheckpointManager(repo)
            manager.create()
            with open(env_path, "w") as handle:
                handle.write("USER_VALUE=after\n")
            manager.restore()
            with open(env_path) as handle:
                restored = handle.read()
            self.assertEqual(restored, "USER_VALUE=before\n")
            manager.close()

    def test_checkpoint_restores_tracked_file_inside_generated_named_directory(self):
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            os.makedirs(os.path.join(repo, "build"))
            path = os.path.join(repo, "build", "tracked.txt")
            with open(path, "w") as handle:
                handle.write("committed\n")
            subprocess.run(["git", "add", "build/tracked.txt"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "initial"], cwd=repo, check=True)
            with open(path, "w") as handle:
                handle.write("user dirty state\n")
            manager = CheckpointManager(repo)
            description = manager.create()
            with open(path, "w") as handle:
                handle.write("agent state\n")
            manager.restore()
            with open(path) as handle:
                restored = handle.read()
            self.assertIn("git+shadow", description)
            self.assertEqual(restored, "user dirty state\n")
            manager.close()

    def test_repo_map_includes_cross_language_import_edges(self):
        with tempfile.TemporaryDirectory() as repo:
            files = {
                "Service.cs": "using System.Text;\npublic class Service {}\n",
                "component.ts": "import { value } from './dependency';\nexport function component() {}\n",
                "worker.py": "from package.module import work\ndef worker():\n    pass\n",
            }
            for name, content in files.items():
                with open(os.path.join(repo, name), "w") as handle:
                    handle.write(content)

            repo_map = build_repo_map(repo)

            self.assertIn("imports -> System.Text", repo_map)
            self.assertIn("imports -> ./dependency", repo_map)
            self.assertIn("imports -> package.module", repo_map)

    def test_edit_files_validates_every_edit_before_writing(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            first = os.path.join(repo, "first.txt")
            second = os.path.join(repo, "second.txt")
            with open(first, "w") as handle:
                handle.write("before one\n")
            with open(second, "w") as handle:
                handle.write("before two\n")
            result = tools.edit_files({"edits": [
                {"path": "first.txt", "old_str": "before one", "new_str": "after one"},
                {"path": "second.txt", "old_str": "missing target", "new_str": "after two"},
            ]}, repo)
            with open(first) as handle:
                first_content = handle.read()
            with open(second) as handle:
                second_content = handle.read()
            self.assertIn("edit 2", result)
            self.assertIn("No files were written", result)
            self.assertEqual(first_content, "before one\n")
            self.assertEqual(second_content, "before two\n")

    def test_edit_files_applies_same_file_edits_sequentially(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "example.txt")
            with open(path, "w") as handle:
                handle.write("alpha beta\n")
            result = tools.edit_files({"edits": [
                {"path": "example.txt", "old_str": "alpha", "new_str": "gamma"},
                {"path": "example.txt", "old_str": "gamma beta", "new_str": "final"},
            ]}, repo)
            with open(path) as handle:
                content = handle.read()
            self.assertIn("2 edits across 1 files", result)
            self.assertEqual(content, "final\n")

    def test_edit_files_confirmation_shows_combined_diff(self):
        config.auto_approve = False
        with tempfile.TemporaryDirectory() as repo:
            for name, content in (("first.txt", "one\n"), ("second.txt", "two\n")):
                with open(os.path.join(repo, name), "w") as handle:
                    handle.write(content)
            with patch("builtins.input", return_value="n") as mocked_input:
                result = tools.edit_files({"edits": [
                    {"path": "first.txt", "old_str": "one", "new_str": "ONE"},
                    {"path": "second.txt", "old_str": "two", "new_str": "TWO"},
                ]}, repo)
            prompt = mocked_input.call_args.args[0]
            self.assertIn("--- a/first.txt", prompt)
            self.assertIn("--- a/second.txt", prompt)
            self.assertIn("no files were written", result)

    def test_edit_files_detects_change_between_validation_and_commit(self):
        config.auto_approve = False
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "example.txt")
            with open(path, "w") as handle:
                handle.write("before\n")

            def mutate_then_confirm(_prompt):
                with open(path, "w") as handle:
                    handle.write("concurrent user change\n")
                return "y"

            with patch("builtins.input", side_effect=mutate_then_confirm):
                result = tools.edit_files({"edits": [
                    {"path": "example.txt", "old_str": "before", "new_str": "after"},
                ]}, repo)
            with open(path) as handle:
                content = handle.read()
            self.assertIn("file changed after validation", result)
            self.assertEqual(content, "concurrent user change\n")

    def test_edit_files_rolls_back_after_mid_commit_failure(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            paths = [os.path.join(repo, "first.txt"), os.path.join(repo, "second.txt")]
            for path, content in zip(paths, ("one\n", "two\n")):
                with open(path, "w") as handle:
                    handle.write(content)
            real_replace = os.replace
            calls = 0

            def fail_second_commit(source, destination):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated disk failure")
                return real_replace(source, destination)

            with patch("tools.os.replace", side_effect=fail_second_commit):
                result = tools.edit_files({"edits": [
                    {"path": "first.txt", "old_str": "one", "new_str": "ONE"},
                    {"path": "second.txt", "old_str": "two", "new_str": "TWO"},
                ]}, repo)
            contents = []
            for path in paths:
                with open(path) as handle:
                    contents.append(handle.read())
            self.assertIn("previously written file(s) were rolled back", result)
            self.assertEqual(contents, ["one\n", "two\n"])
            self.assertFalse(any(name.startswith(".agent-edit-") for name in os.listdir(repo)))

    def test_edit_files_preserves_file_permissions(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo:
            path = os.path.join(repo, "script.sh")
            with open(path, "w") as handle:
                handle.write("echo before\n")
            os.chmod(path, 0o751)
            result = tools.edit_files({"edits": [
                {"path": "script.sh", "old_str": "before", "new_str": "after"},
            ]}, repo)
            self.assertTrue(result.startswith("OK:"))
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o751)

    def test_edit_files_rejects_symlink_escape(self):
        config.auto_approve = True
        with tempfile.TemporaryDirectory() as repo, tempfile.TemporaryDirectory() as outside:
            outside_file = os.path.join(outside, "outside.txt")
            with open(outside_file, "w") as handle:
                handle.write("before\n")
            os.symlink(outside, os.path.join(repo, "linked"))
            result = tools.edit_files({"edits": [
                {"path": "linked/outside.txt", "old_str": "before", "new_str": "after"},
            ]}, repo)
            with open(outside_file) as handle:
                content = handle.read()
            self.assertIn("escapes the repo root through a symlink", result)
            self.assertEqual(content, "before\n")


class ConfigAuthTests(unittest.TestCase):
    def test_endpoint_and_deployment_have_no_hardcoded_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = Config()
        self.assertEqual(cfg.endpoint, "")
        self.assertEqual(cfg.deployment, "")

    def test_endpoint_and_deployment_load_from_environment(self):
        env = {
            "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/",
            "AZURE_OPENAI_DEPLOYMENT": "my-deployment",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = Config()
        # trailing slash is stripped
        self.assertEqual(cfg.endpoint, "https://example.openai.azure.com")
        self.assertEqual(cfg.deployment, "my-deployment")

    def test_legacy_endpoint_and_deployment_aliases_are_supported(self):
        env = {
            "ENDPOINT_URL": "https://legacy.openai.azure.com",
            "DEPLOYMENT_NAME": "legacy-deployment",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = Config()
        self.assertEqual(cfg.endpoint, "https://legacy.openai.azure.com")
        self.assertEqual(cfg.deployment, "legacy-deployment")

    def test_api_key_present_selects_api_key_auth(self):
        with patch.dict(os.environ, {"AZURE_OPENAI_API_KEY": "secret-key"}, clear=True):
            cfg = Config()
        self.assertEqual(cfg.api_key, "secret-key")
        self.assertEqual(cfg.auth_method, "api-key")

    def test_missing_api_key_falls_back_to_azure_ad(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = Config()
        self.assertEqual(cfg.api_key, "")
        self.assertEqual(cfg.auth_method, "azure-ad")

    def test_blank_or_whitespace_api_key_falls_back_to_azure_ad(self):
        with patch.dict(os.environ, {"AZURE_OPENAI_API_KEY": "   "}, clear=True):
            cfg = Config()
        self.assertEqual(cfg.api_key, "")
        self.assertEqual(cfg.auth_method, "azure-ad")

    def test_api_key_takes_precedence_even_when_azure_env_present(self):
        env = {
            "AZURE_OPENAI_API_KEY": "secret-key",
            "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com",
            "AZURE_OPENAI_DEPLOYMENT": "my-deployment",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = Config()
        self.assertEqual(cfg.auth_method, "api-key")

    def test_auth_method_never_exposes_the_key(self):
        with patch.dict(os.environ, {"AZURE_OPENAI_API_KEY": "super-secret"}, clear=True):
            cfg = Config()
        self.assertNotIn("super-secret", cfg.auth_method)

    def test_api_version_defaults_and_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Config().api_version, "2024-10-21")
        with patch.dict(os.environ, {"AZURE_OPENAI_API_VERSION": "2025-01-01"}, clear=True):
            self.assertEqual(Config().api_version, "2025-01-01")

    def test_validate_exits_when_required_settings_missing(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = Config()
        with self.assertRaises(SystemExit):
            cfg.validate()

    def test_validate_passes_when_required_settings_present(self):
        env = {
            "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com",
            "AZURE_OPENAI_DEPLOYMENT": "my-deployment",
        }
        with patch.dict(os.environ, env, clear=True):
            cfg = Config()
        # Should not raise / exit.
        self.assertIsNone(cfg.validate())


if __name__ == "__main__":
    unittest.main()
