#!/bin/sh
# Same arguments as run.sh, in the same order as worker.py gives them, for the Jetson:
# uses the arm64 bundle, model and code next to this folder, inside the container of jetson/Dockerfile.
set -eu
H=$(cd "$(dirname "$0")/.." && pwd)
[ $# -eq 8 ] && [ "$1 $3 $5 $7" = "--type --input --out --preset" ] || exit 1
# Uploaded files are untrusted. Whoever takes over a decoder sees this one job and no network:
# the rest of the home folder, the worker's token and the host's processes do not exist in there.
set -- --ro-bind "$4" "$4" --bind "$6" "$6" "$H/bundle/bin/python3" -u "$H/pipeline/pipeline.py" "$@"
for path in "$H/bundle" "$H/pipeline" "$H/models" "$H/gpu" "$H/gst" /usr /bin /lib /sys /etc/ld.so.cache; do
    [ ! -e "$path" ] || set -- --ro-bind "$path" "$path" "$@"
done
for path in /dev/nvmap /dev/nvhost-*; do
    [ ! -e "$path" ] || set -- --dev-bind "$path" "$path" "$@"
done
# masks.py falls back to the CPU when the GPU files are missing; build steps are in gpu_segment.cpp.
# Use a regular file because a directory fd passed into bwrap could escape through "..".
[ -f "$H/models/isnet-general-use.onnx" ] || exit 1
exec 9<"$H/models/isnet-general-use.onnx"
flock 9
exec env -i HOME=/tmp LANG=C.UTF-8 PATH="$H/bundle/bin:/usr/bin:/bin" \
    QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 \
    GST_PLUGIN_SYSTEM_PATH="$H/gst" LD_LIBRARY_PATH=/usr/lib/aarch64-linux-gnu/tegra:/usr/local/cuda-10.2/targets/aarch64-linux/lib \
    VT3D_MODEL="$H/models/isnet-general-use.onnx" VT3D_GPU="$H/gpu/gpu_segment:$H/gpu/isnet-1024.engine" \
    bwrap --unshare-user --unshare-pid --unshare-net --unshare-ipc --die-with-parent \
    --proc /proc --dev /dev --tmpfs /tmp --chdir /tmp "$@"
