# 在 CI 中核对本次构建

`pixelaudit ci --answer=3` 只运行调用方明确指定的可信候选程序。每张图片都要产生与本次随机挑战绑定的新记录。先由受信构建步骤核实提交、程序和 CLI 来源，再把程序的 SHA-256 传给 `--program-sha256`。预处理程序拥有当前用户的权限，不能从待验报告或不受信的 PR 中读取并执行命令。

**放行范围限于本次任务。** 只有新进程的完整短答、退出码、构建与报告原文、审批过的参考和当前任务约束全部吻合，才可把 `PASS_IN_SCOPE` 交给项目的放行规则。它不证明模型效果、同端连续性、部署身份或另一个任务的结果。哈希只绑定内容，受信来源须另行核对。

## 按进程和输出通道处理

| 进程码 | `operation_status` | `status` | 安全动作 |
|---|---|---|---|
| 0 | OK | PASS | 核对 `command=ci`、`decision=PASS_IN_SCOPE`、`checks.build=LIVE_VERIFIED` 和所有预期摘要 |
| 1 | OK | DIFF | 暂缓。保留正式报告，查看差异，再用新任务复验 |
| 2 | OK | INCOMPLETE | 暂缓。报告可读，缺证与差异可能共存。先补采，不能作为旧基线 |
| 2 | ERROR | ERROR | 停止本次判定。按 `error.reason`、`error.object` 和 `next_step` 排查，`error.can_continue` 为 false |
| 任意 | 无完整短答、无法启动、超时、输出被截断或各项矛盾 | 无结论 | 暂缓。不能从 stderr、旧文件或仅凭进程码推定通过 |

- `--answer=3` 在 stdout 输出一份脱敏 JSON，命令处理阶段的失败也使用这一版本。程序启动失败及输出通道损坏可能没有 JSON。stderr 只作本地诊断，不转发到共享摘要。
- 原有 `ci --json` 在成功生成报告时把 `report.json` 原文写到 stdout。执行失败时可能只有 stderr 和返回码 2。两种选项互斥，旧调用方继续按原协议检查文件和进程。
- `checks.build=LIVE_VERIFIED` 说明核过本次程序、现场采集与报告的绑定。DIFF 和 INCOMPLETE 也能完成这一步，必须同时读业务判定。带 `--previous` 时 `checks.history=REPORT_ONLY`，旧报告和构建关联已核对，未重跑旧程序。首次建立基线为 `NONE`。
- `report.json` 与 `build.json` 保存在同一新目录。复验还会写 `changes.json`。普通 `inspect` 拒绝含 `build.json` 的目录，`PIXELAUDIT_REQUIRE_BUILD=1` 也会拒绝用快照代替构建。保留完整目录，按下节使用 `ci --previous` 重新现场核验。

## 推荐完整步骤

将[严格校验示例](../examples/verified_ci.py)、CLI、相邻的 contracts 目录和 Python 运行环境放在受信、只读的位置。脚本只依赖 Python 3.11 以上与已有的 jsonschema 4.26.0。在受保护的 CI 配置中固定它们的身份。不要从候选工程加载该脚本、依赖或批准摘要。以下配置与后面的旧步骤二选一，各用独占的新目录。

| 环境变量 | 来源 |
|---|---|
| `PIXELAUDIT_BIN`、`PIXELAUDIT_SHA256` | 已核验 CLI 的绝对路径与独立批准的程序摘要 |
| `SUITE`、`POLICY`、`FIXED_REF`、`IMAGES` | 受保护的套件文件、策略文件、固定参考目录和原图目录的绝对路径 |
| `SUITE_SHA256`、`POLICY_SHA256`、`REF_SHA256` | 批准时保存的套件、策略和固定参考 run.json 摘要 |
| `BUILT_PROGRAM`、`BUILT_SHA256` | 可信构建步骤的程序绝对路径和本次摘要 |
| `REVISION`、`JOB_ID` | 完整提交哈希和唯一任务。Actions 中按下方规则绑定真实运行号 |
| `OUT`、`LOG` | 本次独占且均不存在的两个绝对路径，放在输入和历史目录外 |
| `RUN_MODE` | 首轮明确选择 `baseline`。后续选 `recheck`，不能在出错时自动退回首轮 |
| `PREVIOUS_DIR`、`PREVIOUS_REPORT_SHA256`、`PREVIOUS_BUILD_SHA256` | 复验才需，同一旧任务的绝对路径及独立保存的两个批准摘要 |

