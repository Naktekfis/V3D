#!/bin/bash
# Run a command in the tool image with hardware/ as /work: hardware/tools/run.sh kicad-cli version
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
image=v3d-hardware target=()
if [ "${1:-}" = pio ]; then image=v3d-firmware target=(--target firmware); fi
docker image inspect "$image" >/dev/null 2>&1 || docker build -t "$image" "${target[@]}" "$here"
exec docker run --rm --network none --cpus 4 --memory 6g -v "$here/..:/work" "$image" "$@"
