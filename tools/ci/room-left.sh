#!/bin/bash
# room-left.sh [FOLDER]: says how much room the disks of a runner have, and that a full one may be why a step before failed.
set -euo pipefail
folder=${1:-/mnt/bazel}
little=3
[ -d "$folder" ] || folder=/
df -h / "$folder"
df --block-size=1G --output=avail,target / "$folder" | tail -n +2 | while read -r room disk; do
  if [ "$room" -lt "$little" ]; then
    echo "::error::The disk at $disk has less than $little GB left. If the log says \"No space left on device\", that is why this failed, and not a proof: use a runner with a larger disk."
  fi
done
