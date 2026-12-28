#!/bin/bash
# enough-room.sh: fails at once on a runner that is too small to verify an application. VERIFY_ANYWAY=true passes over that.
set -euo pipefail
memory_needed=12
disk_needed=25
memory=$(free --bytes | awk '/^Mem:/ {print int($2 / 1e9)}')
disk=$(df --block-size=1 --output=avail /mnt | awk 'NR == 2 {print int($1 / 1e9)}')
echo "This runner has $memory GB of memory and $disk GB free on its disk. This needs $memory_needed GB and $disk_needed GB."
if [ "$memory" -ge "$memory_needed" ] && [ "$disk" -ge "$disk_needed" ]; then
  exit 0
fi
if [ "${VERIFY_ANYWAY:-}" = true ]; then
  echo "::warning::This runner is too small, and may stop without a message. VERIFY_ANYWAY has it go on."
  exit 0
fi
echo "::error::This runner is too small: it has $memory GB of memory and $disk GB free on its disk, and this needs $memory_needed GB and $disk_needed GB. GitHub's standard runners have 16 GB of memory for a public repository, but only 8 GB for a private one. There, name a larger runner or one of your own as runs-on in this workflow. To go on all the same, set the variable VERIFY_ANYWAY of the repository to true. rill/docs/development.md says more."
exit 1
