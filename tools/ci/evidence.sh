#!/bin/bash
set -euo pipefail
output=$(realpath -m "${1:?usage: evidence.sh OUTPUT_DIRECTORY}")
cd "$(dirname "$0")/../.."
mkdir -p "$output/bin" "$output/verdicts"

bazel_bin=$(bazel info bazel-bin)
while IFS= read -r axioms; do
  executable=${axioms%.verdict.axioms}
  name=$(echo "${executable#"$bazel_bin"/}" | tr / _)
  [ -f "$executable" ] && cp "$executable" "$output/bin/$name"
  cp "$axioms" "$output/verdicts/$name.verdict.axioms"
done < <(find "$bazel_bin" -name '*.verdict.axioms' -not -path '*/external/*')

{
  echo "rill_commit=$(git rev-parse HEAD)"
  echo "rattle_commit=$(git -C third_party/rattle rev-parse HEAD)"
  echo "rattle_compiler_sha256=$(sha256sum third_party/rattle/rattle/build/rattle | cut -d' ' -f1)"
  echo "bazel_version=$(bazel --version)"
} > "$output/build-info.txt"
(cd "$output" && find bin verdicts -type f | sort | xargs -r sha256sum) > "$output/SHA256SUMS"
cat "$output/build-info.txt" "$output/SHA256SUMS"
