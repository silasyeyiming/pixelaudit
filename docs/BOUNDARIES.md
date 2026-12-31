# What the evidence means · 如何理解证据

[Quick start](../README.md) · [中文入口](../README.zh-CN.md) · [Output contracts](COMPATIBILITY.md)

## Inputs and evidence · 材料与依据

- **Two arrays** · `diff` checks the physical values supplied in two NPY files. Put the reference first. The default absolute and relative tolerances are zero. A quick match leaves source identity, intended color order, preprocessing history and model accuracy untested.
- **Batch** · `compare` checks records against a suite and policy. The default contract covers a single CPU image per sample, C-order NPY v1.0, BGR HWC uint8 image stages and RGB NCHW FP32 input in [0,1]. Original verification supports static RGB8 PNG and the [documented JPEG subset](DEPLOYMENT.md). Schema 2 permits explicit alternative layouts, ranges and dtypes. Check the policy, original-file findings, declarations and verified attachments for the actual scope.
- **Diagnosis** · An earlier shape mismatch may prevent subtraction at that stage. A later valid pair can still be compared. A transform that reduces residuals is a clue. Confirm it independently in the pipeline before assigning cause.

两份数组只能说明当次输入的物理数值关系，不能证明同源、色序、预处理过程或模型精度。批次还核对套件、规则、附件和指定的原件。默认规则要求单图 CPU、C 顺序 NPY 1.0、图像阶段 BGR HWC uint8、模型输入 RGB NCHW FP32 且位于 [0,1]，原件支持静态 RGB8 PNG 或限定的 JPEG 子集。策略 2 可声明其他值域、布局和类型。以实际策略、范围和核验结果为准。

形状不同的阶段无法逐项作差，但下游同形的记录仍可比较。最早观测到的差异不等同于根因。变换后的残差变小也只是线索，需要回到两端程序独立验证。

## Interpret counts · 如何计数

| Example · 例子 | Value result · 数值 | Policy result · 规则 |
|---|---|---|
| Both sides −2 · 两端都为 −2 | Exactly equal, 0 pixels over tolerance · 相等，超差像素 0 | Both outside [0,1] · 双侧越界，DIFF / 1 |
| 0.25 vs 0.26, atol 0.02 | Different, within tolerance · 存在残差，容差内 | In range · 值域通过 |
| 0.25 vs 1.25, atol 0.02 | Over tolerance · 超差 | Candidate out of range · 候选端越界 |
| Candidate missing · 缺候选 | Unknown · 未知 | Incomplete · 缺证 |
| NaN or infinity · 非有限值 | Unknown · 未知 | Nonfinite violation · 非有限值违规 |

These single-stage examples use the default input range. Other stages and batch errors can change the overall result. A sample may have both a confirmed conflict and missing evidence. Add passed, confirmed and incomplete counts, then subtract the overlap once.

上表仅解释默认输入值域下的单阶段事实。整批结果还取决于其他阶段和批次错误。总样本数等于通过数加已确认差异数加缺证数，再减去同时缺证且有差异的样本数。未知像素数不能记成零。

## Sharing and reruns · 分享与复验

Use `--preview local` only when permitted to include pixel data. The default omits full images. Identifiers, hashes, measurements and key values may still appear. Inspect each file before sharing. The CLI does not send telemetry. An external Agent or a user-supplied producer can have its own network behavior.

只有获准嵌入原始像素时才使用 `--preview local`。默认省略整图，仍可能包含标识、摘要、测量值与关键点。分享前逐份审核。CLI 无遥测，外部 Agent 或自带的采集程序可能独立联网。

An archive read checks stored evidence. It does not rerun producers or prove which build is deployed. Recompute after a fix under the same policy and independently verify the business result. For build-bound checks see [CI](CI.md).

读档核查已有证据，不会重新运行采集程序或验证当前部署。修复后按同一策略重算，并独立核对业务效果。构建关联见 [CI 指南](CI.md)。
