#!/usr/bin/env bash
# Run from any working directory in the source tree or extracted CLI package.
set -euo pipefail
root=$(cd -P "$(dirname "$0")/.." && pwd)
out=${1:-pixel-first-run}
pa=${PIXELAUDIT_BIN:-"$root/pixelaudit"}
if ! python3 -c 'import numpy, PIL, sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
    echo "Use Python 3.11+ with numpy and pillow on PATH." >&2
    exit 2
fi
mkdir -- "$out"
mkdir -- "$out/images"
"$pa" probe color -o "$out/images/chart.png"
"$root/examples/build.sh" "$out/candidate"
"$pa" pair --images "$out/images" --ref-program "$root/examples/reference.py" \
    --cand-program "$out/candidate" --ref-producer "$root/examples/reference.json" \
    --cand-producer "$root/examples/candidate.json" --preview local -o "$out/audit"
