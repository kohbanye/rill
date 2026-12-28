#!/bin/bash
# configure-bazel.sh [REPOSITORY [FOLDER]]: has Bazel keep the output and the caches of this repository, by default the one of this
# script, in this folder, by default /mnt/bazel, on the large disk that some runners of GitHub have there.
set -euo pipefail
repository=${1:-$(dirname "$0")/../..}
folder=${2:-/mnt/bazel}
if [ ! -w "$folder" ]; then
  sudo mkdir -p "$folder"
  sudo chown "$USER" "$folder"
fi
cat > "$repository/user.bazelrc" <<RC
startup "--output_user_root=$folder/root"
build --jobs=$(nproc)
build "--disk_cache=$folder/disk"
build "--repository_cache=$folder/repos"
RC
