#!/usr/bin/env bash
# Run only after reviewing these two bundled example producers.
set -euo pipefail
umask 077
here=$(cd -P "$(dirname "$0")" && pwd)
root=$(cd -P "$here/../.." && pwd)
pa=${PIXELAUDIT_BIN:-"$root/pixelaudit"}
if [[ "$pa" != /* ]]; then pa="$PWD/$pa"; fi
[[ -x "$pa" && -x "$here/record.py" ]] || { echo "Check CLI and producer permissions." >&2; exit 2; }
pkg-config --exists libpng
read -r -a flags <<<"$(pkg-config --cflags --libs libpng)"
out=${1:-capture-example}
mkdir -- "$out"
cd -- "$out"
mkdir originals
python3 -B - <<'PY'
import numpy as np
from PIL import Image
y, x = np.indices((7, 13))
rgb = np.stack((x + 4, y + 50, 120 + x + y), axis=-1).astype("uint8")
Image.fromarray(rgb).save("originals/source.png")
PY
"$pa" init --images originals --width 13 --height 7 -o spec
cp spec/suite.json suite.json
cp spec/full.json policy.json
python3 -B - <<'PY'
import json
from pathlib import Path
case, = json.loads(Path("suite.json").read_bytes())["cases"]
Path("originals/source.png").rename(Path("originals") / (case["id"] + ".png"))
PY
for exe in previous current; do
    extra=()
    if [[ $exe == previous ]]; then extra=(-DOLD_BGR_EXAMPLE); fi
    "${CXX:-c++}" -std=c++17 -O2 -I"$root/adapters/cpp" ${extra[@]+"${extra[@]}"} \
        "$here/record.cpp" -o "$exe.bin" "${flags[@]}"
done

"$pa" capture --suite suite.json --images originals --program "$here/record.py" -o reference
"$pa" capture --suite suite.json --images originals --program ./previous.bin --channels bgr -o previous
"$pa" capture --suite suite.json --images originals --program ./current.bin -o candidate

# Omit one declared file only from a new teaching copy. Keep the originals.
python3 -B - <<'PY'
import json, shutil
from pathlib import Path
case, = json.loads(Path("candidate/run.json").read_bytes())["cases"]
skip = case["stages"]["decoded"]["file"]
def omit(folder, names):
    return [n for n in names if (Path(folder) / n).relative_to("candidate").as_posix() == skip]
shutil.copytree("candidate", "lost", ignore=omit)
PY
verify() {
    local expected=$1 name=$2 rc=0
    shift 2
    "$pa" "$@" --answer=2 -o "$name" >"$name.json" || rc=$?
    python3 -B - "$name.json" "$expected" "$rc" <<'PY'
import json, sys
from pathlib import Path
path, expected, rc = sys.argv[1:]
v = json.loads(Path(path).read_bytes())
if (v["status"], v["exit_code"]) != (expected, int(rc)):
    raise SystemExit(f"{path}: unexpected business result")
print(path, v["status"], v["exit_code"], v["next_step"])
PY
}
base=(--suite suite.json --policy policy.json --ref reference --originals originals)
verify DIFF before compare "${base[@]}" --cand previous
verify PASS good compare --batch .
verify INCOMPLETE missing compare "${base[@]}" --cand lost
verify PASS restored recheck --previous-run previous --batch .
