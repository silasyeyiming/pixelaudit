#!/bin/sh
# Run from an empty, writable directory. Only the executable is required.
set -eu
pa=$1
expect() {
    want=$1
    shift
    actual=0
    "$pa" "$@" || actual=$?
    if [ "$actual" != "$want" ]; then
        echo "expected $want, got $actual" >&2
        exit 1
    fi
}
expect 0 --version
expect 0 demo -o demo
test -s demo/index.html
expect 2 demo -o demo
expect 1 diff demo/evidence/A/data/model_input.npy demo/evidence/B/data/model_input.npy -o diff.html
test -s diff.html
printf '4\n' | expect 0 guide
expect 1 diff demo/evidence/A/data/model_input.npy demo/evidence/B/data/model_input.npy --agent -o input.html > input.json
test -s input.html
test "$(wc -l < input.json)" -eq 1
grep -Fq '"format":"pixelaudit.agent/1"' input.json
grep -Fq '"different_pixels":640' input.json
grep -Fq '"bbox_xyxy":[0,499,640,500]' input.json
expect 2 diff demo/evidence/A/data/model_input.npy demo/evidence/B/data/model_input.npy --agent -o input.html > conflict.json
grep -Fq '"code":"OUTPUT_EXISTS"' conflict.json
expect 0 probe rounding 360 -o second.png
expect 0 probe color -o color.png
mkdir png
mv second.png color.png png/
expect 0 init --images png --out prepared
test -s prepared/capacity.json
expect 2 init --images png --out too-big --width 8192 --height 8192
test ! -e too-big
grep -q '"p999_abs"' demo/A-B-full/analysis.json
grep -q '"bbox_xyxy":\[0,499,640,500\]' demo/A-B-full/analysis.json
cd demo/evidence
for item in 'B full 1' 'C full 0' 'D input 1' 'D full 2' 'E full 2'; do
    set -- $item
    expect "$3" compare --suite suite.json --policy "$2.json" --ref A --cand "$1" --out "check-$1-$2" --no-html
    cmp "check-$1-$2/report.json" "../A-$1-$2/report.json"
    cmp "check-$1-$2/analysis.json" "../A-$1-$2/analysis.json"
done
expect 0 recheck --previous check-B-full/report.json --suite suite.json --policy full.json --ref A --cand C --out restored
cmp restored/changes.json ../A-C-full/changes.json
grep -q '"resolved"' restored/changes.json
expect 1 compare --suite suite.json --policy full.json --ref A --cand B --out before-agent --agent > batch.json
grep -Fq '"first_diff":"resized"' batch.json
cmp before-agent/report.json ../A-B-full/report.json
expect 0 recheck --previous before-agent/report.json --suite suite.json --policy full.json --ref A --cand C --out after-agent --agent > rechecked.json
grep -Fq '"resolved":1' rechecked.json
cmp after-agent/changes.json ../A-C-full/changes.json
echo "PIXELAUDIT_SMOKE_PASSED"
