#!/bin/bash
# tests/load/unpack-versions.sh FILE: checks out what build-versions.sh has packed, in versions/1, versions/2 and so on, with the servers
# where measure.py looks for them.
set -euo pipefail
file=$(realpath "$1")
cd "$(dirname "$0")/../.."
of_a_hook=$(git rev-parse --local-env-vars)
unset $of_a_hook
tar -xzf "$file"
number=0
while read -r commit; do
  number=$((number + 1))
  git worktree add --detach "versions/$number" "$commit"
  cp -r "built/$commit/bazel-bin" "versions/$number/"
done < built/order
