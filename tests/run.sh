#!/usr/bin/env bash
# Run every automated test in parallel and keep one log per part.
# Usage: tests/run.sh [server] [algorithm] [android] [recordings]; no names means all but recordings.
# recordings rebuilds real objects from data/rekaman-uji, which is not in Git, and takes a few minutes.
# The algorithm part needs pipeline/requirements.txt in .venv, or PYTHON set to another interpreter.
# The android part needs JDK 17 in JAVA_HOME and the SDK in ANDROID_HOME.
set -u
cd "$(dirname "$0")/.."
python=${PYTHON:-.venv/bin/python}
export JAVA_HOME=${JAVA_HOME:-$HOME/jdk17} ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}
logs=${V3D_TEST_LOGS:-data/test-logs}/$(date +%Y%m%d-%H%M%S)
mkdir -p "$logs"
names=() pids=()

start() {
    local name=$1
    shift
    "$@" >"$logs/$name.log" 2>&1 </dev/null &
    names+=("$name")
    pids+=("$!")
}

for part in "${@:-all}"; do
    case $part in server|algorithm|android|recordings|all) ;; *) echo "Unknown part: $part" >&2; exit 2 ;; esac
    if [[ $part == server || $part == all ]]; then
        start server python3 server/test_server.py
    fi
    if [[ $part == algorithm || $part == all ]]; then
        for case in full partial plane; do
            start "carving-$case" "$python" pipeline/tests/carving.py "$case"
        done
        start tracking "$python" pipeline/tests/tracking.py
        start measuring "$python" pipeline/tests/measuring.py
        start mat-reconstruction "$python" pipeline/tests/mat_reconstruction.py
        start segmenter "$python" pipeline/tests/segmenter.py
        start nvdec "$python" pipeline/tests/nvdec.py
        start parallel "$python" pipeline/tests/parallel.py
    fi
    if [[ $part == recordings ]]; then
        start recordings "$python" pipeline/tests/recordings.py
    fi
    if [[ $part == android || $part == all ]]; then
        start android android/gradlew -p android --console=plain --no-daemon testDebugUnitTest
    fi
done

failed=0
for i in "${!pids[@]}"; do
    if wait "${pids[$i]}"; then
        echo "PASS ${names[$i]}"
    else
        failed=1
        echo "FAIL ${names[$i]}"
        tail -n 15 "$logs/${names[$i]}.log" | sed 's/^/     /'
    fi
done
echo "Logs: $logs"
exit "$failed"
