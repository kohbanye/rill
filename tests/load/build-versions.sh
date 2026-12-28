#!/bin/bash
# tests/load/build-versions.sh OUTPUT VERSION...: packs the verified servers of each version for unpack-versions.sh. A version is a
# commit, or `baseline` for the one that tests/load/baseline names. What built/COMMIT has already isn't built again. A baseline whose
# proofs take too long is left out.
set -euo pipefail
output=$(realpath "$1")
shift
cd "$(dirname "$0")/../.."
servers=(tests/live/echo_server examples/notes)

build() {
  git worktree add --detach "versions/$1" "$1"
  git -C "versions/$1" submodule update --init
  "versions/$1/tools/ci/install-rattle.sh"
  "versions/$1/tools/ci/configure-bazel.sh"
  (cd "versions/$1" && timeout "$2" bazel build "${servers[@]/#///}") || return 1
  for server in "${servers[@]}"; do
    mkdir -p "built/$1/bazel-bin/$server"
    cp "versions/$1/bazel-bin/$server/${server##*/}" "built/$1/bazel-bin/$server/"
  done
}

mkdir -p built
: > built/order
for version; do
  limit=5h
  [ "$version" != baseline ] || { version=$(cat tests/load/baseline) limit=30m; }
  commit=$(git rev-parse --verify "$version^{commit}")
  if [ ! -d "built/$commit" ] && ! build "$commit" "$limit"; then
    [ "$limit" = 30m ] || exit 1
    echo "::warning::The baseline $commit is left out, since it isn't built after $limit"
    continue
  fi
  echo "$commit" >> built/order
done
find built -type f -name '[a-z]*' ! -name order -exec sha256sum {} +
sort -u built/order | sed 's,^,built/,' | xargs tar -czf "$output" built/order
