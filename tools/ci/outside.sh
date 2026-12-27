#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../tests/outside"
bazel run //:outside
