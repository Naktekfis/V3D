#!/bin/sh
# Same arguments as run.sh, without Docker: uses the arm64 bundle, model and code under ~/vt3d.
H=$(cd "$(dirname "$0")/.." && pwd)
export PATH="$H/bundle/bin:$PATH" VT3D_MODEL="$H/models/isnet-general-use.onnx"
# Skipped by masks.py when the files are missing; build steps are in gpu_segment.cpp.
export VT3D_GPU="$H/gpu/gpu_segment:$H/gpu/isnet-1024.engine"
export HOME=/tmp QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1
# Uploaded files are untrusted, so they are read in a namespace without any network.
exec unshare -rn "$H/bundle/bin/python3" -u "$H/pipeline/pipeline.py" "$@"
