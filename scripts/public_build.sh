#!/usr/bin/env bash
# Build from the reviewed source, writing only into new output and temporary directories.
set -euo pipefail
if [[ $# -lt 1 ]]; then
    printf '%s\n' 'usage: scripts/public_build.sh NEW_DIR [TARGET ...]' >&2
    exit 2
fi
umask 077
mkdir -- "$1"
dest=$(cd -P -- "$1" && pwd)
shift
cd -P -- "$(dirname "$0")/.."
host=$(rustc -vV | sed -n 's/^host: //p')
if [[ $# -eq 0 ]]; then set -- "$host"; fi
scratch=$(mktemp -d /tmp/pixelaudit.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
export CARGO_TARGET_DIR
CARGO_TARGET_DIR=$(cd -P -- "$scratch" && pwd)
flags="--remap-path-prefix=$PWD=."
flags+=$'\x1f'"--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}=cargo"
flags+=$'\x1f'"--remap-path-prefix=$CARGO_TARGET_DIR=target"
python3 -I -B scripts/public_inputs.py > "$dest/inputs.json"
for target do
    case "$target" in
        aarch64-apple-darwin|x86_64-unknown-linux-musl|x86_64-unknown-linux-gnu|aarch64-unknown-linux-gnu) ;;
        *) echo 'No release recipe for that platform.' >&2; exit 2 ;;
    esac
    mkdir -- "$dest/$target"
    export CARGO_ENCODED_RUSTFLAGS="$flags"
    if [[ "$target" == aarch64-apple-darwin && "$host" == "$target" ]]; then
        CARGO_ENCODED_RUSTFLAGS+=$'\x1f'"-Clink-arg=-Wl,-reproducible"
    fi
    if [[ "$target" == "$host" ]]; then
        cargo build --locked --release
        bin="$CARGO_TARGET_DIR/release/pixelaudit"
        "$bin" --version
    elif [[ "$target" == x86_64-unknown-linux-musl ]]; then
        export CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER=rust-lld
        cargo build --locked --release --target "$target"
        bin="$CARGO_TARGET_DIR/$target/release/pixelaudit"
    else
        echo 'This target must be built on its native host.' >&2
        exit 2
    fi
    python3 -IB scripts/public_inputs.py --verify-deps "$bin"
    if LC_ALL=C grep -Fa -q "$HOME/" "$bin"; then
        echo 'A private path survived the release build.' >&2
        exit 2
    fi
    if [[ "$target" == *-linux-gnu ]]; then
        test "$target" = "$(uname -m)-unknown-linux-gnu"
        readelf -h "$bin"
        readelf -d "$bin"
        getconf GNU_LIBC_VERSION
    fi
    if [[ "$target" == aarch64-apple-darwin ]]; then codesign --verify --strict "$bin"; fi
    install -m 755 "$bin" "$dest/$target/pixelaudit"
    python3 -I -B scripts/public_inputs.py "$target" "$dest/$target/pixelaudit" > "$dest/$target/build.json"
done
python3 -I -B scripts/public_inputs.py | cmp - "$dest/inputs.json"
