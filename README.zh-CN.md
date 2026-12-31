# PixelAudit

[English](README.md) · [下载发行包](https://github.com/silasyeyiming/pixelaudit/releases) · [MIT 许可](LICENSE)

Python 和 C++ 送入模型的数据一致吗？PixelAudit 在本地核对两端的预处理图像与张量，给出最早能确认差异的阶段，列出仍缺少的证据。

## 按手头材料选一个入口

在已核验的 **Linux x86_64 或 ARM64 GNU** 预编译包解压目录运行。以下练习无需 Rust、Python、联网或模型。每次使用新的输出名。

| 手头的材料 | 命令 | 打开结果 |
|---|---|---|
| 暂无数据 | `./pixelaudit demo --preview local -o demo` | `demo/index.html` → 选择“定位峰值”，查看 y=499 |
| 两份 NPY，参考在前 | `./pixelaudit diff ref.npy cand.npy --explain -o input.html` | `input.html` → 核对差异数值和位置 |
| 已采集的批次 | `./pixelaudit compare --batch records -o audit` | `audit/index.html` → 查看异常、缺证和代表样本 |

演示生成成功返回 **0**，首个合成案例按设计返回 **DIFF / 1**。用 `demo/records` 代替 `records` 即可练习批次。随包的两份 NPY 是独立小练习，预期有一个像素超差，返回 **1**。两端都用 `ref.npy` 并换新输出名，可以复现一致结果。

命令前后可加 `--lang zh` 或 `--lang en`，报告右上角也可以切换语言。从发行页下载 `index.html` 后可直接打开[离线示例](docs/demo/index.html)，选择“查看原色”核对灰阶示意图背后的真实 RGB。默认报告不嵌入整图。只有获准将原始像素写进报告时，才启用 `--preview local`。

**使用源码时**，先在项目根目录用 Rust 1.88 或更高版本和本机链接器运行 `cargo build --release --locked`。首次构建可能需要联网获取锁定依赖。上表两份练习文件改用 `examples/start/ref.npy` 和 `examples/start/cand.npy`，其余命令不变。[下载与重建指南](docs/PREVIEW.md)

新脚本使用 [`--json=2`](docs/JSON.md)。标准化 FP32 或 NHWC 输入请先[显式声明值域与布局](docs/POLICY.md)。

使用新格式前请核对 [JPEG、FP16 与有符号 INT8 的限制](docs/DEPLOYMENT.md)。[批量选项](docs/PERFORMANCE.md)说明了内存预算和逐图复验的成本。

![中文版离线报告。两端缩放高度相差 1 像素，最终输入超差 640 像素，峰值在 x=320、y=499。](docs/images/row-zh.png)

## 如何读结论

[整行异常案例](docs/V6-CASE.md)把 1280 × 719 的合成图缩到宽 640，理想高度是 359.5。一端取整为 360，另一端截断为 359，底部补边相差一行。缩放后形状不同，无法直接作差。补边后画布同形，最终 RGB 输入相差整整一行。该案例没有运行模型。

- **数值**区分完全相同、存在残差但在容差内以及实际超差。无法比较时标为未知。
- **各端规则**单独核验。按默认批次规则，两端都填 −2，即使数值完全相同，也会得到**超差像素 0，双侧超出 [0,1]，DIFF / 1**。
- **缺口与未测项**说明证据范围。即使当前样本通过，也要核对整批状态。`PASS / 0` 为已查范围内通过，`DIFF / 1` 为已确认违规，`INCOMPLETE / 2` 可能同时包含已确认差异，`ERROR / 2` 表示没有有效判定。

## 接入自己的项目

在两端推理调用前记录实际 CPU 缓冲区，参阅 [Python 与 C++ 接线实例](docs/V7-SOURCE.md)和[采集指南](docs/CAPTURE.md)。标准批次包含 `suite.json`、`policy.json`、`reference/`、`candidate/` 和 `originals/`。只运行核对过且有执行授权的生产者，按[采集范围说明](docs/V7-CAPTURE.md)检查两端实际写出的内容。

脚本接入、读档和复验见[兼容说明](docs/COMPATIBILITY.md)。另见[证据边界](docs/BOUNDARIES.md)、[完整用法](docs/USAGE.md)、[构建关联 CI](docs/CI.md)、[通道试算](docs/CHANNEL.md)与 [C++ 缓冲区](docs/V6-CPP.md)。选用 [Agent 工作流程](docs/AGENT.md)时须匹配可信 CLI。外部助手可能传送上下文，请将原始数据和私密报告留在本地。

反馈启动故障或判定疑问时，请在 Issue 中仅提供版本、平台、脱敏状态与最小合成复现。[第三方许可](THIRD_PARTY.md)
