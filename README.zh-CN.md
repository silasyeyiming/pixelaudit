# Python 正常，C++ 结果变了。先看模型到底收到了什么。

**PixelAudit** 在本机对照两端的视觉预处理记录。放大这一行，看看哪一侧已经开始补边，再看重新计算后的结果。

![PixelAudit 黑白概念图。一排发光的像素标出差异所在的一行。](docs/images/cover-zh.png)

[查看第 499 行的局部对照](docs/images/row-zh.png)　·　[四格图解](docs/images/steps-zh.png)

图中用灰阶标示分区。打开 `docs/demo/index.html`，勾选“查看原色”可对照 RGB 原图。

演示可离线查看，切换差异、重跑和缺证三种结果，无需安装。

这里用两套 Python 实现模拟不同的取整规则。1280 × 719 缩到宽 640，理想高度是 359.5。参考端取 360，候选端截断为 359。缩放后尺寸不同，补边后才首次量出数值差异。模型输入只有这一行的 640 个像素超差，峰位为 `[320,499,0]`，按 `[x,y,通道]` 排列。本例未运行模型。

[English](README.md) · [独立重算合成案例](docs/V6-CASE.md) · [预览说明](docs/PREVIEW.md)

## 已经有两份输入？

从源码根目录开始，准备 Rust 1.88 或更高版本及本机链接器。编译后用**另一对小型练习数组**试一次，参考在前。

```sh
cargo build --release --locked
./pixelaudit diff examples/start/ref.npy examples/start/cand.npy --explain -o input.html
```

自己的两份输入可以直接替换下方路径，输出名请用新文件名。可信 CLI 组合包的练习文件也可从解包根目录直接读取。

```sh
./pixelaudit diff ref.npy cand.npy --explain -o my-input.html
```

