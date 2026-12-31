# Production inputs · 生产输入与证据

PixelAudit checks the arrays that two producers actually consumed. Preserve native dtype, layout and original bytes. Use an explicit input policy for FP16 or signed INT8. The per-tensor diagnostic never replaces a raw-code failure. JPEG source verification and captured decoder pixels are separate checks.

## 从两份真实输入开始

参考端在前，候选端在后。原样保存单图三通道的 NPY 1.0、C 顺序 CPU 数组。支持 HWC、NCHW 和 NHWC，四维数组的批量维必须是 1。形状有歧义时，按生产者物理布局分别传 `--ref-layout` 与 `--cand-layout`。文件含头上限 256 MiB，单边长上限 8192。

```sh
./pixelaudit preflight diff reference.npy candidate.npy --json=2
./pixelaudit diff reference.npy candidate.npy --preview local -o inputs.html
```

预检检查头、形状、长度及布局，数值由第二条命令核实。两份裸数组不能证明来源或实际量化参数。数组或报告可能含敏感数据，带 `--preview local` 的网页应保留在授权设备上。

| NPY dtype | 数值检查 | 必须保留的边界 |
|---|---|---|
| `<f4` 和 `<f2` | 读取小端 IEEE FP32 或 FP16，提升到双精度后计算 `abs(C-R) > atol + rtol * abs(R)` | 不同类型、形状或布局不逐元素比较。NaN、正负无穷均触发 NONFINITE，即使两端字节相同。正负零数值相等，原始位和摘要保留 |
| `\|i1` | 有符号 INT8，直接比较 -128 至 127 的原码 | 浮点容差不作用于原码。原码差 1 仍是差异 |
| `\|u1` | 无符号 8 位，直接比较 0 至 255 | 完整模式的 decoded、resized、letterbox 使用 BGR HWC uint8。无符号数据不能冒充 INT8 |

## 建立可复验的批次

下例假设两套已授权、已接入 [Live 适配器](CAPTURE.md) 的程序都消费 **640 × 640、NHWC、RGB、INT8** 输入。已有记录可直接比较，无需启动任何采集程序。每次选择新的输出目录。

```sh
./pixelaudit init --images images --width 640 --height 640 -o spec
./pixelaudit capture --suite spec/suite.json --images images --program ./reference-provider \
  --layout nhwc --channels rgb -o reference
./pixelaudit capture --suite spec/suite.json --images images --program ./candidate-provider \
  --layout nhwc --channels rgb -o candidate
```

`init` 生成通用 FP32 策略，并按该类型做初始容量检查。保持套件原文不动，另存项目自己的 [policy.json](../contracts/policy.schema.json)。根据部署约定预先确定范围和参数，下列数值仅供演示。FP16 和 INT8 的正式比较按所选策略的实际类型核算容量。

```json
{
  "schema": 2,
  "policy_id": "camera-int8",
  "mode": "input",
  "target_wh": [640, 640],
  "atol": 0,
  "rtol": 0,
  "model_input": {
    "dtype": "|i1",
    "layout": "NHWC",
    "channels": "RGB",
    "value_range": [-128, 127],
    "quantization": {"scale": 0.03125, "zero_point": -3}
  }
}
```

若要核对解码、缩放、补边和最终输入，使用 `"mode": "full"` 并提交实际中间快照与实测几何。可选的 resized 在两端齐备时才比较。仅核 FP16 输入时保留策略外层结构和实际目标尺寸，根据业务要求设置浮点容差，将 `model_input` 换成与实际输入一致的声明，例如下例。

```json
{
  "dtype": "<f2",
  "layout": "NCHW",
  "channels": "RGB",
  "value_range": [-3, 3]
}
```

量化模式使用每张量一个正有限 `scale` 和 -128 至 127 的整数 `zero_point`。INT8 的闭区间端点必须是递增整数，`atol` 与 `rtol` 均为零。仅核原码时，可在策略和两端记录中都省略 `quantization`。按通道量化、自动重新量化与跨类型转换均不支持。

