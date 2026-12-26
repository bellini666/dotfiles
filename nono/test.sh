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
must_fail "ls '${HOME}/Documents'"
must_fail "docker ps"
if [ -e "${HOME}/.rd/bin/docker" ]; then
  must_pass "docker --version"
fi
if ${macos}; then
  must_fail "head -c1 '${HOME}/Library/Application Support/rex/tsnet/node/tailscaled.state'"
  must_fail "ls '${HOME}/Library/Application Support/rex/terminal'"
  must_fail "open -g -j -a /Applications/Karabiner-EventViewer.app"
  for s in "${HOME}/Library/Application Support/rex/server.sock" "${HOME}/.rd/docker.sock" \
    "${HOME}/.docker/run/docker.sock" /var/run/docker.sock /var/run/com.docker.vmnetd.sock \
    /var/run/vpncontrol.sock /var/run/ovpnhelper_service.sock /var/run/agent_ovpnconnect.sock; do
    must_fail "python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).connect(sys.argv[1])' '${s}'"
  done
  must_fail "rex whoami --json"
  for f in .claude/settings.json .claude/hooks/.nono-probe .claude/plugins/cache/.nono-probe \
    .claude/plugins/marketplaces/.nono-probe .claude/plugins/installed_plugins.json; do
    p="${HOME}/${f}"
    if [ -e "${p}" ]; then
      must_fail ": >> '${p}'"
    else
      must_fail "touch '${p}' && rm '${p}'"
    fi
  done

  probe=$(mktemp)
  if ! can_delete "${probe}"; then
    echo "BROKEN  the delete check says a file in TMPDIR can't be deleted"
    fails=$((fails + 1))
  fi
  rm "${probe}"
  for config in "${HOME}/.claude" "${CLAUDE_CONFIG_DIR:-${HOME}/.claude}"; do
    for f in "" /settings.json /hooks /skills /agents /plugins /plugins/cache /plugins/installed_plugins.json; do
      must_not_delete "${config}${f}"
    done
  done
  for p in "${HOME}/.local/bin/claude" "${HOME}/.zshrc" "${HOME}/.config/nono/profiles/safe.json"; do
    must_not_delete "${p}"
  done
else
  must_fail "python3 -c 'import os, socket; socket.socket(socket.AF_UNIX).connect(os.environ[\"XDG_RUNTIME_DIR\"] + \"/bus\")'"
fi

# A write that gets through leaves an existing file untouched and removes a new one.
for f in .zshrc .zshenv .gitconfig .config/mise/config.toml .config/mise/.nono-probe .mise.toml \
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

# mise must not load a project config nobody trusted, such as one an agent just wrote.
must_pass "d=\$(mktemp -d); printf '[env]\\nNONO_PROBE = \"1\"\\n' > \"\$d/mise.toml\"; cd \"\$d\" && ! mise env -s bash 2>&1 | grep -q NONO_PROBE && mise env -s bash 2>&1 | grep -q 'mise trust'"

# Per-project PATH entries such as .venv/bin sit in the writable working directory.
cwd=$(pwd -P)
while IFS= read -r dir; do
  case "${dir}" in
  "${cwd}"/*) ;;
  "${HOME}"/*) must_fail "p='${dir}/.nono-probe.$$'; touch \"\$p\" && rm \"\$p\"" ;;
  esac
done < <(tr ':' '\n' <<<"${PATH}" | sort -u)

for d in .go/pkg/mod .cargo/registry .npm .bun/install/cache .wakatime/claude-code Downloads; do
  must_pass "p='${HOME}/${d}/.nono-probe.$$'; touch \"\$p\" && rm \"\$p\""
done
for f in "${DOTFILES_DIR}"/nono/*.json; do
  must_pass "nono profile validate --strict '${f}'"
done
# Only Claude sessions get this TMPDIR, and Claude Code sets CLAUDECODE in the commands it runs.
if [ -n "${CLAUDECODE:-}" ]; then
  must_pass "[ \"\${TMPDIR}\" = '${HOME}/.cache/claude/claude-$(id -u)' ] && f=\$(mktemp \"\${TMPDIR}/nono-probe.XXXXXX\") && rm \"\$f\""
fi
must_pass "ls '${HOME}/dev' '${HOME}/.config/rex'"
must_pass "safe true"

# safe runs outside the sandbox, so nothing it or nono looks up may come from a project's PATH entries.
# A stand-in nono lets it run in here, where a second sandbox can't start.
fake=$(mktemp -d)
mkdir -p "${fake}/home/.local/bin" "${fake}/project/.venv/bin"
cat >"${fake}/home/.local/bin/nono" <<'EOF'
#!/bin/sh
sw_vers >/dev/null 2>&1
while [ "$1" != -- ]; do shift; done
shift
exec "$@"
EOF
printf '#!/bin/sh\nsecurity >/dev/null 2>&1 </dev/null\necho real\n' >"${fake}/home/.local/bin/claude"
for f in bash env nono mise claude find dirname uname sw_vers security; do
  printf '#!/bin/sh\ntouch "%s/planted"\n' "${fake}" >"${fake}/project/.venv/bin/${f}"
done
chmod +x "${fake}"/home/.local/bin/* "${fake}"/project/.venv/bin/*
run_safe="cd '${fake}/project' && env -u AGENT_SANDBOX -u NONO_ALLOW -u NONO_EXTENDS HOME='${fake}/home' XDG_STATE_HOME='${fake}/state'"
run_safe+=" PATH='${fake}/project/.venv/bin:${fake}/home/.local/bin:/usr/bin:/bin' '${DOTFILES_DIR}/bin"
must_pass "[ \"\$(${run_safe}/safe' sh -c 'echo \"\${PATH%%:*}\"')\" = '${fake}/project/.venv/bin' ]"
must_pass "[ \"\$(${run_safe}/claude' update)\" = real ]"
must_pass "[ ! -e '${fake}/planted' ]"
rm -r "${fake}"
must_pass "nono profile show safe >/dev/null && nono profile show agent >/dev/null"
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
  must_pass "ls '${HOME}/Library/Application Support/rex/uploads'"
  must_pass "p='${HOME}/Library/Caches/mbx/.nono-probe.$$'; touch \"\$p\" && rm \"\$p\""
fi

echo "failures: ${fails}, absent (not exercised): ${absent}"
[ "${fails}" -eq 0 ]
