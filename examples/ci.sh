#!/usr/bin/env bash
# Local and Actions entry point. The tested checkout identifies the example
# producer. The CLI is an independent input, identified by its executable hash.
set -euo pipefail
umask 077
root=$(cd -P "$(dirname "$0")/.." && pwd)
out=${1:?usage: examples/ci.sh NEW_DIRECTORY}
pa=${PIXELAUDIT_BIN:-"$root/pixelaudit"}
revision=${GITHUB_SHA:-}
if [[ -e "$root/.git" ]]; then
    checkout=$(git -C "$root" rev-parse --verify HEAD 2>/dev/null) || exit 2
    if [[ -n "$revision" && "$revision" != "$checkout" ]]; then
        echo "GITHUB_SHA does not match the checked-out commit." >&2
        exit 2
    fi
    revision=$checkout
fi
if [[ ! "$revision" =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ || "$revision" =~ ^0+$ ]]; then
    echo "Run in a Git checkout or set GITHUB_SHA to the full source commit of this build." >&2
    exit 2
fi
run=${GITHUB_RUN_ID:-local-$$}.${GITHUB_RUN_ATTEMPT:-1}
if ! python3 -c 'import numpy, PIL, sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; then
    echo "Use Python 3.11+ with numpy and pillow on PATH." >&2
    exit 2
fi
if ! mkdir -- "$out" 2>/dev/null; then
    echo "Choose a new CI output directory." >&2
    exit 2
fi

# No child output is copied into runner logs, outputs or step summaries.
step_summary=${GITHUB_STEP_SUMMARY:-}
step_output=${GITHUB_OUTPUT:-}
unset GITHUB_STEP_SUMMARY GITHUB_OUTPUT GITHUB_ENV GITHUB_PATH
export PIXELAUDIT_REQUIRE_BUILD=1
control=NOT_RUN control_rc=null current=NOT_RUN current_rc=null
archive=skipped result=2 tool_hash=unavailable
finish_job() {
    trap - EXIT
    set +e
    local summary
    printf -v summary '{"schema":1,"tested_revision":"%s","tool_sha256":"%s","negative_control":{"status":"%s","exit_code":%s},"current":{"status":"%s","exit_code":%s},"archive":"%s","exit_code":%s}' \
        "$revision" "$tool_hash" "$control" "$control_rc" "$current" "$current_rc" "$archive" "$result"
    printf '%s\n' "$summary"
    (set -C; printf '%s\n' "$summary" > "$out/summary.json") 2>/dev/null
    if [[ -n "$step_summary" ]]; then
        printf '### PixelAudit\n\nNegative control: **%s** (%s) · Current build: **%s** (%s) · Archive: %s\n\nTested revision `%s` · CLI SHA-256 `%s`\n' \
            "$control" "$control_rc" "$current" "$current_rc" "$archive" "$revision" "$tool_hash" 2>/dev/null >> "$step_summary"
    fi
    if [[ "$archive" == created && -n "$step_output" ]]; then
        printf 'archive_ready=true\n' 2>/dev/null >> "$step_output"
    fi
    exit "$result"
}
trap finish_job EXIT

file_digest() {
    python3 -I -c 'import hashlib,sys
with open(sys.argv[1],"rb") as f:
    print(hashlib.file_digest(f,"sha256").hexdigest())' "$1"
}

run_live_checks() {
    local hash before_hash current_hash anchor
    # The checkout's ./pixelaudit is a build-on-demand shell launcher.
    # In a release bundle the same path is already the Rust executable.
    if [[ -z "${PIXELAUDIT_BIN:-}" && -f "$root/Cargo.toml" ]]; then
        [[ -x "$root/target/release/pixelaudit" ]] || "$pa" --version || return 2
        pa="$root/target/release/pixelaudit"
    fi
    hash=$(file_digest "$(command -v "$pa")") || return 2
    [[ "$hash" =~ ^[0-9a-f]{64}$ ]] || return 2
    tool_hash=$hash
    mkdir -- "$out/images" || return 2
    "$pa" probe color -o "$out/images/chart.png" || return 2
    "$pa" init --images "$out/images" --input-only --out "$out/spec" || return 2
    "$pa" capture --suite "$out/spec/suite.json" --images "$out/images" \
        --program "$root/examples/reference.py" --producer "$root/examples/reference.json" \
        --out "$out/reference" || return 2
    local common=(--suite "$out/spec/suite.json" --policy "$out/spec/input.json" --images "$out/images"
                  --ref "$out/reference" --producer "$root/examples/candidate.json" --revision "$revision" --json)
    local verify=(python3 -I "$root/examples/archive.py" "$out" --revision "$revision" --run-id "$run")

    # Only a bound, observed VALUE difference satisfies this negative control.
    control=ERROR
    "$root/examples/build.sh" "$out/before" -DPIXELAUDIT_EXAMPLE_BGR=1 || return 2
    before_hash=$(file_digest "$out/before") || return 2
    control_rc=0
    "$pa" ci "${common[@]}" --job-id "$run.before" \
        --program "$out/before" --program-sha256 "$before_hash" \
        --out "$out/baseline" >"$out/baseline.stdout.json" || control_rc=$?
    case "$control_rc" in
        0) control=UNEXPECTED_PASS; return 2 ;;
        1) control=UNVERIFIED ;;
        *) return 2 ;;
    esac
    anchor=$("${verify[@]}" --control) || return 2
    [[ "$anchor" =~ ^[0-9a-f]{64}$ ]] || return 2
    control=DIFF

    # Preserve a real exit 1 even when evidence validation or retention fails.
    current=ERROR
    "$root/examples/build.sh" "$out/current" || return 2
    current_hash=$(file_digest "$out/current") || return 2
    current_rc=0
    "$pa" ci "${common[@]}" --job-id "$run.current" \
        --program "$out/current" --program-sha256 "$current_hash" \
        --previous "$out/baseline/report.json" --out "$out/verified" >"$out/verified.stdout.json" || current_rc=$?
    case "$current_rc" in
        0) ;;
        1) result=1 ;;
        *) return 2 ;;
    esac
    current=UNVERIFIED archive=rejected
    [[ "$(file_digest "$(command -v "$pa")")" == "$tool_hash" ]] || return 2
    if [[ "$current_rc" == 1 ]]; then
        if [[ "${PIXELAUDIT_KEEP_FAILURE_REPORT:-0}" == 1 ]]; then
            "${verify[@]}" --anchor "$anchor" --diff --retain || return 2
            archive=created
        else
            "${verify[@]}" --anchor "$anchor" --diff || return 2
            archive=skipped
        fi
        current=DIFF
    else
        "${verify[@]}" --anchor "$anchor" || return 2
        current=PASS archive=created result=0
    fi
}
# Restore stdout before the EXIT handler, including on validation errors.
run_live_checks >/dev/null 2>&1 || exit 2
