#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source tools/ci/rattle-toolchain.env

output=${GITHUB_OUTPUT:-/dev/stdout}
destination=third_party/rattle/rattle/build

if [ -z "$RATTLE_SHA256" ]; then
  echo "::notice::No Rattle compiler is pinned in tools/ci/rattle-toolchain.env yet, so proofs are not checked."
  echo "available=false" >> "$output"
  exit 0
fi

submodule_commit=$(git -C third_party/rattle rev-parse HEAD)
if [ "$submodule_commit" != "$RATTLE_COMMIT" ]; then
  echo "::error::third_party/rattle is at $submodule_commit, but the pinned compiler is for $RATTLE_COMMIT"
  exit 1
fi

mkdir -p "$destination"
curl --fail --silent --show-error --location --proto =https --retry 3 --output "$destination/rattle" \
  "https://github.com/kohbanye/rill/releases/download/$RATTLE_RELEASE/rattle"
echo "$RATTLE_SHA256  $destination/rattle" | sha256sum --check --strict
chmod +x "$destination/rattle"
echo "available=true" >> "$output"
