# Reading an evidence answer · 如何读短答

This page covers version 2. See [version 3](ANSWER3.md) for separate rule checks, numeric relationships, coverage and issue history.

Choose one command based on what you actually have. Use a fresh output directory. The current batch contains `suite.json`, `policy.json`, `reference/run.json`, `candidate/run.json`, their attachments and `originals/`. For other directory layouts see [usage](USAGE.md). The [capture example](CAPTURE.md) produces a complete local batch.

```sh
./pixelaudit compare --batch records --answer=2 -o audit
./pixelaudit recheck --previous-run records/previous --batch records --answer=2 -o after
./pixelaudit recheck --previous old/report.json --batch records --answer=2 -o by-report
./pixelaudit inspect audit --answer=2 --sample 1
```

`pair --answer=2` also works with two explicitly authorized programs. Its archive is under `report/` in the output. No program is launched by `inspect`. Omit the answer flag when you want an ordinary comparison page. Bare `--answer` keeps [version 1](../contracts/answer.schema.json) and its 4096-byte limit for existing clients. Use exactly `--answer=2` for the [version 2 schema](../contracts/answer-v2.schema.json). This option replaces the output selector for that call. It does not change the policy.

The v1 limit includes the final LF. A page can hold up to eight current exceptions and up to 32 ordinals per change category. Read `returned` and `remaining` for actual counts. On dense batches references may replace long guidance and optional trial labels. Check `checks.trials` and the bound `explain.json` for those labels. A short `next_step` of `inspect` points to the read-only follow-up in `inspect`. Verify its digest independently and supply the arguments directly to the trusted executable.

## First check scope and exit status

| Outcome | Meaning |
|---|---|
| PASS · 0 | The checked scope passed. `SYNTHETIC_ONLY` grants no real release. |
| DIFF · 1 | Confirmed discrepancy. Hold the batch. |
| INCOMPLETE · 2 | Missing or unusable evidence. Other discrepancies can still be confirmed. Hold. |
| ERROR · 2 | No usable business conclusion. Check `error` and `next_step` before trying again. |

Require one JSON line, the expected `format` and matching process and JSON exit codes. A signal, interrupted output, missing file or parse failure gives no success. For archive results also require `read_status=OK`. Read success can accompany business exit 1 or 2. Check `mode`, `scope`, `checks`, `originals`, `attachments`, `comparable` and `skipped`. A declared file can fail verification. A checked file pair can still have incompatible shapes. Pass of the last stage alone does not release a batch.

- In `summary`, `total = passed + incomplete + confirmed_diff − incomplete_with_diff`. `input_diff` counts cases with a confirmed final-input violation. Count the overlap once.
- `checks.current` describes the original comparison, including live pairing versus reading records. `checks.archive` describes the present read. `captures_rechecked=false` on `inspect` means it did not reopen the original arrays or photos. The build and continuity between stages within one side remain unverified. A digest identifies bytes, with no claim about who collected them.
- Current and historical trials are hypotheses. The first confirmed discrepancy is a location in the collected stages. It cannot on its own assign blame or identify a root cause.

## 分页、历史和核验

短答的整批结论独立于选中的行。`sample` 是原报告从 1 开始的序号。默认 `focus` 包含本次非通过以及已核验的恢复项，按原序排列。首屏及续页最多 8 行、8192 字节，含末尾换行。`before + returned + remaining = total`。`focus_count` 始终指全批焦点数。`--sample N` 能单取通过项，`--all` 含全部样本。两者可超过首屏预算，总输出限 8 MiB。只给索引时查看 `index_only`、`omitted` 和 `sample_argv`，不要假定省略的字段为零。

将 `PIN` 设为通过独立可信渠道取得的 `review.json` SHA-256。复验读回附原来的旧报告。仅当 `next_after` 为整数时，将它赋给 `LAST` 继续查询。参数数组按结果根目录解释，先核对可信程序及目录，禁止将外部字符串拼入 shell。

```sh
./pixelaudit inspect after --answer=2 --previous after/previous.json --expect "$PIN"
./pixelaudit inspect after --answer=2 --previous after/previous.json --expect "$PIN" --sample 1
./pixelaudit inspect after --answer=2 --previous after/previous.json --expect "$PIN" --after "$LAST"
./pixelaudit inspect after --answer=2 --previous after/previous.json --expect "$PIN" --all
```

- `--after`、`--sample`、`--all` 互斥。续页必须绑定同一份 `review_sha256` 和适用的历史。初次核验自产的摘要只供后续检查一致性。`--expect` 绑定 review 的原始字节，不能换成 report 或 evidence 摘要。
- `RECOMPUTED` 依据两轮记录重算。`REPORT_ONLY` 只有同版旧报告，原 ABI 码只表明该阶段存在接口问题。未记录的旧声明为 `UNKNOWN`，旧非零数为 `null` 并注明 `NOT_RECORDED`。`NONE` 没有历史。复验目录读回未指定旧报告时为 `UNVERIFIED`，隐藏历史和变化，按提示补齐后从头查询。被绑定文件缺失或损坏时不能把验包失败当成只缺历史。
- `changes` 中新增、持续、恢复、不变和未核实按样本计数。`contracts` 标明阶段、侧别、字段、约定和实读声明。`gaps` 标明缺件阶段、侧别与原因。`previous` 是否出现取决于历史是否核验。`current.final_input` 与样本 `status` 可以不同。
- `nonzero_elements` 统计绝对差大于 0 的可比元素。FP32 超差严格使用 `abs(ref−cand) > atol + rtol × abs(ref)`，等于容差仍通过。uint8 逐值精确比较。元素数与像素数分开。`first_over_xyc` 是首个超差，`max_at_xyc` 是峰值位置，均按零基 `[x,y,c]`。不可比或未记录时查看原因。未单列且未跳过的早期通过阶段峰值为零。
- 旧归档用对应的可信旧版只读核对，或保留原件、套件、策略及两轮记录并用新版重建。禁止编辑版本字段冒充兼容。旧式交接包使用 `inspect DIR --agent`。已有 CI 的构建来源门禁继续适用，短答不能替代构建验证。

## Local audit trail

[Evidence schema](../contracts/evidence-v2.schema.json) · [Recomputed synthetic answer](../contracts/examples/answer-v2.json) · [Its evidence](../contracts/examples/evidence-v2.json) · [Pin error](../contracts/examples/answer-v2-error.json)

`review.json` binds `evidence.json` by digest. Match report sample n to `cases[n-1]`. Evidence records zero-based physical indices in the suite and run manifests, aligned by ID. A missing index or missing declaration remains unknown. Match the declared attachment path and digest against `attachments.json` and keep the original records if independent recalculation is required. `previous.json` and `changes.json` cover the prior report and changes. The full evidence and original reports can contain private identifiers. Keep the archive, logs, HTML and pixels local. Even a redacted answer can contain sensitive metrics and digests. Review before sharing.

For a reproducible check from the source, run `python3 -m pytest -q tests/test_v55_schema.py` after building. The illustrated case uses a synthetic height discrepancy, 360 versus 359, and the first differing input row is y = 499.
