#!/usr/bin/env bash
# Run the public source tests with Python 3.12 and the packages in tests/requirements.txt.
set -euo pipefail
cd -P -- "$(dirname "$0")/.."
export CARGO_TARGET_DIR="$PWD/target"
export PIXELAUDIT_BIN="$CARGO_TARGET_DIR/release/pixelaudit"
export PYTHONDONTWRITEBYTECODE=1
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --workspace
cargo build --locked --release
"$PIXELAUDIT_BIN" --version
./pixelaudit --version
version=$(python3 -c 'import tomllib; print(tomllib.load(open("Cargo.toml", "rb"))["package"]["version"])')
test "$("$PIXELAUDIT_BIN" --version)" = "pixelaudit $version"
test "$(./pixelaudit --version)" = "pixelaudit $version"
python3 -IB scripts/refresh_examples.py --binary "$PIXELAUDIT_BIN"
python3 -m pytest --collect-only -q tests
python3 -m pytest -q tests
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
root=$PWD
(
    cd -- "$work"
    "$PIXELAUDIT_BIN" demo --preview local -o preview
    test -s preview/index.html
    "$root/integration/smoke.sh" "$PIXELAUDIT_BIN"
)
