#!/usr/bin/env bash
# The job always executes the downloaded bytes on the host's native architecture.
set -euo pipefail
cd -P -- "$(dirname "$0")/.."
tarball=$(realpath "$1")
test "$(uname -s)" = Linux
test "$(uname -m)" = "$2"
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
test -z "$(git status --porcelain)"
host=$(python3 -B -m scripts.public_package --verify "$tarball" "$2-unknown-linux-gnu")
printf '%s\n' "$host"
pin=$(printf '%s\n' "$host" | python3 -c 'import json,sys; print(json.loads(sys.stdin.read().removeprefix("PIXELAUDIT_HOST_OK "))["sha256"])')
[[ "$pin" =~ ^[0-9a-f]{64}$ ]]
inputs=$(python3 -B -c 'from scripts.public_inputs import *; print(fingerprint(inputs(Path.cwd())))')
image="pixelaudit-check-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
docker build -t "$image" - <<'DOCKER'
FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 python3-numpy python3-pil g++ libpng-dev pkg-config binutils && rm -rf /var/lib/apt/lists/*
DOCKER
docker run --rm --network none --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt=no-new-privileges \
  -e PIXELAUDIT_HOST_SHA256="$pin" -e LC_ALL=C -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/src:ro" \
  -v "$tarball:/downloads/$(basename "$tarball"):ro" "$image" \
  python3 -IB /src/scripts/verify_linux.py "/downloads/$(basename "$tarball")" "$GITHUB_SHA" "$inputs"
