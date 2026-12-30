#!/bin/sh
# Same arguments as run.sh, without Docker: uses the arm64 bundle, model and code under ~/abadi3d.
H=$(cd "$(dirname "$0")/.." && pwd)
export PATH="$H/bundle/bin:$PATH" ABADI3D_MODEL="$H/models/isnet-general-use.onnx"
export HOME=/tmp QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1
exec "$H/bundle/bin/python3" -u "$H/pipeline/pipeline.py" "$@"
