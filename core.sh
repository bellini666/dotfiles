#!/bin/bash

if [ "${_DEFAULTS_SOURCED}" = "1" ]; then
  return
fi

export LANG=en_US.UTF-8

export DOTFILES_DIR="${HOME}/.dotfiles"

# XDG Base Directory Specification
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-${HOME}/.config}"
export XDG_DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
export XDG_STATE_HOME="${XDG_STATE_HOME:-${HOME}/.local/state}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-${HOME}/.cache}"

if [ -x "/opt/homebrew/bin/brew" ]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
elif [ -d "/opt/homebrew/bin" ]; then
  # mise pours formulae into this prefix without installing Homebrew itself.
  export PATH=/opt/homebrew/bin:/opt/homebrew/sbin:${PATH}
fi

if [ -d "${HOME}/.local/bin" ]; then
  export PATH=${HOME}/.local/bin:${PATH}
fi

if [ -d "${HOME}/.bin" ]; then
  export PATH=${HOME}/.bin:${PATH}
fi

if [ -d "${HOME}/bin" ]; then
  export PATH=${HOME}/bin:${PATH}
fi

if [ -d "${HOME}/.rd/bin/" ]; then
  export PATH=${HOME}/.rd/bin/:${PATH}
fi

# First, so the nono wrappers in bin/ shadow the real claude and codex.
export PATH=${DOTFILES_DIR}/bin:${PATH}

export EDITOR=nvim
export GIT_SSH=ssh

# less: keep colors (R) and leave output in scrollback instead of the
# alternate screen (X). No F: it skips paging on some long outputs.
export LESS=-RX

# go
export GOPATH="${HOME}/.go"

# perl
export PERL_LOCAL_LIB_ROOT="${HOME}/.local/perl"

# pip
export PIP_REQUIRE_VIRTUALENV=true

# ripgrep
export RIPGREP_CONFIG_PATH="${DOTFILES_DIR}/rg/ripgreprc"

function bootstrap() { (
  # mise reads .miserc.toml before it applies -C, so this has to cd.
  cd "${DOTFILES_DIR}" || exit 1
  git pull origin master || true
  mise self-update -y || true
  mise bootstrap --yes --force-dotfiles --update --upgrade "${@}"
); }

export _DEFAULTS_SOURCED="1"
