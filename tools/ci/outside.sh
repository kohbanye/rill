#!/bin/bash
# Uses each library of packages/ from another Bazel module, in a program that names no other one.
set -euo pipefail
unset "${!RILL_@}"
cd "$(dirname "$0")/../../tests/outside"
bazel build //...
programs=$(dirname -- */BUILD.bazel)
named=$(
  for program in $programs; do
    bazel query "labels(deps, //$program)" | sed -n 's|^@rill//packages/\(.*\):.*|\1|p' | paste -sd+
  done | sort
)
libraries=$(basename -a ../../packages/*/ | sort)
diff <(echo "$libraries") <(echo "$named") || { echo "tests/outside needs one program for each library, which names no other" >&2; exit 1; }
for program in $programs; do
  bazel run "//$program"
done