源码练习打开 `input.html`，第二条比较命令打开 `my-input.html`。退出码 **1** 表示比较已完成且发现差异。小练习有 1 个像素的 3 个通道超差。把第二个文件也换成 `ref.npy`，输出改为 `-o same.html`，可以验证一致结果。遇到重名请保留旧文件，改用 `-o input-new.html`。[查看编译要求](#从源码编译)。[查看练习数组与生成方法](examples/start/README.md)

- 使用 NPY 1.0、C 顺序的单张三通道图，布局 HWC / NCHW / NHWC，类型 uint8 或小端 float32。有歧义先核实真实通道轴，再指定 `--layout`。带空格的路径加引号，以连字符开头的路径加 `./`。
- `diff` 默认绝对和相对容差都为 0。上面的 640 × 640 案例使用 `atol=1e-6`、`rtol=0`。仅凭裸数组不能确认同源、色序或原因。
- 默认报告不嵌入整图。明确允许在本地报告中保留像素后才加 `--preview local`，并检查预览预算和实际覆盖范围。整个文件请留在本机。

## 看一次分阶段演示

```sh
./pixelaudit demo --preview local -o demo
```

打开 `demo/index.html`。返回 **0** 表示演示生成成功，首例故意保留 **DIFF / 1**。目录重名时换成 `-o demo-new`。演示默认显示模型输入与绝对差，普通报告仍按原有阶段定位。演示子目录没有完整审核索引，如需只读验包，先用 `demo/evidence` 生成一次普通比较。

## 从手头材料开始

运行 `./pixelaudit guide start` 可离线查看同一份入口清单。把示例路径换成本机可信路径，每次写入都用新位置。

| 准备材料 | 命令 | 预期 | 产物 | 遇到问题 |
|---|---|---|---|---|
| records 下有 suite.json、policy.json、reference/、candidate/ 和 originals/ | `./pixelaudit compare --batch records -o audit` | 0 通过，1 有差异，2 缺证或操作失败。核对状态和检查范围。 | audit/index.html 和 audit/report.json | 缺材料时取回同批文件。输出已存在时改用 -o audit-new。 |
| 同一批记录，先找少数例外 | `./pixelaudit compare --batch records --summary -o compact` | 检查 operation_status、业务状态和未展示组数，保留 review_sha256。 | 终端 JSON 和 compact/ 归档，无 HTML | 缺少附件请补原件。要看网页，另用普通 compare 和新输出目录。 |
| 已有完整结果目录 audit | `./pixelaudit inspect audit --summary` | read_status=OK 表示读档成功，仍返回原业务码。 | 终端 JSON，只读，无新文件 | 按报告序号查样本，从 1 开始，首查的 review_sha256 传给 --expect。摘要不符先取回同轮原件。 |
| 旧候选 previous 与使用相同参考和策略的新批次 records | `./pixelaudit recheck --previous-run previous --batch records -o after` | 重算旧轮并比较变化。按本轮状态读取 0、1 或 2。 | after/index.html 和 after/changes.json | 读档用 inspect after --summary --previous after/previous.json。跨引擎时取原记录同版重算。 |
| 只有源码，先找 Python 与 C++17 送模前的 CPU 缓冲区 | `./pixelaudit guide connect` | 只看接线即可退出。获准后核对两端程序和摘要，再输入 RUN。 | 提示写到终端。授权采集后查看新目录中的 report/index.html 和 capture-scope.json | 没有授权就输入 q 取消，不执行生产者。必要时在授权副本重新接线。 |

比较结果看具体状态。**PASS / 0** 表示所核范围通过，**DIFF / 1** 表示有已确认违规，**INCOMPLETE / 2** 表示缺证，**ERROR / 2** 表示操作失败。缺证与已确认差异可以同时存在，甚至落在同一样本上。读档成功仍保留原业务码，未核的指标保持未知。

按相同规则重新生成后，仅本合成样本通过。候选端缺最终输入时要补采。即使输入一致，坐标还原用错比例也会导致框的位置不同，应另查模型输出、后处理和业务回归。

## 找到批次里的少数例外

使用上表的 `compact` 归档，先读全批结论，再选报告中从 1 开始的样本序号。报告按样本 ID 排序，套件清单的顺序可能不同。把首次查询的 `review_sha256` 赋给 `PIN`，样本序号赋给 `N`，运行 `./pixelaudit inspect compact --summary --sample "$N" --expect "$PIN"`。摘要只绑定同一份结果，来源须另查独立可信摘要。复验目录需另带 `--previous after/previous.json`。[摘要与引用规则](docs/V7-SUMMARY.md)

看网页用上表的普通比较，打开 `audit/index.html`。分组描述观测模式，不能据此推断相同原因或相同空间分布。网页默认折叠样本标识，文件仍可能含敏感信息。

## 只有源码时

在获准的工作副本中运行 `./pixelaudit guide connect`，先看两端真实送模点。可用 `./pixelaudit guide connect --form local.json` 一次填写六个字段。务必核对程序、指纹和输出位置，确认授权后才能输入 `RUN`。参考[可撤销的 Python 与 C++ 接线实例](docs/V7-SOURCE.md)及[采集范围和容量说明](docs/V7-CAPTURE.md)。仅请求输入时，用 `capture-scope.json` 查两端实际导出量。修正后仍要检查业务输出。

仅在教学工程副本中可[审阅两端接线补丁](examples/start/README.md)。

## 先核材料，再看逐阶段证据

材料不明时运行 `./pixelaudit preflight compare --batch records --answer=3` 检查批次。预检不启动采集程序，通过也不能放行。运行 `./pixelaudit compare --batch records --answer=3 -o details` 或 `./pixelaudit inspect audit --answer=3 --sample 1` 可分别查看原位数值、两端规范、证据缺口和最终输入。两边同时越界时，数值可以完全相等。

- [逐阶段事实和版本迁移](docs/ANSWER3.md)说明为什么同一样本仍失败，旧通道问题却未再出现。
- [y=499 四份合成记录](docs/V6-CASE.md)能在本机独立重算。另有[通道排列试算](docs/CHANNEL.md)、[C++ 内存边界](docs/V6-CPP.md)和[构建复验与错误恢复](docs/CI.md)。

## 不确定该选哪个入口

运行 `./pixelaudit guide`。按提示粘贴路径，可以有空格。确认前输入 `q` 取消。源码启动器只在缺少二进制时构建，改动源码后请先运行 `cargo build --release --locked`。

| 手头材料 | 选项 | 能得到什么 |
|---|---|---|
| 还没有数据 | 1 | 五个合成场景，可离线切换和复验 |
| 一对 NPY | 2 | 默认精确比较，必要时单独确认两端布局 |
| 分散的套件、策略和两端记录 | 3 | 同批次的分阶段报告，核对来源声明，未读取 PNG |
| 只有源码 | 4i 或 4 | 4i 展示 Python 和 C++ 接入示例后退出。4 可继续逐步采集，须先授权并确认两个可信入口 |
| 标准批次目录 | 5 | 首次比较。快捷复验选 5r 重算旧候选，5p 引用旧报告，核对材料后确认 |
| 已有结果目录 | 6 | 按报告序号查样本。选 6v 输入独立摘要，按 y+ 同时核对归档中的 previous.json |

## 核对一个差异解释

向导生成报告和标准批次核验默认展示适用的只读试算。直接运行 `diff` 或手动指定快照路径时可显式加 `--explain`。原始判定与策略保持不变。两份最终数组只验证数值关系。

| 看到什么 | 可以验证什么 | 还需什么证据 |
|---|---|---|
| 画布边缘有差异 | 对齐两侧实测几何，分开算内容与四边。内部有一个异常像素也会列出位置 | 对照训练规范和部署参数，才能决定填充值 |
| FP32 数值有细小偏差 | 把参考端按半精度往返，核对仍不相等、仍超差的数量和最大残差位置 | 在可疑转换前后取真实张量。完全吻合也无法证明实际代码走了半精度 |

已有运行环境可在空闲路径执行 `python3 examples/review.py review`，需要 Python 3.11+ 与 NumPy。先打开 `review/mixed/index.html`，查看样本 #2 到 #5，再看 `regression` 与 `corrected`。每次都包含同一正常对照。练习全部使用合成数据。`review/batches/mixed` 是含 PNG 的标准批次，可执行 `./pixelaudit compare --batch review/batches/mixed -o audit`，然后用 `./pixelaudit inspect audit --sample 5`。两条命令都预期返回 2。已生成的完整示例也可直接打开 `review/batch-mixed/index.html`。[复验和验证说明](docs/USAGE.md#核对补边与半精度)

## 让编程 Agent 接手

已有标准批次首选 `./pixelaudit compare --batch records --summary -o audit`，只读同次结果用 `./pixelaudit inspect audit --summary`。旧调用可继续使用 `--answer=2`。可按需提供单个 `SKILL.md`、独立 Skill ZIP 或离线组合包。三者都需要可信且匹配的 CLI，不会自动安装。已有可靠核验脚本时，可继续用它做项目专属检查。

组合包已包含 [随包技能](skills/pixelaudit/SKILL.md)。如单独下载 Skill ZIP，请解压到全新的 `skills/` 目录，得到 `skills/pixelaudit/SKILL.md`。直接在 CLI 同级解压会导致同名冲突。把文件路径交给 Agent，按其产品约定主动加载。已有两份 NPY 时也可直接运行以下示例，标准输出写成精简 JSON，人工复核打开同次生成的 HTML。返回 1 表示有差异。

```sh
out=$(mktemp -d) || exit 2
echo "$out"
./pixelaudit diff py.npy cpp.npy --explain --agent -o "$out/input.html" > "$out/input-agent.json"
```

> 请只读检查我指定的两端记录，用本机 PixelAudit 给出结论、证据位置、缺失项和下一步。新报告只写到我指定的空目录。未经许可不运行采集程序、不改工程、不上传数据。

如需修复，另行确认可改文件、范围和验收方法。保留原始证据和判定策略。

人工转述用“复制排查摘要”，默认省掉原始颜色、业务 ID 和实际路径。详细试算 JSON 可能含敏感边带色值。在正式报告搜索框输入 `#4` 可定位原报告第四例。点“交接当前样本”可复制它和全批结论。“复制整批摘要”只列最多三例。已有结果目录时，用 `./pixelaudit inspect audit --all --agent` 一次获取全表，含通过项。新建比较时仍可在 `compare` 或 `recheck` 追加 `--explain --agent --sample 4`。复制文本不能替代复验用的原报告和快照。详情见[短摘要协议与示例](docs/AGENT.md)。

## 用一次命令跑通 Python 和 C++

准备 Python 3.11+、NumPy、Pillow、C++17、pkg-config 和 libpng 开发包。在全新环境中，可按[接入指南](docs/USAGE.md#首次接入)安装。示例自行生成一张 640×640 色卡，分别用 Pillow 和 libpng 读取并转为 RGB、NCHW、FP32 输入。整个示例不需要模型。

```sh
./examples/first-run.sh trial
```

打开 `trial/audit/report/index.html`。要接入已有项目，按 [Python 示例](examples/reference.py)和 [C++ 示例](examples/candidate.cpp)在实际模型调用前保存张量，让 `pair` 管理原件匹配、两次采集和报告生成。

```sh
./pixelaudit guide pair --images images --ref-program ./reference \
  --cand-program ./candidate --width 640 --height 640 -o first-audit
```

`guide pair` 只限定比较对象，生产者可能保留中间图。若只获准采集输入，先核准两端实际导出行为，再用 `guide connect`。范围不明请取消。

`guide pair` 预填本次给出的路径和宽高，显示参考端与候选端的 SHA-256。核对两个程序和本次授权后，输入 `RUN` 才会启动。直接运行 `pair` 会执行指定程序，仅用于明确获准的可信流程。

## 选择下一步

| 任务 | 入口 |
|---|---|
| 读行列 MAE、P99.9、局部异常和样本统计 | [空间分析和报告](docs/USAGE.md#解释数据) |
| 在两台机器分别采集，或导入已有快照 | [建立套件](docs/USAGE.md#建立套件)与[采集两端](docs/USAGE.md#采集两端) |
| 查通道排列、线性归一化或取整 | `probe color`、`probe rounding` 和[探针说明](docs/USAGE.md#探针) |
| 用同一策略比较，复验已有快照 | `compare`、`recheck` 与[历史来源说明](docs/ANSWER.md) |
| 校验本次构建及现场复验 | [GitHub Actions](.github/workflows/pixelaudit.yml)、[可本机运行的脚本](examples/ci.sh)、[CI 接入](docs/USAGE.md#在-ci-中校验本次构建) |

## 从源码编译

源码方式需要 Rust 1.88 或更高版本、Cargo 和本机链接器。1.88 是项目声明的最低版本，实测范围见[技术预览说明](docs/PREVIEW.md)。首次取锁定依赖可能需要网络。已有源码修改时请重新编译。

```sh
cargo build --release --locked
./target/release/pixelaudit --version
./pixelaudit demo --preview local -o demo
```

预期版本为 `pixelaudit 0.1.0`。源码中的 `scripts/public_test.sh` 可检查格式、编译、运行测试与合成演示。旧归档请用对应可信旧版只读，或用本版从两轮原始记录重建。不要修改版本字段。原有裸 `--answer` 仍使用 `pixelaudit.answer/1`。

## 安全、边界与反馈

- **支持范围**　技术预览离线程序面向 macOS arm64。未承诺 Linux、Windows 原生二进制支持。启动异常先查 `uname -sm`、执行权限、可信来源和包摘要。不要关闭系统保护。网页需支持本地 JavaScript 与 `DecompressionStream` 的现代浏览器。
- **输入范围**　静态 RGB8 PNG、CPU 单图、C 顺序 NPY v1.0。图像阶段采用 uint8 BGR HWC，最终输入采用 NCHW、RGB、[0,1] 内的 FP32。两端记录通过不能保证模型精度或当前部署构建通过。
- **本地与隐私**　CLI 无遥测。报告含统计、标识、摘要和配置，试算可能含实测边带色值。`--preview local` 嵌入像素，采集目录保存原始数组。外部 Agent 可能联网，处理前先核对授权。仅运行已知可信且明确授权的采集入口。Actions 示例默认关闭制品上传。
- **遇到问题**　在仓库 Issues 中选择启动失败、结果与预期不符或工作流反馈，附版本、平台、入口、脱敏状态与最小合成复现。请勿上传私有图片、模型、原始数组、完整报告目录、内网路径或密钥。

PixelAudit 采用 [MIT 许可](LICENSE)。[第三方材料说明](THIRD_PARTY.md)

下次排查输入差异时想再找到它，可以在 GitHub 加星收藏。
