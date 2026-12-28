#!/bin/bash
# tests/load/checkouts.sh VERSION...: checks each version out in versions/1, versions/2 and so on. A version is a commit, or `baseline`
# for the one that tests/load/baseline names.
set -euo pipefail
cd "$(dirname "$0")/../.."
number=0
for version; do
  [ "$version" != baseline ] || version=$(cat tests/load/baseline)
  number=$((number + 1))
  git worktree add --detach "versions/$number" "$version"
done
