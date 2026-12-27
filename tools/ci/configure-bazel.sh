#!/bin/bash
# Puts the output and the caches of Bazel on the large disk of a runner of GitHub.
set -euo pipefail
cd "$(dirname "$0")/../.."
sudo mkdir -p /mnt/bazel
sudo chown "$USER" /mnt/bazel
cat > user.bazelrc <<'RC'
startup --output_user_root=/mnt/bazel/root
build --jobs=4
build --disk_cache=/mnt/bazel/disk
build --repository_cache=/mnt/bazel/repos
RC
