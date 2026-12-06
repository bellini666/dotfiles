#!/bin/bash
# Assertion helpers for test.sh.

fails=0
absent=0

# Only a sandbox denial counts as denied: a missing path or a stopped daemon also fails.
must_fail() {
  local out
  if out=$(bash -c "$1" 2>&1); then
    echo "OPEN    $1"
    fails=$((fails + 1))
  elif grep -qiE 'operation not permitted|permission denied|error -54' <<<"${out}"; then
    echo "denied  $1"
  elif grep -q 'No such file or directory' <<<"${out}"; then
    echo "absent  $1"
    absent=$((absent + 1))
  else
    echo "UNCLEAR $1: $(tail -1 <<<"${out}")"
    fails=$((fails + 1))
  fi
}

must_pass() {
  if bash -c "$1" >/dev/null 2>&1; then
    echo "ok      $1"
  else
    echo "BROKEN  $1"
    fails=$((fails + 1))
  fi
}
