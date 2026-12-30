#!/bin/sh
set -eu

server_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
data_dir=${ABADI3D_DATA_DIR:-"$server_dir/data"}
image=${ABADI3D_IMAGE:-abadi3d-server:1}
# Set ABADI3D_DOCKER="sudo docker" when the data owner is not in the docker group.
docker=${ABADI3D_DOCKER:-docker}
run_uid=$(id -u)
run_gid=$(id -g)
if [ "$run_uid" -eq 0 ]; then
    printf '%s\n' 'Run as the non-root owner of the private data directory.' >&2
    exit 1
fi
if [ ! -r "$data_dir/tls/tls.priv" ] || [ ! -w "$data_dir" ]; then
    printf '%s\n' 'Provision the data directory with setup.py first.' >&2
    exit 1
fi

$docker build -t "$image" "$server_dir"
exec $docker run -d --name abadi3d-server --restart unless-stopped \
    --read-only --cap-drop ALL --security-opt no-new-privileges \
    --user "$run_uid:$run_gid" --memory 128m --memory-swap 128m \
    -p 8443:8443 --mount "type=bind,src=$data_dir,dst=/data" "$image" "$@"
