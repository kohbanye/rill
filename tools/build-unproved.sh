#!/bin/bash
# tools/build-unproved.sh DIRECTORY OUTPUT: builds a program, such as examples/hello, without checking any proof.
# Nothing is guaranteed of the result, not even memory safety, so use it only while developing.
# @req REQ-DX-005
set -euo pipefail

root=$(realpath "$(dirname "$0")/..")
directory=$(realpath --relative-to "$root" "$1")
parent=$(realpath -e "$(dirname "$2")")
output=$parent/$(basename "$2")
[ ! -L "$output" ] || { echo "$output is a symbolic link" >&2; exit 1; }
[ ! -e "$output.axioms" ] || { echo "$output.axioms belongs to a verified build" >&2; exit 1; }
cd "$root"
base=$(realpath "$(bazel info output_base)")
[[ $output != */bazel-out/* ]] || { echo "$output is among the outputs of Bazel, which are of verified builds" >&2; exit 1; }

name=$(basename "$directory")
target=//$directory:$name
standard=(core os access heap global alloc std)
own_libraries="filter('^//', kind('_library rule', deps($target))) except filter('[.]tests$', deps($target))"
libraries=$(bazel query --order_output=deps "$own_libraries" | tac)
direct=$(bazel query "labels(deps, $target)")
main=$(bazel query "labels(root, $target)")
main=${main#//}
read -r -d "" -a libraries <<< "$libraries" || true
read -r -d "" -a direct <<< "$direct" || true

bazel build --output_groups=code "${standard[@]/#/@rattle//library/}" "${libraries[@]}"
bin=$(bazel info bazel-bin)
rattle=$base/external/rattle+/build/rattle

crates=()
for crate in "${standard[@]}"; do crates+=("$crate=$bin/external/rattle+/library/$crate/$crate.rti"); done
for label in "${libraries[@]}"; do
  path=${label#//}
  crates+=("${label##*:}=$bin/${path/://}.rti")
done
"$rattle" build --unproved --crate-name "$name" --output "$output" \
  --library-crates "$(IFS=,; echo "${standard[*]}")" \
  "${crates[@]}" "$name=${main/://},$(IFS=,; echo "${direct[*]##*:}")"
