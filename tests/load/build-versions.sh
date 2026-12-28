#!/bin/bash
# tests/load/build-versions.sh OUTPUT: builds the servers of all that checkouts.sh has checked out, without proofs, and packs them so that
# measure.py finds them once OUTPUT is unpacked beside other checkouts of the same versions.
set -euo pipefail
cd "$(dirname "$0")/../.."
servers=$(mktemp -d)
for version in versions/*; do
  git -C "$version" submodule update --init
  "$version/tools/ci/install-rattle.sh"
  "$version/tools/ci/configure-bazel.sh"
  for program in tests/live/echo_server examples/notes; do
    folder=$servers/$version/bazel-bin/$program
    mkdir -p "$folder"
    "$version/tools/build-unproved.sh" "$version/$program" "$folder/${program##*/}"
  done
done
find "$servers" -type f -exec sha256sum {} +
tar -czf "$1" -C "$servers" versions
rm -r "$servers"
