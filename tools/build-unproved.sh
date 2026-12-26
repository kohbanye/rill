#!/bin/bash
# tools/build-unproved.sh DIRECTORY OUTPUT: builds a program, such as examples/hello, without checking any proof.
# Nothing is guaranteed of the result, not even memory safety, so use it only while developing.
# @req REQ-DX-005
set -euo pipefail
cd "$(dirname "$0")/.."

directory=$1 output=$2
name=$(basename "$directory")
standard=(core os access heap global alloc std)
packages=(spec codec db http server web)

labels=()
for crate in "${standard[@]}"; do labels+=("@rattle//library/$crate"); done
for crate in "${packages[@]}"; do labels+=("//packages/$crate:rill_$crate"); done
bazel build --output_groups=code "${labels[@]}"
bin=$(bazel info bazel-bin)
rattle=$(bazel info output_base)/external/rattle+/build/rattle

crates=() names=()
for crate in "${standard[@]}"; do crates+=("$crate=$bin/external/rattle+/library/$crate/$crate.rti"); done
for crate in "${packages[@]}"; do crates+=("rill_$crate=$bin/packages/$crate/rill_$crate.rti"); names+=("rill_$crate"); done
"$rattle" build --unproved --crate-name "$name" --output "$output" \
  --library-crates "$(IFS=,; echo "${standard[*]}")" \
  "${crates[@]}" "$name=$directory/src/main.rt,core,std,$(IFS=,; echo "${names[*]}")"