| 观测 | 业务结果 |
|---|---|
| 参数相符，原码不同 | DIFF，保留超差个数和最大原码差。共同零点抵消，`dequantized_max_abs` 只显示 `scale × max_abs`，超过有限数范围时留空 |
| 参数冲突，或策略未要求但采集端声明参数 | ABI 差异，原码完全相同也不通过，反量化峰值留空 |
| 策略要求参数但某侧缺失 | INCOMPLETE，若来源和两份原码均可信，保留原码比较结果 |
| 来源不一致、原件核验失败或附件异常 | 隔离受影响的证据，禁止根据相同数组推定同源 |

## 原件、方向与颜色

`images/` 可混放静态 RGB8 PNG 和以 `.jpg`、`.jpeg` 结尾的 JPEG，扩展名不区分大小写。PNG 仍不接受透明、动画或 EXIF。包含 JPEG 时套件使用 schema 2，每个 JPEG 样本包含 `jpeg.coding`、`jpeg.encoded_wh` 和 `jpeg.exif_orientation`。方向缺失为 null。策略版本、套件版本和是否核对原件各自独立。

- 支持常见 8 位三通道基线及渐进 JPEG，要求完整的帧、扫描、Huffman 表、系数覆盖和结束标记，最多 128 次扫描。灰度、CMYK、损坏的熵数据、含糊或越界的 EXIF 方向、尺寸超限会被拒绝。
- 原件检查对**收到的字节**计算 SHA-256，核对编码尺寸和方向声明并验证可解码性。解码探针按编码方向读取 RGB，不执行 EXIF 旋转或 ICC 色彩管理。实际生产者的输出单独记录。若程序按 EXIF 自动旋转导致尺寸改变，应保留该事实，排查 SHAPE。
- 要核对原件，将每个套件 ID 的未改动原件放在 `originals/<id>.jpg` 或 `originals/<id>.png`。原始文件扩展名为 `.jpeg` 时，归档副本仍使用 `.jpg`，只复制字节。严禁解码后重存。额外文件、别名及链接会使核验不完整。
- 同一个 JPEG 在不同解码器、方向策略或色彩设置下可能产生不同像素。原件通过且 decoded 有差异时，先定位实际解码条件。反之，像素相同也不能使摘要不一致的原件通过。

## 比较、移交和复验

```sh
./pixelaudit preflight compare --suite spec/suite.json --policy policy.json \
  --ref reference --cand candidate --originals originals --json=2
./pixelaudit compare --suite spec/suite.json --policy policy.json \
  --ref reference --cand candidate --originals originals --explain --preview local -o audit
./pixelaudit inspect audit --json=2
```

缺少原件时省略两条命令的 `--originals originals`，结果仅核对运行记录声明。快照核验不替代 [构建验证](CI.md)。已有标准批次可用 `compare --batch records -o audit`。面向程序使用 `--json=2`，旧出口遇到无法表示的字段会拒绝。

核对 `report.json` 的每个阶段、`attachments.json` 的文件状态和 `evidence.json` 的实测类型与量化声明。扩展输入的移交目录须保留证据文件。扩展归档在本地 `evidence.json` 的 `input_documents` 中以 Base64 保留套件和策略原文，用于核对摘要、样本顺序、尺寸、JPEG 方向及量化规则。Base64 可逆，原文可能包含项目标识和输入来源摘要，整个目录仅交给获授权的接收人。两份原文合计最多 6 MiB，完整证据文件仍限 8 MiB。

离线验包时按 `PixelAudit.md` 使用独立渠道收到的摘要，分别检查归档完整性和业务状态。用原策略、原参考及新跑次复验，例如 `recheck --previous-run previous --batch records -o after`。采集冲突、丢件或前后策略改变时，不将未核实的变化当作修复。

[双端采集](CAPTURE.md) · [运行记录](../contracts/run.schema.json) · [原件报告](../contracts/report-v2.schema.json)
