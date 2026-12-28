#!/bin/bash
# enough-room.sh: fails at once on a runner that is too small to verify an application. VERIFY_ANYWAY=true passes over that.
set -euo pipefail
memory_needed=12
disk_needed=25
if [ "${VERIFY_ANYWAY:-}" = true ]; then
  echo "::warning::VERIFY_ANYWAY is set, so nothing checks whether this runner is large enough. One that is too small may stop without a message."
  exit 0
fi
for folder in /mnt/bazel /mnt /; do
  [ ! -d "$folder" ] || break
done
memory=$(LC_ALL=C free --bytes | awk '/^Mem:/ {print int($2 / 1e9)}') || memory=
disk=$(df --block-size=1 --output=avail "$folder" | awk 'NR == 2 {print int($1 / 1e9)}') || disk=
if ! [[ "$memory" =~ ^[0-9]+$ && "$disk" =~ ^[0-9]+$ ]]; then
  echo "::error::This can't tell how much memory and disk this runner has. To go on all the same, set the variable VERIFY_ANYWAY of the repository to true."
  exit 1
fi
echo "This runner has $memory GB of memory, and $disk GB free on the disk of $folder. This needs $memory_needed GB and $disk_needed GB."
if [ "$memory" -lt "$memory_needed" ] || [ "$disk" -lt "$disk_needed" ]; then
  echo "::error::This runner is too small: it has $memory GB of memory and $disk GB free on its disk, and this needs $memory_needed GB and $disk_needed GB. GitHub's standard runners have 16 GB of memory for a public repository, but only 8 GB for a private one. There, name a larger runner or one of your own as runs-on in this workflow. To go on all the same, set the variable VERIFY_ANYWAY of the repository to true. rill/docs/development.md says more."
  exit 1
fi