受信步骤在设置以上环境变量并切换至可信组合包根目录后，执行 `python3 -I -B examples/verified_ci.py`。将整个步骤设为必需检查，直接使用其退出码。不要根据是否有日志或报告判断成功。0 仅表示本次在限定范围通过，1 为已核差异，2 一律阻断，包括配置、证据、进程和文件错误。共享日志不打印原始参数。只有预检过关才会启动 CLI，私有日志目录包含 `answer.json`、`diagnostics` 和 `exit-code`。预检未通过时可以没有日志目录。保留本次全部输出，在受信步骤中独立登记新的报告和构建摘要。

示例先核固定清单、参考端声明的每个 NPY 原文和本次程序，按批准摘要核旧报告、旧构建和构建引用的旧变化文件。这些文件缺失、摘要不符或参考样本与套件不匹配时不启动候选。校验会增加一遍参考附件的顺序读取。运行中保持参考树只读。PNG 与套件的对应关系和数组内容的正式核验仍由 CLI 完成。进程返回后再次核对清单、程序与旧件，核对短答 Schema、任务、退出码、判定、采集标识、挑战、报告、构建及本轮变化。已批准旧构建若没有声明变化文件，也不接受混入其他轮的文件。只验证指定两轮和旧构建直接声明的变化，不递归证明更早任务。采集程序、模型和依赖仍需独立审查，脚本没有为它们提供沙箱。

## 跨两次提交复用固定参考

一次完成参考采集。独立保管套件和策略原文、PNG、整个参考目录（包括 `run.json` 及附件）、可信 CLI 和各项摘要。参考目录以只读方式提供给两次任务。即使输入 PNG 不变，重新采集参考也会产生新的身份。

保留以下 Bash 片段用于复核旧的先运行后校验路径。旧变化文件缺失时，内层 CLI 可能先运行并返回 0，完整步骤必须返回 2。按新流程应使用上方严格校验示例。以下片段在各自的受信任务中运行。变量由受信配置导出到环境，路径使用绝对路径，`OUT` 必须不存在，`LOG` 是本次独占的新日志目录。提交哈希是实际构建所用的完整小写值。Actions 中使用 `GITHUB_SHA`，任务标识形如 `GITHUB_RUN_ID.GITHUB_RUN_ATTEMPT.步骤名`，每次都要唯一。

示例校验器使用 Python 3.11 以上及 `jsonschema` 4.26.0，`ANSWER_SCHEMA` 指向受信的 [短答契约](../contracts/answer-v3.schema.json)。`SUITE_SHA256`、`POLICY_SHA256`、`REF_SHA256` 来自基线审批记录。复验还需从旧任务的独立记录取得 `PREVIOUS_REPORT_SHA256` 和 `PREVIOUS_BUILD_SHA256`。任务开始前核对 CLI、固定输入和程序文件的可信来源并隔离写入权限。

