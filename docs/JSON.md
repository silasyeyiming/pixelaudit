# Query a verified result · 自动核对

Use `--json=2` for new scripts. Expect one JSON line on stdout. Check `format`, `operation_status`, `exit_code` and the actual process exit code together. On reads, also require `read_status` to be `OK`. Verify the CLI independently before running a command. Paths in an archive do not authorize program execution.

脚本统一用 `--json=2`。按[契约](../contracts/json-v2.schema.json)核对标准输出中的单条 JSON、`operation_status` 和进程退出码。读档还需 `read_status=OK`。任何缺失、解析失败或返回码冲突都应暂停。归档不能授权运行程序。

For [extended inputs](DEPLOYMENT.md) read `current.jpeg` for encoded dimensions and EXIF orientation. Compare those with the actual decoded stage. The input stage records `observed_dtypes` for half and signed buffers. A `quantization` result separates expected parameters, side statuses and a diagnostic `dequantized_max_abs`. A missing side parameter leaves the metadata unverified, even when physical codes agree.

对 JPEG 分别检查原件和实采解码结果。量化输入分别查看原码、参数和诊断性试算。参数缺失或不一致时，反量化最大差为 `null`，不能解释成 0。

## Start with the practice data · 从练习开始

Run the commands separately in a fresh directory with a verified CLI. The synthetic batch deliberately contains a difference. The two commands after `demo` return 1. The query writes local evidence without a page. To get an HTML page and the same measurements, first run a normal comparison and then inspect that directory.

```sh
./pixelaudit demo --preview local -o demo
./pixelaudit compare --batch demo/records --json=2 -o audit
./pixelaudit inspect audit --json=2
```

For one sample, set `PIN` to the complete `review_sha256` from the comparison. The number in `--sample` starts at 1 and refers to the original report order. Use the same directory and pin for group pages. Obtain the pin independently if you must establish trust across machines.

定点查阅时，将首次输出中完整的 `review_sha256` 赋给 `PIN`。组索引以 `groups[].members` 中的闭区间指定原报告序号，从 1 开始。坐标 `[x,y,c]` 从 0 开始。首行仅展示部分组时，按 `page.remaining` 和 `page.next_cursor` 继续读。跨设备信任还需另行保管可信摘要。

```sh
./pixelaudit inspect audit --json=2 --sample 1 --expect "$PIN"
./pixelaudit inspect audit --json=2 --cursor "$CURSOR" --expect "$PIN"
```

Run the cursor command only if more groups remain, using the exact previous cursor. For rechecks, preserve the historical view with `--previous after/previous.json`. Without the required prior report, history is unverified. Inspect `focus.items[].current.stages`, `issues` and `gaps` separately. If present, `layout_trial` is a coordinate-aligned diagnostic. A physical layout mismatch still fails.

仅在有下一页时将上一页游标赋给 `CURSOR`。复验查阅应同时传 `--previous after/previous.json`，保留相同的历史视角。`focus.items` 内的阶段数值、两侧规则、已确认问题和缺证各自独立。`layout_trial` 只展示按坐标对齐后的试算，不能覆盖原判定。

| Route · 入口 | Meaning · 含义 |
|---|---|
| `diff ref.npy cand.npy --json=2` | Physical array measurements only. 不证明同源、颜色语义、批次值域或模型效果。 |
| `compare --batch records --json=2 -o audit` | Grouped batch and archive digests. 同时看 `errors`、`decision` 和缺证交集。 |
| `recheck --previous-run previous --batch records --json=2 -o after` | Recompute the prior candidate with the same reference and policy. 不跨策略宣称修复。 |
| `inspect audit --all --json=2` | Verify the archive and show stage facts within output limits. 只读验包不重做采集。超限时改用分组和逐样本查询。 |
| `preflight compare --batch records --json=2` | Scope and readiness only. 预检不执行生产者，无正式判定。 |
| `pair … --json=2` | Runs two authorized producers. 真实采集结果写在输出下的 `report/`。 |
| `ci … --json=2` | Live candidate and build binding. 还须独立核对提交、程序和任务。见 [CI](CI.md)。 |

- `PASS / 0` covers only the measured scope. Check `decision` for synthetic data. No model-accuracy claim follows.
- `DIFF / 1` means a confirmed difference or rule violation. Two equal arrays can still violate both ranges.
- `INCOMPLETE / 2` can include confirmed differences. `ERROR / 2` gives no usable verdict. Preflight has its own statuses.
- Keep the **whole** local result directory. A redacted query is a projection. It cannot replace the verified archive. The full evidence can contain identifiers, raw declarations, digests and measurements. Review it before sharing.

判定范围、隐私及旧脚本见 [边界](BOUNDARIES.md)、[兼容说明](COMPATIBILITY.md) 和 [显式策略](POLICY.md)。示例包含[整批](../contracts/examples/json-v2.json)、[单例](../contracts/examples/json-v2-detail.json)和[拒绝](../contracts/examples/json-v2-error.json)。已有裸 `--json` 与裸 `--answer` 保持原义；旧格式无法表达扩展输入时会明确拒绝。

## What stays local · 本地原文

For extended input contracts the private `evidence.json` also binds the original suite and policy bytes. This permits a reader to recompute their SHA-256 values and check the reported rules, IDs, dimensions and ordering. Keep the two source documents together below 6 MiB and the full evidence document within 8 MiB. A caller-provided trusted pin still matters. Someone able to replace an entire unpinned bundle can issue a different bundle.

扩展策略的本地 `evidence.json` 含套件与策略原文，可复算原始摘要、规则、ID、尺寸及顺序。两份原文合计上限 6 MiB，整个证据文件上限 8 MiB。原文编码不提供保密性，不应把完整归档当作脱敏回复。核对来源仍须使用独立可信的摘要。
