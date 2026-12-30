#!/usr/bin/env bash
set -eu

capture_type=
input=
out=
preset=
invalid=0

while (( $# )); do
    if (( $# == 1 )); then
        invalid=1
        break
    fi
    case "$1" in
        --type) capture_type=$2 ;;
        --input) input=$2 ;;
        --out) out=$2 ;;
        --preset) preset=$2 ;;
        *) invalid=1 ;;
    esac
    shift 2
done

if [[ -z $out ]] || ! mkdir -p -- "$out" || ! out=$(realpath -e -- "$out"); then
    echo 'Specify a writable directory with --out.' >&2
    exit 1
fi

error() {
    local status=$1 code=$2 message=$3 temp
    if temp=$(mktemp "$out/.vt3d-error.XXXXXXXX"); then
        if printf '{"code":"%s","message":"%s"}\n' "$code" "$message" > "$temp"; then
            mv -fT -- "$temp" "$out/error.json" || rm -f -- "$temp"
        else
            rm -f -- "$temp"
        fi
    fi
    exit "$status"
}

internal_error() {
    error 1 pipeline_failed 'Pemrosesan gagal, coba lagi nanti.'
}

if (( invalid )) || [[ $capture_type != video && $capture_type != photos ]] ||
    [[ $preset != fast && $preset != preview && $preset != detail ]]; then
    internal_error
fi

if [[ $capture_type == video ]]; then
    capture_path=/capture-video
    if [[ ! -f $input ]] || ! input=$(realpath -e -- "$input"); then
        error 2 bad_input 'Rekam ulang sebagai video MP4 dengan kamera ponsel.'
    fi
else
    capture_path=/capture-photos
    if [[ ! -d $input ]] || ! input=$(realpath -e -- "$input") ||
        [[ $out == "$input" || $out == "${input%/}/"* ]]; then
        error 2 bad_input 'Ambil ulang foto dan simpan sebagai JPEG, PNG, atau WebP.'
    fi
fi

# Docker parses the mount argument as CSV.
case "$input$out" in *','*|*'"'*|*$'\n'*|*$'\r'*) internal_error ;; esac
if [[ $capture_type == video && $input == "$out/"* ]]; then
    case "${input##*/}" in model.glb|metrics.json|error.json)
        error 2 bad_input 'Rekam ulang sebagai video MP4 dengan kamera ponsel.' ;;
    esac
fi

# The Jetson shares 4 GB with another service.
memory=1800m
cpus=$(nproc)
(( cpus <= 4 )) || cpus=4
# Docker before 20.10.10 may block clone3, so no thread starts: name a profile that allows it.
seccomp=()
[[ -z ${VT3D_SECCOMP:-} ]] || seccomp=(--security-opt "seccomp=$VT3D_SECCOMP")
uid=$(id -u)
gid=$(id -g)
stage=$(mktemp -d "$out/.vt3d-container.XXXXXXXX") || internal_error
trap 'rm -rf -- "$stage"' EXIT
if [[ $uid == 0 ]]; then
    uid=65534
    gid=65534
    chown "$uid:$gid" "$stage" || internal_error
fi

status=0
docker run --rm --init --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges ${seccomp[@]+"${seccomp[@]}"} --pids-limit 96 --ulimit core=0 \
    --cpus "$cpus" --memory "$memory" --memory-swap "$memory" --user "$uid:$gid" \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
    --mount "type=bind,src=$input,dst=$capture_path,readonly" \
    --mount "type=bind,src=$stage,dst=/out" \
    "${VT3D_PIPELINE_IMAGE:-vt3d-pipeline:latest}" \
    --type "$capture_type" --input "$capture_path" --out /out --preset "$preset" || status=$?

if [[ $status == 0 && -s $stage/model.glb && -s $stage/metrics.json ]]; then
    mv -fT -- "$stage/model.glb" "$out/model.glb" &&
        mv -fT -- "$stage/metrics.json" "$out/metrics.json" &&
        rm -f -- "$out/error.json" || internal_error
    exit 0
fi
if [[ ( $status == 1 || $status == 2 ) && -s $stage/error.json ]]; then
    mv -fT -- "$stage/error.json" "$out/error.json" || internal_error
    exit "$status"
fi
internal_error
