#!/bin/bash
# configure-bazel.sh [REPOSITORY [FOLDER]]: has Bazel keep the output and the caches of this repository, by default the one of this
# script, in this folder. By default that is /mnt/bazel on a runner of GitHub, on the disk with the most room, and compressed if the
# runner can do that: a build of one application leaves 20 GB, of which much is there twice, and GitHub promises 14 GB.
set -euo pipefail
repository=${1:-$(dirname "$0")/../..}
folder=${2:-/mnt/bazel}
room_for_archives=5

if [ ! -w "$folder" ]; then
  sudo mkdir -p "$folder"
  read -r room disk < <(df --block-size=1G --output=avail,target / /mnt | tail -n +2 | sort -rn | head -n 1)
  image=${disk%/}/bazel.btrfs
  if sudo truncate --size="$((room - room_for_archives))G" "$image" && sudo mkfs.btrfs --quiet "$image" && sudo mount -o loop,compress=zstd "$image" "$folder"; then
    echo "$folder is compressed, in $image"
  else
    echo "::warning::This runner can't compress $folder, so its disk may be too small."
    sudo rm -f "$image"
    sudo mkdir -p "${disk%/}/bazel.plain"
    sudo mount --bind "${disk%/}/bazel.plain" "$folder"
  fi
  sudo chown "$USER" "$folder"
fi
df -h / /mnt "$folder"

cat > "$repository/user.bazelrc" <<RC
startup --output_user_root=$folder/root
build --jobs=$(nproc)
build --disk_cache=$folder/disk
build --repository_cache=$folder/repos
RC
