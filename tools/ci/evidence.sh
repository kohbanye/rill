#!/bin/bash
set -euo pipefail
usage="usage: evidence.sh OUTPUT_DIRECTORY BUILD_LOG release|rehearsal"
output=$(realpath -m "${1:?$usage}")
build_log=$(realpath "${2:?$usage}")
kind=${3:?$usage}
case "$kind" in release | rehearsal) ;; *) echo "$usage" >&2; exit 2 ;; esac
cd "$(dirname "$0")/../.."
mkdir "$output" "$output/bin" "$output/verdicts"

bazel_bin=$(bazel info bazel-bin)
programs=$(bazel query 'kind("^_binary rule", //examples/...)' | sort)
expected=$(for folder in examples/*/; do name=$(basename "$folder"); echo "//examples/$name:$name"; done | sort)
if [ "$programs" != "$expected" ]; then
  echo "::error::examples/ needs one program for each folder, named like it: expected" $expected "but found" $programs >&2
  exit 1
fi

for folder in examples/*/; do
  name=$(basename "$folder")
  verdict=$bazel_bin/examples/$name/$name.verdict
  [ -s "$verdict" ] || { echo "::error::examples/$name has no verified executable" >&2; exit 1; }
  cp "$verdict" "$output/bin/$name"
  if [ -f "$verdict.axioms" ]; then
    cp "$verdict.axioms" "$output/verdicts/$name.axioms"
  else
    echo "none: the rule of this program lists no axiom, and Rattle refuses a proof that uses one which isn't listed" > "$output/verdicts/$name.axioms"
  fi
done

cp "$build_log" "$output/verdicts/build.log"

rill_commit=$(git rev-parse HEAD)
rattle_commit=$(git -C third_party/rattle rev-parse HEAD)
compiler_sha256=$(sha256sum third_party/rattle/rattle/build/rattle | cut -d' ' -f1)
bazel_version=$(bazel --version)

[ "$kind" = release ] || echo "This was built to try the release workflow. It is no release." > "$output/NOT-A-RELEASE.txt"

{
  echo "kind=$kind"
  echo "built_and_tested=//..."
  echo "executables_here=//examples/..."
  echo "rill_commit=$rill_commit"
  echo "rattle_commit=$rattle_commit"
  echo "rattle_compiler_sha256=$compiler_sha256"
  echo "bazel_version=$bazel_version"
  echo "runner_image=${ImageOS:-unknown} ${ImageVersion:-unknown}"
} > "$output/build-info.txt"
(cd "$output" && find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0r sha256sum) > "$output/SHA256SUMS"
cat "$output/build-info.txt" "$output/SHA256SUMS"
