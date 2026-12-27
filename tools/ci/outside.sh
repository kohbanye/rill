#!/bin/bash
# Uses each library of packages/ from another Bazel module, in a program that names no other one.
set -euo pipefail
cd "$(dirname "$0")/../../tests/outside"
bazel build //...
for package in ../../packages/*/; do
  library=$(basename "$package")
  program=$(grep -l "@rill//packages/$library:" */BUILD.bazel | cut -d/ -f1 || true)
  [ "$(wc -w <<<"$program")" = 1 ] || { echo "tests/outside needs one program that names $library, and has: $program" >&2; exit 1; }
  bazel run "//$program"
done
