#!/bin/sh
# Builds and starts all of V3D as containers. Run as root on the Jetson: sudo sh ~/v3d/jetson/install.sh
# Containers are replaced; the recordings, results and keys stay in server/data, server/private and tailscale.
set -eu
H=$(cd "$(dirname "$0")/.." && pwd)
user=$(stat -c %u:%g "$H")

DOCKER_BUILDKIT=1 docker build -q -t v3d-worker:1 -f "$H/jetson/Dockerfile" "$H"
docker build -q -t v3d-server:1 "$H/server"
docker network inspect v3d >/dev/null 2>&1 || docker network create --subnet 172.31.87.0/24 v3d

create() {
    name=$1; shift
    docker rm -f "$name" >/dev/null 2>&1 || true
    docker create --name "$name" --label project=v3d --network v3d --restart unless-stopped --init --user "$user" \
        --cap-drop ALL --security-opt no-new-privileges --log-opt max-size=5m --log-opt max-file=2 "$@"
}

# The worker goes first, so it can hand an unfinished recording back to the old server.
docker stop -t 30 v3d-worker >/dev/null 2>&1 || true
create v3d-server --ip 172.31.87.2 --read-only --memory 192m --memory-swap 192m -p 8443:8443 \
    --mount type=bind,src="$H/server/data",dst=/data v3d-server:1 --open-registration --share-port 8080
create v3d-tailscale --ip 172.31.87.3 --memory 128m -e HOME=/tmp -v "$H/tailscale:/state" \
    --entrypoint tailscaled tailscale/tailscale:stable \
    --tun=userspace-networking --statedir=/state --socket=/tmp/ts.sock
# Each recording is processed in a bubblewrap sandbox without network. Creating it needs the system
# calls and the plain /proc that Docker hides by default; the container still has no capabilities.
create v3d-worker --ip 172.31.87.4 --runtime nvidia --group-add video --read-only --tmpfs /tmp \
    --memory 1800m --memory-swap -1 --oom-score-adj 800 --stop-timeout 30 \
    --security-opt seccomp=unconfined --security-opt systempaths=unconfined \
    --env-file "$H/server/private/worker.env" -e V3D_URL=https://172.31.87.2:8443 -e V3D_TOKEN_FILE=/worker.token \
    --mount type=bind,src="$H/server/private/worker.token",dst=/worker.token,readonly \
    --mount type=bind,src="$H/server/private/work",dst=/work v3d-worker:1
sh "$H/jetson/project.sh" on v3d
