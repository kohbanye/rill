#!/bin/bash
# empty-cache.sh [FOLDER]: removes what a failed restore of the cache may have left half-written. It does nothing if there is none.
set -euo pipefail
for cache in "${1:-/mnt/bazel}"/{disk,repos}; do
  if [ -e "$cache" ]; then
    chmod -R u+w "$cache"
    find "$cache" -mindepth 1 -delete
  fi
done
