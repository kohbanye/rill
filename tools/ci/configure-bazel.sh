#!/bin/bash
# configure-bazel.sh [REPOSITORY]: puts the output and the caches of Bazel for this repository, by default the one of this script, in
# /mnt/bazel, on the large disk that some runners of GitHub have there.
set -euo pipefail
cd "${1:-$(dirname "$0")/../..}"
sudo mkdir -p /mnt/bazel
sudo chown "$USER" /mnt/bazel
cat > user.bazelrc <<RC
startup --output_user_root=/mnt/bazel/root
build --jobs=$(nproc)
build --disk_cache=/mnt/bazel/disk
build --repository_cache=/mnt/bazel/repos
RC
