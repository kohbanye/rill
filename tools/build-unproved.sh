#!/bin/bash
# tools/build-unproved.sh DIRECTORY OUTPUT: builds a program, such as examples/hello, without checking any proof.
# Nothing is guaranteed of the result, not even memory safety, so use it only while developing.
# @req REQ-DX-005
set -euo pipefail

root=$(realpath "$(dirname "$0")/..")
directory=$(realpath --relative-to "$root" "$1")
output=$(realpath "$2")
cd "$root"

name=$(basename "$directory")
target=//$directory:$name
standard=(core os access heap global alloc std)
in_packages="filter('^//packages/.*:rill_[a-z]*$', kind(rule, deps($target)))"
mapfile -t packages < <(bazel query --order_output=deps "$in_packages" | tac)
mapfile -t direct < <(bazel query "labels(deps, $target)")
[ ${#direct[@]} -gt 0 ]

bazel build --output_groups=code "${standard[@]/#/@rattle//library/}" "${packages[@]}"
bin=$(bazel info bazel-bin)
rattle=$(bazel info output_base)/external/rattle+/build/rattle

crates=()
for crate in "${standard[@]}"; do crates+=("$crate=$bin/external/rattle+/library/$crate/$crate.rti"); done
for label in "${packages[@]}"; do
  path=${label#//}
  crates+=("${label##*:}=$bin/${path/://}.rti")
done
"$rattle" build --unproved --crate-name "$name" --output "$output" \
  --library-crates "$(IFS=,; echo "${standard[*]}")" \
  "${crates[@]}" "$name=$directory/src/main.rt,$(IFS=,; echo "${direct[*]##*:}")"
