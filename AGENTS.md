# AGENTS.md

This file provides guidance to Claude Code (claude.ai/code) and other coding agents when working with code in this repository.

## Commands

```sh
prek run --files <changed files>            # formatters, linters, ty and the agent self-checks
ruff check --no-fix <files>
ty check                                    # whole repo, every rule is an error
python3 -I agents/hooks/pre-tool-use/test_lint_prose.py    # one self-check
```

The `test_*.py` files are plain scripts, not pytest suites: each runs its cases and exits non-zero on failure. The hook self-checks need `yq`.

These change the machine, so the user runs them from a normal shell:

```sh
bootstrap                                   # update everything
bootstrap --only dotfiles                   # one part; --dry-run previews
mise -C ~/.dotfiles run agents:sync         # update the agent CLIs, then sync skills, hooks and plugins
```

`nono/test.sh` asserts the sandbox boundary. Run it with `bash ~/.dotfiles/nono/test.sh` inside a sandboxed agent session started outside this repository; it refuses to run anywhere else.

## How files reach the machine

- `mise.toml` is the install manifest: its `[dotfiles]` table maps each source to its target, and it also holds system packages and the bootstrap tasks. `mise.macos.toml` and `mise.linux.toml` add per-OS hooks. A new config file needs an entry in `[dotfiles]`.
- `mise/` is a different thing: it is the global `~/.config/mise`, with the CLI tools, environment variables and shell aliases for every shell.
- Most targets are symlinks, so an edit here is live immediately, including for the running agent session.
- `agents/claude.json` and `agents/codex.toml` are the exception. They are merged into the real settings files, so edits need `bootstrap --only dotfiles`.
- On macOS, bootstrap prunes brew packages that `mise.toml` does not declare.
- New CLI tools go in `mise/config.toml` as `latest`.

## Agent configuration

skillshare distributes `agents/` to three targets, all declared in `agents/skillshare.yaml`: `claude` (`~/.claude`), `claude-sc` (`~/dev/sc/.claude`) and `codex`. Skills, subagents, hooks, MCP servers and plugins are added there, not installed natively in each agent.

- Existing skills are symlinked into the targets. Adding or removing one, or changing hooks, MCP servers or plugins in `skillshare.yaml`, needs a sync.
- `agents/extras/instructions/AGENTS.md` is the user's global instructions for every project, installed as `~/.claude/CLAUDE.md`. This file covers only this repository.
- `agents/skills/{diagnosing-bugs,grilling,humanizer}` come from upstream and are tracked by hash in `agents/skills/.metadata.json`. Do not edit or reformat them; `skillshare update` refreshes them.

### Hooks

The scripts in `agents/hooks/pre-tool-use/` read the tool call as JSON on stdin and print a deny decision, or nothing to allow it. `lib/hooks.py` handles that protocol and `lib/shell.py` splits shell commands.

- They fail open: an exception is logged to `~/.claude/hooks-logs/` and the call goes ahead.
- They are guards against accidents. The nono sandbox is the security boundary.
- They run under `python3 -I -S`, so they can import only the standard library and `lib/`.
- `lib/testing.py` reads each hook's command and matcher from `skillshare.yaml`, so the self-checks also cover that wiring.

## Sandbox

`bin/` comes first on `PATH`, and `bin/claude` and `bin/codex` are symlinks to `bin/safe`, which finds the real binary and runs it inside [nono](https://nono.sh). Admin subcommands such as `claude update` and `codex login` bypass the sandbox.

- `nono/safe.json` applies to every sandboxed program and grants no credentials.
- `nono/agent.json` adds what the agents need, on top of the `nolabs-ai/claude` or `nolabs-ai/codex` pack.
- `nono/docker.json` and `nono/rex.json` are opt-in per session, for example `NONO_EXTENDS=docker claude`.
- `NONO_ALLOW`, `NONO_READ` and `NONO_ENV_PASS` add paths and variables for one session or project.

nono drops grants for paths that do not exist at startup, so `bin/safe` creates some of them first. Environment variables reach a program only if a profile lists them in `allow_vars`. When a profile changes, update the matching assertion in `nono/test.sh`.

`bin/safe` must work on macOS (`nono wrap`, `/bin/bash` 3.2) and Linux (`nono run`). It runs outside the sandbox with only the `PATH` entries that `trusted_path` lists, because a project can add ones that agents write to. A new directory for command-line tools needs an entry there, or sandboxed programs may not find them.

## Neovim

`vim/` is `~/.config/nvim`, running the latest stable Neovim with lazy.nvim. Plugins are declared in `lua/plugins.lua`, with longer setups in `lua/config/`. Per-server LSP settings are in `after/lsp/`, so they override nvim-lspconfig. `cmds` and `mappings` load on lazy.nvim's `VeryLazy` event.
