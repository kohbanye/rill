#!/bin/bash
# trim-cache.sh begin|end: `end` removes what was in the cache at `begin` and wasn't used since. Bazel renews the time of each entry
# that it uses. Without this the cache grows with each run on main, up to the 10 GB that GitHub keeps for a repository.
set -euo pipefail
disk=/mnt/bazel/disk
begun=/mnt/bazel/begun
case "${1:-}" in
  begin)
    mkdir -p "$disk"
    find "$disk" -type f -exec touch -d "1 day ago" {} +
    touch "$begun"
    ;;
  end)
    du -sh "$disk"
    find "$disk" -type f ! -newer "$begun" -delete
    du -sh "$disk"
    ;;
  *) echo "usage: trim-cache.sh begin|end" >&2; exit 2 ;;
esac
