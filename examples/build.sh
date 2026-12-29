#!/usr/bin/env bash
set -euo pipefail
root=$(cd -P "$(dirname "$0")/.." && pwd)
out=$1
shift
if [[ -e "$out" || -L "$out" ]]; then
  echo "Choose a new executable path" >&2
  exit 2
fi
if ! pkg-config --exists libpng; then
  echo "Install the libpng development package and pkg-config." >&2
  exit 2
fi
# pkg-config flags are individual compiler arguments, not shell commands.
read -r -a png_flags <<<"$(pkg-config --cflags --libs libpng)"
"${CXX:-c++}" -std=c++17 -O2 -I"$root/adapters/cpp" "$@" \
  "$root/examples/candidate.cpp" -o "$out" "${png_flags[@]}"
