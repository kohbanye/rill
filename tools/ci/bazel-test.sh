#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."

no_test_targets=4
status=0
bazel test //... || status=$?
[ "$status" -eq 0 ] && exit 0
[ "$status" -ne "$no_test_targets" ] && exit "$status"

reason=$(python3 -c '
import json
reason = json.load(open("tools/ci/policy.json")).get("empty_test_suite_reason")
print(reason.strip() if isinstance(reason, str) else "")
')
if [ -z "$reason" ]; then
  echo "::error::bazel test found no test targets, and tools/ci/policy.json gives no empty_test_suite_reason"
  exit 1
fi
echo "::notice::No test targets yet: $reason"
