#!/bin/bash
set -euo pipefail
output=$(realpath -m "${1:?usage: evidence.sh OUTPUT_DIRECTORY BUILD_LOG}")
build_log=$(realpath "${2:?usage: evidence.sh OUTPUT_DIRECTORY BUILD_LOG}")
cd "$(dirname "$0")/../.."
mkdir -p "$output/bin" "$output/verdicts"

bazel_bin=$(bazel info bazel-bin)
executables=0
while IFS= read -r verdict; do
  name=$(echo "${verdict#"$bazel_bin"/}" | sed 's/\.verdict$//' | tr / _)
  cp "$verdict" "$output/bin/$name"
  if [ -f "$verdict.axioms" ]; then
    cp "$verdict.axioms" "$output/verdicts/$name.axioms"
  else
    : > "$output/verdicts/$name.axioms"
  fi
  executables=$((executables + 1))
done < <(find "$bazel_bin" -name '*.verdict' -type f -size +0 -not -path '*/external/*')

cp "$build_log" "$output/verdicts/build.log"

if [ "$executables" -eq 0 ]; then
  echo "::error::no verified executable was found" >&2
  exit 1
fi

{
  echo "rill_commit=$(git rev-parse HEAD)"
  echo "rattle_commit=$(git -C third_party/rattle rev-parse HEAD)"
  echo "rattle_compiler_sha256=$(sha256sum third_party/rattle/rattle/build/rattle | cut -d' ' -f1)"
  echo "bazel_version=$(bazel --version)"
} > "$output/build-info.txt"
(cd "$output" && find bin verdicts -type f | sort | xargs -r sha256sum) > "$output/SHA256SUMS"
cat "$output/build-info.txt" "$output/SHA256SUMS"
