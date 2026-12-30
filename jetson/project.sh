#!/bin/sh
# The Jetson has memory for one project at a time. Containers join one with: --label project=NAME
# Usage, as root: project.sh on NAME | off NAME | status
# "on" stops the other projects first. A stopped project keeps its data and stays off after a reboot.
# Containers without the label are never touched.
set -eu
case "${1:-} $#" in
"on 2")
    containers=$(docker ps -aq --filter "label=project=$2")
    [ -n "$containers" ] || { echo "No project named $2" >&2; exit 1; }
    for id in $(docker ps -q --filter label=project); do
        [ "$(docker inspect -f '{{index .Config.Labels "project"}}' "$id")" = "$2" ] || docker stop -t 30 "$id" >/dev/null
    done
    docker start $containers >/dev/null ;;
"off 2")
    for id in $(docker ps -q --filter "label=project=$2"); do docker stop -t 30 "$id" >/dev/null; done ;;
"status 1") ;;
*) sed -n '3,4s/^# //p' "$0" >&2; exit 1 ;;
esac
docker ps -a --filter label=project --format '{{.Label "project"}}  {{.Names}}  {{.Status}}' | sort