```bash
set -euo pipefail
umask 077
export PIXELAUDIT_REQUIRE_BUILD=1
mkdir -- "$LOG"
args=(
  ci --answer=3
  --suite "$SUITE" --policy "$POLICY" --images "$IMAGES" --ref "$FIXED_REF"
  --program "$BUILT_PROGRAM" --program-sha256 "$BUILT_SHA256"
  --revision "$REVISION" --job-id "$JOB_ID" --out "$OUT"
)
# 首轮显式设为 baseline。第二轮显式设为 recheck，缺少旧件不能退回首轮。
case "$RUN_MODE" in
  baseline) ;;
  recheck) args+=(--previous "${PREVIOUS_DIR:?}/report.json") ;;
  *) exit 2 ;;
esac
rc=0
"$PIXELAUDIT_BIN" "${args[@]}" >"$LOG/answer.json" 2>"$LOG/diagnostics" || rc=$?
printf '%s\n' "$rc" >"$LOG/exit-code"
# 只有匹配预期的本次 PASS 才会返回 0。校验失败时不向共享日志打印材料。
python3 -I - "$rc" 2>"$LOG/check-diagnostics" <<'PY' || exit 2
import hashlib, json, os, sys
from pathlib import Path
from jsonschema import Draft202012Validator

env = os.environ
out = Path(env["OUT"])
def require(ok):
    if not ok:
        raise SystemExit(2)
def unique(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs))
    return value
def read(path):
    require(path.is_file() and not path.is_symlink())
    data = path.read_bytes()
    return json.loads(data, object_pairs_hook=unique), hashlib.sha256(data).hexdigest()

schema, _ = read(Path(env["ANSWER_SCHEMA"]))
v, _ = read(Path(env["LOG"]) / "answer.json")
Draft202012Validator(schema).validate(v)
rc = int(sys.argv[1])
require(v["command"] == "ci" and v["operation_status"] == "OK")
require(rc in (0, 1, 2) and rc == v["exit_code"])
require(v["status"] == ("PASS", "DIFF", "INCOMPLETE")[rc])
require(v["decision"] == ("HOLD" if rc else "PASS_IN_SCOPE"))
require(v["checks"]["build"] == "LIVE_VERIFIED")
report, rh = read(out / "report.json")
build, bh = read(out / "build.json")
require(bh == v["build_sha256"] and rh == v["report_sha256"] == build["report_sha256"])
require(report["status"] == v["status"] and report["exit_code"] == rc)
require(report["cand_sha256"] == build["capture"]["run_sha256"])
identity = build["capture"]["identity"]
require(identity["job"] == {"revision": env["REVISION"], "job_id": env["JOB_ID"]})
require(v["revision"] == env["REVISION"])
require(v["job_id_sha256"] == hashlib.sha256(env["JOB_ID"].encode()).hexdigest())
require(v["program_sha256"] == identity["program_sha256"] == env["BUILT_SHA256"])
for field in ("suite_sha256", "policy_sha256", "ref_sha256"):
    require(v[field] == report[field] == env[field.upper()])
    require(v[field] == (identity if field == "suite_sha256" else build)[field])
previous = changes = None
if env["RUN_MODE"] == "recheck":
    prev = Path(env["PREVIOUS_DIR"])
    previous = env["PREVIOUS_BUILD_SHA256"]
    old_build, old_hash = read(prev / "build.json")
    require(old_hash == previous)
    if old_build["changes_sha256"] is not None:
        require(read(prev / "changes.json")[1] == old_build["changes_sha256"])
    diff, changes = read(out / "changes.json")
    require(diff["current_sha256"] == rh)
    require(diff["previous_sha256"] == env["PREVIOUS_REPORT_SHA256"] == read(prev / "report.json")[1])
require(v["checks"]["history"] == ("REPORT_ONLY" if previous else "NONE"))
require(v["previous_build_sha256"] == build["previous_build_sha256"] == previous)
require(v["changes_sha256"] == build["changes_sha256"] == changes)
PY
exit "$rc"
```

1. 提交 A 指定 `RUN_MODE=baseline`，保存 A 的完整结果和独立摘要。只有同引擎的完整 PASS 或 DIFF 可作为历史输入。若使用故障负控，须核对预期的具体错误及构建绑定，任意一次返回 1 都不够。
2. 提交 B 使用同一 `FIXED_REF`、套件、策略和图片，重新构建候选并独立取得新的程序摘要。用新提交、新任务、新输出目录，指定 `RUN_MODE=recheck`、`PREVIOUS_DIR` 为 A 的原结果目录。确认 B 的 `previous_build_sha256` 等于独立保存的 A 的 `build.json` 摘要。若 A 本身包含变化记录，上面的校验器还要求保留并核对旧 `changes.json`。单独使用 CLI 时，旧变化文件可选，若存在则必须与旧构建摘要一致。该兼容路径只比较指定的两轮，无法证明更早的变化链完整。
3. 将包含校验器的整个步骤设为检查。用唯一完整短答核对本次文件、提交、任务、程序、套件、策略和参考。首次建立基线时两项历史摘要均为 null。`job_id_sha256` 是原始任务标识 UTF-8 字节的 SHA-256，不含换行。故障、缺证和无结论都不放行。

核对输出时，构建凭据中的 `capture.identity.job` 应与受信任务一致。`capture.identity.program_sha256` 来自本次程序，`capture.run_sha256` 对应报告的 `cand_sha256`。参考摘要 `ref_sha256` 只指 `run.json` 原文字节，还需保留清单绑定的参考附件。

## 主动更新参考

先记录变更原因、审批人、旧参考和新参考的完整摘要、策略、套件、引擎版本及期望结果。将新参考收集到独立目录，核对来源与负控。先验证用新参考复验旧结果会得到 `REFERENCE_CHANGED` 和退出码 2，再经批准显式运行新一轮 `baseline`。另以新任务和同一份新参考运行 `recheck`。旧结果继续保留，新旧基线之间不宣称已修复。更换策略、套件或引擎同样要记录原因并重建可比基线。禁止静默重试并删去 `--previous`、手改版本或替换旧记录。

