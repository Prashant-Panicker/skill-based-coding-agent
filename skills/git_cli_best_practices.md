# Git CLI Best Practices

Reference for how this agent should use git via `run_shell`/`git_diff` when
inspecting or committing changes. Never run a destructive/history-rewriting
command (see list below) without explicit user confirmation — `run_shell`
already requires confirmation unless auto-approve is on, but call out the
risk in the command description so the user isn't confirming blind.

## Inspecting state (safe, read-only)
- `git status -sb` — quick, short-form status with branch info.
- `git diff` / `git diff --staged` — unstaged vs staged changes (the
  agent's `git_diff` tool wraps the unstaged form).
- `git log --oneline --graph --decorate -20` — recent history at a glance.
- `git show <sha>` — inspect a specific commit's full diff.
- `git blame -L <start>,<end> -- <file>` — find out when/why a specific
  block of code was introduced, useful before "fixing" something that might
  be intentional.
- `git diff main...HEAD` — what a feature branch actually changes relative
  to where it forked from `main` (three-dot diff), which is usually more
  useful for review than `git diff main` (two-dot, includes divergence in
  both directions).

## Making commits
- Stage intentionally: `git add -p` (or `-i`) to review hunks instead of
  `git add .` when a working tree has unrelated changes mixed together.
- Write commit messages as: a short imperative summary line (≤50–72 chars,
  "Fix null check in OrderService", not "Fixed" or "Fixes"), a blank line,
  then body explaining *why* if the change isn't self-evident from the
  diff.
- One logical change per commit. Don't bundle an unrelated refactor with a
  bug fix — split with `git add -p` + multiple commits, or
  `git commit --amend`/interactive rebase before pushing if not yet shared.
- Never commit secrets/credentials; if one slips into a commit that hasn't
  been pushed yet, `git reset` and redo — if it's already pushed, treat the
  credential as compromised and rotate it (history rewriting after a push
  doesn't retroactively protect a leaked secret others may have already
  fetched).

## Branching
- Branch names: `type/short-description` (e.g. `fix/order-null-ref`,
  `feat/checkout-retry`) — match whatever convention the repo already uses
  if one is visible in recent branch/PR history.
- `git fetch && git rebase origin/main` (or `git pull --rebase`) to keep a
  feature branch current, rather than merge commits cluttering a linear
  history — unless the team's convention is merge commits, in which case
  follow that instead.
- Delete merged branches locally (`git branch -d`) and remotely
  (`git push origin --delete <branch>`) after merge to keep the branch list
  clean — never `-D` (force-delete) without confirming the branch is
  actually merged.

## Commands that need extra caution (confirm loudly, explain the effect)
- `git push --force` — only ever on a branch no one else has pulled;
  prefer `git push --force-with-lease` which fails safely if the remote has
  commits you haven't seen, instead of blindly overwriting them.
- `git reset --hard` — discards uncommitted work permanently; confirm the
  user doesn't need the working-tree changes first.
- `git rebase` (interactive or not) on a shared/pushed branch — rewrites
  history other people may have already based work on; fine on a
  private/unshared branch, risky otherwise.
- `git clean -fd` — deletes untracked files/directories; run
  `git clean -ndf` (dry run) first to show what would be removed.
- `git checkout .` / `git restore .` — discards all uncommitted changes in
  the working tree; this is the "undo everything the agent just did" escape
  hatch mentioned in this project's own README, so it's expected to be used
  when a session goes wrong, but still confirm before running it on the
  user's behalf.

## Useful for PR-style workflows
- `git log --stat origin/main..HEAD` — files touched and line counts for a
  branch not yet merged, good for a quick "what does this PR touch" summary
  before writing a description.
- `gh pr diff` / `gh pr view --json files,additions,deletions` (if the
  GitHub CLI `gh` is installed and authenticated) for richer PR metadata
  than raw git alone provides.
- Squash-merge vs merge-commit vs rebase-merge is a repo/team policy
  decision — check for a CONTRIBUTING.md or existing merged-PR pattern
  before assuming one.
