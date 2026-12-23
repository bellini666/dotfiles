---
name: pr
description: Use when the user asks to "commit and open a PR", "commit and create an MR", "ship this as a PR", or to commit, push and open a pull or merge request for the current work. Branches from an optional ticket ID, commits, pushes, opens the GitHub PR or GitLab MR from the repo's template, then watches CI until green.
argument-hint: "[TICKET-123] [repo-path...]"
---

# PR

Detect the forge from `git remote get-url origin`: GitHub uses `gh` and says "PR", GitLab uses `glab` and says "MR". Below, "PR" means either.

## Rules

- PR descriptions:
  - Be _very concise_. Run the `humanizer` skill over the title and description.
  - A small high-level summary, followed by bullet points and numbered lists, not more paragraphs.
  - High level: say what the PR does in plain, informal words, as you'd tell a teammate. Skip class names, function names and mechanics unless the reader needs them to understand the change.
  - For a non-trivial change, add a diagram after the bullets, or in the template's matching section, drawn with the `diagrams` skill. Non-trivial means the PR adds or changes how components connect, a request, job or data flow, or a set of states. Skip it for a change inside one component that the bullets already explain, and for renames, bumps, config and docs.
    - Show what the PR adds or changes, plus only the existing parts it touches. Tag parts `(new)`, `(changed)` or `(removed)`; untagged parts already exist.
    - Every box and arrow comes from the diff or the code it touches. Keep the bullets' level: components and flows, not functions.
    - Paste the checked diagram unchanged in a bare fenced code block. `humanizer` does not touch it.
  - Stick to the PR's own changes. No mention of other PRs in a stack ("merge after #N", "requires !N"), and no "Before merging" section once all its items are done.
  - Without a repo template: no "test plan" or "files changed" sections.
- When a PR must merge after another:
  - GitLab: set an MR dependency from the dependent MR's repo: `glab api -X POST "projects/:id/merge_requests/<iid>/blocks?blocking_merge_request_id=<blocker id>"`. The blocker id is the global `.id` from `glab api "projects/<url-encoded path>/merge_requests/<blocker iid>"`, not its iid, and the blocker may live in another project.
  - GitHub: base the dependent PR on the blocker's branch (`gh pr create --base <blocker branch>`) when both are in the same repo. Across repos, there is no native dependency: ask the user how to track it.
- Fill in the repo's PR template and keep its headings, including a test plan section. No literal placeholders such as `<ticket-id>`: ask, or create the ticket when told to.
- Ticket keys stay out of PR titles. `Related to <TICKET>` carries them.
- Never mark a commit or PR title as breaking (`!`, `BREAKING CHANGE`) unless the user confirmed it: release tooling such as semantic-release cuts a major from it.
- Don't run tests before pushing. The targeted tests already ran during the work; CI runs the rest.

## Repos

With repo paths after the ticket ID, run steps 1 to 4 in each repo, one at a time, from inside that repo's directory. Finish with one table: repo | PR link | CI status. Without repo paths, work in the current repo.

## Steps

### 1. Resolve ticket and branch

- If a ticket ID was given, use it. Otherwise check the branch name and recent commits for one. If the repo's history or template shows tickets are expected and none is known, ask. Otherwise proceed without one.
- Find the default branch: `gh repo view --json defaultBranchRef -q .defaultBranchRef.name` or `glab repo view -F json | jq -r .default_branch`.
- On the default branch, create a branch named by the convention in `CLAUDE.md` or `AGENTS.md` when one is set. Otherwise `<TICKET>-<short-description>` (e.g. `PROJ-1234-add-local-overrides`), or `<type>/<short-description>` without a ticket, and switch to it. On a feature branch, use it as-is.

### 2. Pick the template

- Templates live in `.github/pull_request_template.md`, `.github/PULL_REQUEST_TEMPLATE/*.md`, `docs/pull_request_template.md`, or `.gitlab/merge_request_templates/*.md`.
- With several templates, pick the one matching the work. If `git status` (never `-uall`) shows files under `**/migrations/` and a migration template exists, use it.
- No template: follow the PR rules above.

### 3. Commit, push, open

1. Review `git status` and `git diff`. Stage only the files you worked on, by path, never `git add -A`. Ask about untracked files you didn't create.
2. Commit following the Git rules in `CLAUDE.md` or `AGENTS.md`. With a ticket, the body's last line is `Related to <TICKET>`, after a blank line.
3. If `prek` or `pre-commit` config exists, let the hook run; on failure, fix and commit again (never `--no-verify`).
4. Push with `git push -u origin HEAD`.
5. If a PR already exists for the branch (`gh pr view` / `glab mr view`), go to step 4. Otherwise open one against the default branch, title in the commit format, body from the template with `Related to <TICKET>` at the end when there is a ticket, plus the footer below as the last line, after a blank line:

   ```
   Co-Authored-By: 🤖 <model name> [Claude Code](https://claude.com/claude-code), reviewed by the author
   ```

   In Codex, the link is `[Codex](https://openai.com/codex/)`.

   - GitHub: `gh pr create --base <default> --title ... --body-file <file>`
   - GitLab: `glab api -X POST "projects/:id/merge_requests" -f source_branch=<branch> -f target_branch=<default> -f title="..." -F "description=@<file>" -F remove_source_branch=true`

### 4. Watch CI

1. Take the full 40-char SHA from `git rev-parse HEAD`.
2. From inside the repo, run the `deploy-watch` skill's watcher in the background by its absolute path under that skill's base directory (a sibling of this one): `<deploy-watch dir>/scripts/watch-github.sh <sha>` on GitHub, `<deploy-watch dir>/scripts/watch-gitlab.sh <sha>` on GitLab. The script reads the repo from the current directory. Its exit code is the result: 0 success, 1 failed, 2 canceled, 3 no CI appeared, 4 waiting on a manual job or approval, 5 API unreachable, 6 skipped with no jobs run, 7 still running at the 1-hour limit. Only 0 counts as green; report any other non-failure code and stop.
3. If the PR intentionally needs an unreleased dependency and the failures come from that, stop and report "waiting on dependency release". On any other failure, read the failed job's log (`gh run view <run-id> --log-failed` or `glab ci trace <job-id>`), fix the root cause, commit, push, and go back to 1. Retry an infra flake once without changes. When a test that compares output passes locally and fails in CI, check for ANSI color codes: CI often forces or disables color.
4. Stop after 3 fix rounds and report the failing job, its log excerpt, and the hypothesis.
