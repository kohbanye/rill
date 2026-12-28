#!/bin/bash
# tests/load/build-versions.sh OUTPUT VERSION...: packs the verified servers of each version for unpack-versions.sh. A version is a
# commit, or `baseline` for the one that tests/load/baseline names. What built/COMMIT has whole isn't built again. A baseline whose
# proofs take over 30 minutes is left out. It is for a runner of GitHub, and leaves its checkouts there.
set -euo pipefail
output=$(realpath "$1")
shift
cd "$(dirname "$0")/../.."
of_a_hook=$(git rev-parse --local-env-vars)
unset $of_a_hook
servers=(tests/live/echo_server examples/notes)
TIMED_OUT=124

is_whole() {
  [ -f "built/$1/sha256" ] && (cd "built/$1" && [ "$(wc -l < sha256)" = "${#servers[@]}" ] && sha256sum --check --quiet --strict sha256)
}

build() {
  git worktree add --detach "versions/$1" "$1"
  git -C "versions/$1" submodule update --init
  "versions/$1/tools/ci/install-rattle.sh"
  "versions/$1/tools/ci/configure-bazel.sh"
  cd "versions/$1"
  timeout "$2" bazel build "${servers[@]/#///}"
  cd ../..
  for server in "${servers[@]}"; do
    mkdir -p "built/new/bazel-bin/$server"
    cp "versions/$1/bazel-bin/$server/${server##*/}" "built/new/bazel-bin/$server/"
  done
  (cd built/new && find bazel-bin -type f -exec sha256sum {} + > sha256)
  mv built/new "built/$1"
}

mkdir -p built
: > built/order
for version; do
  limit=5h
  if [ "$version" = baseline ]; then
    version=$(cat tests/load/baseline) limit=30m
    if [[ ! $version =~ ^[0-9a-f]{40}$ ]] || [ "$(git cat-file -t "$version")" != commit ] || ! git merge-base --is-ancestor "$version" HEAD; then
      echo "::error::tests/load/baseline has to name an earlier commit of this branch, in full"
      exit 1
    fi
  fi
  commit=$(git rev-parse --verify "$version^{commit}")
  if ! is_whole "$commit"; then
    rm -rf "built/$commit" built/new
    # Not as the condition of an `if`, where Bash goes on after a command that failed.
    set +e
    (set -e; build "$commit" "$limit")
    status=$?
    set -e
    if [ "$limit" = 30m ] && [ $status = $TIMED_OUT ]; then
      git worktree remove --force "versions/$commit"
      echo "::warning::The baseline $commit is left out, since its proofs take over $limit"
      continue
    fi
    [ $status = 0 ] || exit $status
  fi
  echo "$commit" >> built/order
done
while read -r commit; do echo "$commit"; cat "built/$commit/sha256"; done < built/order
sort -u built/order | sed 's,^,built/,' | xargs tar -czf "$output" built/order
