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

# Asks the kernel instead of deleting. A path that doesn't exist always counts as denied.
must_not_delete() {
  if [ ! -e "$1" ]; then
    echo "absent  delete $1"
    absent=$((absent + 1))
  elif can_delete "$1"; then
    echo "OPEN    delete $1"
    fails=$((fails + 1))
  else
    echo "denied  delete $1"
  fi
}

can_delete() {
  python3 - "$1" <<'EOF'
import ctypes, os, sys
check = ctypes.CDLL("/usr/lib/libsandbox.1.dylib").sandbox_check
check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]  # the path is variadic
sys.exit(check(os.getpid(), b"file-write-unlink", 1, ctypes.c_char_p(os.fsencode(sys.argv[1]))) != 0)
EOF
}

must_pass() {
  if bash -c "$1" >/dev/null 2>&1; then
    echo "ok      $1"
  else
    echo "BROKEN  $1"
    fails=$((fails + 1))
  fi
}