## 根据错误选择下一步

| `error.reason` | 下一步 |
|---|---|
| `REFERENCE_CHANGED`、`POLICY_CHANGED`、`SUITE_CHANGED` | 找回原件并按独立摘要核对。计划更新时按上节审批并重建 |
| `ENGINE_CHANGED` | 快照用匹配的可信旧版只读核验，或从两轮原始记录同版重建。CI 须重新现场采集 |
| `PREVIOUS_MISSING`、`PREVIOUS_INCOMPLETE`、`PREVIOUS_INVALID` | 先找回旧件或补采。普通快照可在新目录单独 compare 当前批次，不能得出历史结论 |
| `PREVIOUS_BUILD_MISSING`、`PREVIOUS_BUILD_MISMATCH`、`PREVIOUS_CHANGES_MISMATCH` | 恢复同批构建、报告及关联记录，检查独立摘要，禁止混包 |
| `BUILD_BOUND`、`BUILD_REQUIRED` | 使用上面的现场复验流程，保留构建凭据 |
| `PROGRAM_MISMATCH`、`JOB_MISMATCH`、`REVISION_MISMATCH`、`JOB_REUSED` | 核对本次独立构建信息，重新启动唯一任务。不要用待验文件自行替换预期摘要 |
| `INPUT_MISSING`、`UNSUPPORTED_FORMAT`、`UNSUPPORTED_LAYOUT` | 查看出错输入。保留原始类型和摘要，按受支持的格式重新采集。路径用单独参数传递，例如 `"./-样本 甲.npy"` |
| `OUTPUT_EXISTS`、`OUTPUT_FULL`、`OUTPUT_WRITE` | 保留原件，检查父目录、权限、临时目录、空间和配额，在可写的新路径重试 |

## 遇到快照返回 1 或 2 时继续读回

下面的示例用于普通快照任务。在受保护的构建任务中继续使用 `ci`。先保证 `LOG` 和 `OUT` 为新目录名，`BATCH` 是本地批次。进程码为 1 或 2 时，只有和本次短答绑定的完整结果才可以读回。读回继续返回源报告的业务码。

```bash
set -euo pipefail
umask 077
mkdir -- "$LOG"
rc=0
"$PIXELAUDIT_BIN" compare --answer=3 --batch "$BATCH" -o "$OUT" \
  >"$LOG/current.json" 2>"$LOG/diagnostics" || rc=$?
pin=$(python3 -I - "$LOG/current.json" "$rc" <<'PY'
import json, re, sys
with open(sys.argv[1], "rb") as f:
    value = json.load(f)
rc = int(sys.argv[2])
if (value.get("format") != "pixelaudit.answer/3" or value.get("command") != "compare"
    or value.get("operation_status") != "OK" or value.get("exit_code") != rc
    or rc not in (0, 1, 2) or value.get("status") != ("PASS", "DIFF", "INCOMPLETE")[rc]
    or not re.fullmatch("[0-9a-f]{64}", value.get("review_sha256") or "")):
    raise SystemExit(2)
print(value["review_sha256"])
PY
) || exit 2
read_rc=0
"$PIXELAUDIT_BIN" inspect "$OUT" --answer=3 --expect "$pin" \
  >"$LOG/read.json" 2>"$LOG/read-diagnostics" || read_rc=$?
[[ "$read_rc" == "$rc" ]] || exit 2
python3 -I - "$LOG/current.json" "$LOG/read.json" <<'PY'
import json, sys
a, b = [json.load(open(path, "rb")) for path in sys.argv[1:]]
if (b.get("command") != "inspect" or b.get("operation_status") != "OK"
    or b.get("read_status") != "OK" or b.get("expectation") != "MATCH"
    or any(a[k] != b.get(k) for k in ("format", "status", "exit_code", "review_sha256"))):
    raise SystemExit(2)
PY
exit "$rc"
```

本次短答的摘要仅用于关联本次写入与读回。跨人交接时还需独立取得并核实摘要。仓库的[现场示例](../examples/ci.sh)继续使用原有 `--json` 与[归档核对](../examples/archive.py)，[源码工作流](../.github/workflows/preview.yml)负责测试及兼容性检查。两者的本机模拟都不能代替远端执行记录。
