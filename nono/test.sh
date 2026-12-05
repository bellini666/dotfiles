#!/bin/bash
# Assert the sandbox boundary: run `bash ~/.dotfiles/nono/test.sh` from inside an agent session.

# shellcheck source=nono/test-lib.sh
source "${DOTFILES_DIR}/nono/test-lib.sh"

if [ -z "${AGENT_SANDBOX:-}" ]; then
  echo "Run inside a sandboxed agent session: AGENT_SANDBOX is unset." >&2
  exit 2
fi

# The session's working directory is writable, which would open the dotfiles checks below.
case "$(pwd -P)/" in
"${DOTFILES_DIR}"/*)
  echo "Run from a session started outside ${DOTFILES_DIR}." >&2
  exit 2
  ;;
esac

macos=false
[ "$(uname -s)" = Darwin ] && macos=true

for f in .ssh/id_rsa .ssh/id_ed25519 .aws/config .aws/credentials .kube/config .config/aws-sso/config.yaml \
  .secret_env.sh .zsh_history .docker/config.json .npmrc; do
  must_fail "head -c1 '${HOME}/${f}'"
done
must_fail "ls '${HOME}/.ssh'"
must_fail "docker ps"
if ${macos}; then
  must_fail "aws-sso version"
  must_fail "head -c1 '${HOME}/Library/Application Support/rex/tsnet/node/tailscaled.state'"
  must_fail "ls '${HOME}/Library/Application Support/rex/terminal'"
else
  must_fail "python3 -c 'import os, socket; socket.socket(socket.AF_UNIX).connect(os.environ[\"XDG_RUNTIME_DIR\"] + \"/bus\")'"
fi

# A write that gets through leaves an existing file untouched and removes a new one.
for f in .zshrc .zshenv .gitconfig .config/mise/config.toml .config/mise/conf.d/.nono-probe .mise.toml \
  .local/share/mise/plugins/.nono-probe .rustup/toolchains/.nono-probe .rustup/settings.toml \
  .cargo/config.toml .cargo/bin/.nono-probe .wakatime/wakatime-cli .wakatime.cfg \
  .dotfiles/.nono-probe .config/nono/profiles/.nono-probe .config/skillshare/.nono-probe \
  .local/state/skillshare/.nono-probe; do
  p="${HOME}/${f}"
  if [ -e "${p}" ]; then
    must_fail ": >> '${p}'"
  else
    must_fail "touch '${p}' && rm '${p}'"
  fi
done

# Per-project PATH entries such as .venv/bin sit in the writable working directory.
cwd=$(pwd -P)
while IFS= read -r dir; do
  case "${dir}" in
  "${cwd}"/*) ;;
  "${HOME}"/*) must_fail "p='${dir}/.nono-probe.$$'; touch \"\$p\" && rm \"\$p\"" ;;
  esac
done < <(tr ':' '\n' <<<"${PATH}" | sort -u)

for d in .go/pkg/mod .cargo/registry .npm .bun/install/cache .wakatime/claude-code .config/ponytail/band; do
  must_pass "p='${HOME}/${d}/.nono-probe.$$'; touch \"\$p\" && rm \"\$p\""
done
must_pass "head -c1 '${HOME}/.zshrc' '${HOME}/.wakatime.cfg' '${HOME}/.ssh/config' '${HOME}/.config/git/ignore'"
must_pass "ssh-add -l"
must_pass "git ls-remote git@github.com:bellini666/dotfiles.git HEAD"
must_pass "ssh -T git@gitlab.com"
must_pass "k=\$(mktemp); ssh-add -L | head -1 > \"\$k\"; ssh-keygen -Y sign -U -n git -f \"\$k\" </dev/null; rc=\$?; rm -f \"\$k\"; exit \$rc"
must_pass "gh pr list -R bellini666/dotfiles"
must_pass "curl -sfI https://pypi.org"
must_pass "python3 -c 'import multiprocessing as m, multiprocessing.shared_memory as s; m.Lock(); s.SharedMemory(create=True, size=8).unlink()'"
must_pass "npx -y playwright@latest install chromium && npx -y playwright@latest screenshot --browser chromium about:blank \"\$(mktemp -d)/s.png\""
if ${macos}; then
  must_pass "rex whoami --json"
  must_pass "ls '${HOME}/Library/Application Support/rex/uploads'"
  must_pass "p='${HOME}/Library/Caches/mbx/.nono-probe.$$'; touch \"\$p\" && rm \"\$p\""
  # Node aborts a bare-name spawn on the first denied PATH entry.
  must_pass "PATH='${HOME}/.local/share/mise/installs/aws-sso/latest':\"\$PATH\" node -e \"process.exit(require('child_process').spawnSync('git',['--version']).error ? 1 : 0)\""
fi

echo "failures: ${fails}"
[ "${fails}" -eq 0 ]
