# CLI compatibility · 命令兼容与迁移

[English start](../README.md) · [中文入口](../README.zh-CN.md) · [Scope](BOUNDARIES.md) · [详细用法](USAGE.md)

**New integrations** use [`--json=2`](JSON.md). Each query projects the verified measurements, policy and evidence gaps. Earlier outputs below are for compatibility with existing scripts. An unsupported input contract returns an error and tells the caller to use the current query. `--handoff` still creates a directory.

新接入统一使用 [`--json=2`](JSON.md)。下表供已有脚本迁移。裸 `--json` 仍返回原有数据，裸 `--answer` 仍指旧版短答。旧出口无法完整表达新规则时返回错误。`--handoff` 仍用于交接目录。

## Choose an output · 按用途选择输出

Human help highlights three entry points. Existing scripts keep their explicit output contracts. The examples below work with the practice files in a binary release. Generate `demo` once first, then use a fresh output name for each command. In a source checkout use `examples/start/` for the two NPY files.

帮助首页只列出常用入口。脚本请保留已约定的输出格式。先运行 `./pixelaudit demo --preview local -o demo`，得到练习批次。以下命令分别执行，输出名不能重用。源码中两份练习数组位于 `examples/start/`。

| Selector | Example after `./pixelaudit` | Output · 用途 |
|---|---|---|
| `--answer` | `compare --batch demo/records --answer -o one` | [answer/1](../contracts/answer.schema.json) · bare flag stays on v1，旧版短答 |
| `--answer=2` | `compare --batch demo/records --answer=2 -o two` | [answer/2](ANSWER.md) · compact evidence and paging，脱敏证据、分页 |
| `--answer=3` | `compare --batch demo/records --answer=3 -o three` | [answer/3](ANSWER3.md) · values, rules, coverage and history，分阶段事实与问题变化 |
| `--agent` | `diff ref.npy cand.npy --agent` | Legacy Agent brief，旧版摘要 |
| `--json` | `compare --batch demo/records --json -o details` | Full result JSON，可能包含样本标识和测量值 |
| `--summary` | `compare --batch demo/records --summary -o groups` | [Grouped result](V7-SUMMARY.md) · batch and representative cases，分组与代表样本 |
| `--handoff` | `compare --batch demo/records --handoff -o packet` | Markdown on stdout and `packet/PixelAudit.md`，只把审核过的内容交给获授权的接收人 |

These practice comparisons exit **1** because they contain confirmed differences. They do not indicate a failed invocation. The read-only `inspect` command returns the stored business code on success.

练习数据存在已确认差异，因此以上比较都返回 **1**。读档成功时，`inspect` 仍按原业务状态返回。核对程序退出码、JSON 的操作状态、业务状态和检查范围，避免把读档成功当成业务通过。

- **Language** · `--lang en` or `--lang zh` changes first-use messages and the default report language. Machine enums, protocol fields and exit codes stay fixed. `guide start --english` still works. 报告可切换语言，导出保留原始数据。
- **Conflicts** · Use one selector per example. `--answer=3 --agent` and `--summary --answer=2` fail with exit 2. Write the version after `=`. `diff` accepts only version 3 of the answer protocol, without `-o`, previews or `--explain`. 版本号与等号相连，多个互斥选项不会自动降级。
- **HTML** · For a browsable result run ordinary `compare` without a selector. Batch answers, summaries and handoffs omit HTML. Use a trusted local CLI to read the resulting archive. Prefer the versioned JSON contract over scraping a page or human text. 需要网页时先普通比较，再读取同轮结果。网页内部载荷不作为脚本协议。
- **Privacy** · Verify who may receive each file. A complete archive can contain identifying data even when stdout is redacted. 交接明细、完整 JSON 和命令输出都需先审核。原件、凭据与内部路径留在本地。

## Read an archive or verify a change · 读档和复验

```sh
./pixelaudit inspect three --answer=3 --sample 1
./pixelaudit inspect groups --summary
./pixelaudit recheck --previous-run previous --batch records -o after
./pixelaudit inspect after --answer=3 --previous after/previous.json
```

The first two commands read the exercise above. The next two require your prior candidate directory `previous` and a fresh batch `records` with the same reference, policy, scope and suite. Preserve the trusted `review.json` SHA-256 separately. Pass it to `--expect` to pin a read. Use `inspect --help` for sample and paging restrictions. An archived report proves less about past declarations than a remeasured run.

前两条读取上面的练习结果。后两条需要独立保存的旧候选目录和新批次，套件、策略、范围及参考必须保持不变。将可信来源提供的 `review.json` SHA-256 交给 `--expect`。分页沿用同一摘要，样本序号从 1 开始。仅有旧报告时，可用同版 `--previous old/report.json` 创建复验。旧报告未记录的事实仍属未知。

Use an archive's original trusted CLI for historical reads. To switch engines, preserve the old archive and recompute both runs from the original records under the same new engine. Never edit version fields to force acceptance.

历史归档请保留原件并用匹配版本读取。跨引擎时在新版下用原始记录重算两轮，禁止修改版本字段绕过核验。
