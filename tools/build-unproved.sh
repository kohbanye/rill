#!/bin/bash
# tools/build-unproved.sh DIRECTORY OUTPUT: builds a program, such as examples/hello, without checking any proof.
# The program is in this checkout, or in another repository that uses it as its module `rill`.
# Nothing is guaranteed of the result, not even memory safety, so use it only while developing.
# @req REQ-DX-005
set -euo pipefail

root=$(realpath "$1")
while [ ! -f "$root/MODULE.bazel" ]; do
  [ "$root" != / ] || { echo "$1 is in no Bazel module" >&2; exit 1; }
  root=$(dirname "$root")
done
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
used="$target" before=
while [ "$used" != "$before" ]; do
  before=$used
  used=$(bazel query "filter('^(@@rill[+])?//', set($before) union labels(deps, set($before)))")
done
libraries=$(bazel query --order_output=deps "deps($target) intersect (set($used) except $target)" | tac)
direct=$(bazel query "labels(deps, $target)")
main=$(bazel query "labels(root, $target)")
main=${main#//}
rule=$(bazel query --output=build "$target")
sizes=()
for size in stack_size table_space; do
  bytes=$(sed -n "s/^  $size = \"\(.*\)\",\$/\1/p" <<< "$rule")
  [ -z "$bytes" ] || sizes+=("--${size/_/-}" "$bytes")
done
read -r -d "" -a libraries <<< "$libraries" || true
read -r -d "" -a direct <<< "$direct" || true

# Settings of the user must not leave out this build, or it would link what an earlier one has made.
bazel build --build --analyze --build_tag_filters= --build_tests_only=false --remote_download_outputs=all --output_groups=code,-default "${standard[@]/#/@rattle//library/}" "${libraries[@]}"
bin=$(bazel info bazel-bin)
rattle=$base/external/rattle+/build/rattle

crates=()
for crate in "${standard[@]}"; do crates+=("$crate=$bin/external/rattle+/library/$crate/$crate.rti"); done
for label in "${libraries[@]}"; do
  path=${label#*//}
  [ "$path" = "${label#//}" ] || path=external/rill+/$path
  crates+=("${label##*:}=$bin/${path/://}.rti")
done
"$rattle" build --unproved --crate-name "$name" --output "$output" "${sizes[@]}" \
  --library-crates "$(IFS=,; echo "${standard[*]}")" \
  "${crates[@]}" "$name=${main/://},$(IFS=,; echo "${direct[*]##*:}")"
