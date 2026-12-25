#!/usr/bin/env bash
# Print the id of a git tree holding the working state: tracked, staged and untracked files.
# Uses a copy of the index, so the real index and the working tree stay as they are.
# Leaves out new secrets and untracked files over 100 KB, and names the large ones on stderr.
# Files already in HEAD always stay.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
tmp=$(mktemp -d)
trap 'rm -rf "${tmp}"' EXIT

# Copying keeps the stat data, so git re-reads only changed files. A repo without an index starts empty.
index=$(git rev-parse --git-path index)
if [ -f "${index}" ]; then
  cp "${index}" "${tmp}/index"
fi
export GIT_INDEX_FILE="${tmp}/index"

secrets=()
excludes=()
for pattern in '.env*' '*.env' '*.pem' '*.key' '*.p12' '*.pfx' '*id_rsa*' '*id_ed25519*' '*credentials*.json' .netrc .npmrc .pypirc; do
  secrets+=(":(icase,glob)**/${pattern}")
  excludes+=(":(exclude,icase,glob)**/${pattern}")
done

git add -u
git diff --cached --name-only -z --no-renames --diff-filter=A -- "${secrets[@]}" |
  git update-index --force-remove -z --stdin
git ls-files -z --others --exclude-standard -- . "${excludes[@]}" |
  perl -0 -ne 'chomp; if ((lstat)[7] <= 102400) { print "$_\0" } else { print STDERR "skipped, over 100 KB: $_\n" }' |
  git update-index --add -z --stdin
git write-tree
