# 批次摘要与精确回查

`--summary` 会遍历整批样本，先列缺证和差异，再给原序号、局部指标和核对方法。可用于 `compare`、`recheck`、`pair` 和 `inspect`。输出是一行符合 [pixelaudit.summary/1](../contracts/summary.schema.json) 的 JSON。双数组快查仍用 `diff --answer=3`，构建放行仍走 [CI](CI.md)。

本文的原序号从 1 开始，指 `report.json` 中 `cases` 的顺序。比较时按样本 ID 排序，可能与套件清单的原始顺序不同。按 `cases[N-1]` 和附件的 `sample=N` 核对引用。

## 先看批次，再核一例

已有记录用第一行。有同一套件和固定参考的旧候选时，可改用第二行。命令各自写入新目录，结果包含本地证据。

```bash
pixelaudit compare --batch records --summary -o audit
pixelaudit recheck --batch records --previous-run previous --summary -o after
```

先核对进程退出码、`format` 和 `operation_status`。读档还要核 `read_status`。操作成功后，业务状态 `PASS`、`DIFF`、`INCOMPLETE` 分别对应 0、1、2。操作错误也返回 2，需读 `error` 和 `next_step`。启动失败、输出中断、空文件、捆绑摘要不符均不可放行。不要用 `&&` 串联比较与取证。

- 以 `decision` 和 `errors` 为准。即使所有样本通过，多余记录也能触发批次 `CASE_SET` 和 `HOLD`。合成通过仅供练习。输入通过但业务仍错时，继续检查输出读取、坐标映射和后处理。
- `summary.total = passed + incomplete + confirmed_diff − incomplete_with_diff`。确认差异和缺证可同时出现在同一例。不同问题计数允许重叠。各阶段可计量和跳过的数量见 `comparable`、`skipped`。
- `handoff` 提供可复制的简短交接。核实指定结论时，连同 `references`、`checks` 和 `review_sha256` 一起保留。指令中的目录均相对于本次输出根目录，`pair` 的报告放在根目录下的 `report/`。原始目录可能包含路径、样本标识和像素，分享前请单独核对范围。

复验首查后把 `review_sha256` 赋给 `PIN`。下例从执行复验时的工作目录查询 #96，保留当时的旧报告。普通比较去掉 `--previous`，目录换成 `audit`。如有独立保存的可信摘要，先比对两者。首查返回的摘要可防止误读别批，不能证明签发方身份。

```bash
pixelaudit inspect after --summary --sample 96 --previous after/previous.json --expect "$PIN"
```

也可直接从结果目录执行 `sample_argv` 给出的命令。定点结果的 `detail.current.stages.model_input` 区分超差像素数、超差标量数、非零标量数、首超差和峰位。坐标是零基 `[x,y,c]`。整型精确比较，浮点超差条件为 `abs(cand-ref) > atol + rtol × abs(ref)`。数值未核时保留 `null`。完整规范、几何和旧轮事实可按 `deep_argv` 进入 [第三版短答](ANSWER3.md)。

## 如何还原分组

`group_count` 是全批组数。每例只入一组。先列既缺证又有差异的样本，再列其他缺证、新增问题、其他差异、已不再失败和其余通过的样本。同级按组内数量升序，平局按最小原序号。代表 `representative` 是该组首个原序号。`members` 使用一基闭区间。例如 `[[1,3],[7,7]]` 包含 #1、#2、#3、#7，`count` 为 4。

分组比较两侧声明、规范冲突、形状、阶段覆盖、数值关系、首差、最终输入、缺证及问题集合。可核历史也参与。不同的超差像素数、标量数、非零数、首超差或峰位会分组。峰值大小和均值可在组内变化。`max_abs` 给出最小和最大峰值及对应样本，并列时取最早者。已核旧轮的峰值范围另存于 `previous_max_abs`。形状冲突时会列报告记录的 `ref_shape`、`cand_shape`。附件无效时不能据此断言数组已经实测。

首查上限 8,192 字节，含换行。`page.before`、`returned` 和 `remaining` 均按组计数。第一组的成员区间过长时，首查可以只给代表查询和续页信息。只要 `remaining > 0`，就从输出目录按 `page.next_argv` 续页。不要自行拼接游标或改变历史核验方式。续页上限 256 KiB，定点最多 48 KiB。固定 96 例练习另要求定点也不超过 8,192 字节。需要全量逐行信息时，仍可显式选用 `inspect --answer=3 --all` 或其原分页。

组内相同特征无法证明空间分布或根因相同。跨轮问题按样本、阶段、作用侧、代码及能核实的具体字段匹配。峰位移动仍可为同一问题。样本持续失败时，旧问题可能已不再观察到，同时出现新问题。两轮均有可比依据时才下变化结论。

## 核对引用

`references` 的键是结果目录中的文件相对名。先比对文件原文字节的 `sha256`，再按 `selector` 选择起点，最后依次核 `fields` 中的 JSON Pointer。定点用 `sample`。批次表头共享摘要，成员编号由组的 `members` 提供。

| 选择方式 | 选择与字段示例 |
|---|---|
| `DOCUMENT` | 从文档根开始。#96 输入超差像素数位于 `report.json` 的 `/cases/95/stages/model_input/metrics/different_pixels`。标量数另看 `different_elements`。旧指标使用 `previous.json` 自己的摘要 |
| `SAMPLE` | 在文件自身的 `cases` 中找唯一的 `sample == 96`，再从该记录读相对字段。如 `evidence.json` 的 `/current/model_input/first_over_xyc`、`attachments.json` 的 `/stages/decoded/cand/reason`。这些文件允许乱序 |
| `REPORT_ID` | 取 `report.json` 的 `/cases/95/id`，在 `changes.json` 中按此 ID 找唯一行，再读 `/change`。ID 仅本地用于关联，不写入摘要 |

`checks.history` 的四种取值决定可说的范围。

- `RECOMPUTED` 有同版参考下重算的旧轮，可核 `evidence.json` 的 `/prior`。读档只核已存实物之间的绑定。
- `REPORT_ONLY` 仅引用旧报告。旧声明、未保存的非零数和首超差位置未知，不能从当前数据补造。
- `UNVERIFIED` 表示复验归档未附 `--previous`。仅展示本轮，`sample_argv` 为空。需要历史或定点时，用同一摘要和原旧报告重新首查。
- `NONE` 表示本次没有历史。若只剩旧版归档，请用匹配的可信旧版核验。没有补充证据的轻量目录可用 `inspect --agent`。

`detail.previous.stages` 保留旧最终输入和旧轮有差异、跳过、缺证或数值不等的前置阶段。旧报告没有保存的量会标未知。试算仅在已绑定时查 `explain.json` 的 `/padding/status`。空间分析 `analysis.json` 可能引用分片，普通验包未对其背书。需核具体点、重算或验证真实工程时，仍须使用对应原件完成任务。
