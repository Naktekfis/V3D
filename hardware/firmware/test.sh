#!/usr/bin/env bash
set -euo pipefail
ulimit -c 0
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
build_dir=$(mktemp -d .test.XXXXXXXX)
trap 'rm -rf -- "$build_dir"' EXIT
g++ -std=c++11 -O2 -Wall -Wextra -Werror -pedantic -Isrc tests/turntable_test.cpp -o "$build_dir/turntable_test"
"$build_dir/turntable_test"
