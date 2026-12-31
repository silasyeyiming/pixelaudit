# PixelAudit 使用指南

从项目根目录或可信预编译包运行。完整合同、示例、测试脚本和采集器位于源码包。所有输出都用新名字。[运行清单](../contracts/run.schema.json)记录阶段声明。核原件时使用[扩展报告格式 2](../contracts/report-v2.schema.json)。快速检查和探针使用独立输出，不能当作正式基线。

材料明确时直接选择命令。材料不明才用 `./pixelaudit preflight` 查看支持状态。需要把原位数值、规则冲突和缺证分开，或逐项核对两轮问题时，使用[分阶段核验和迁移说明](ANSWER3.md)。另见[C++ 缓冲区](V6-CPP.md)、[通道试算](CHANNEL.md)、[整行异常复现](V6-CASE.md)及[绑定构建的 CI 流程](CI.md)。

## 解包后的第一步

先在 Linux x86_64 GNU 上核实压缩包来源和独立摘要，进入可信的解包目录。用 `./pixelaudit diff ref.npy cand.npy --explain -o input.html` 试一对随包小型合成数组，参考在前。预期返回 1。打开 `input.html` 检查一处像素的三个通道。遇到重名，换成 `-o input-new.html`。对照一致结果时，两端都填 `ref.npy` 并用 `-o same.html`。练习与[整行异常图解](images/steps-zh.png)使用不同输入。

完整命令、产物和恢复可离线运行 `./pixelaudit guide start` 查看。英文可加 `--lang en`，`guide start` 仍支持 `--english`。从源码编译时给两个数组路径都加 `examples/start/` 前缀。[小练习的合成方式](../examples/start/README.md)

## 从材料开始

| 手头材料 | 第一步 |
|---|---|
| 已知先后顺序的两个 NPY | `./pixelaudit diff ref.npy cand.npy --answer=3`。布局未知或有歧义先核实 |
| 标准批次 | `./pixelaudit compare --batch records --summary -o audit`。若文件散放，改用 `--suite S --policy P --ref R --cand C`，有原件核验要求时指定 `--originals DIR` |
| 已出结果 | `./pixelaudit inspect audit --summary`。已有构建任务用[受信 CI](CI.md)核实任务和程序 |
| 当前批次与旧候选 | `./pixelaudit recheck --previous-run previous --batch records --summary -o after`。只有同版旧报告时使用 `--previous old/report.json` |
| 源码 | 先读[真实消费点示例](V7-SOURCE.md)。获准后再用 `./pixelaudit guide connect` 查看接线并采集 |

[分组摘要](V7-SUMMARY.md)和旧短答都不会生成网页。要查看离线分组和热力图，在新输出路径生成普通报告，再用 `inspect` 读取。程序返回 1 或 2 也可能完整写入了证据。请先核操作状态和业务码。

### 直接进入向导

`./pixelaudit guide connect --form local.json` 会在当前目录创建空白表格，已有文件只读。按实际任务填 `images`、`ref_program`、`cand_program`、`width`、`height` 和 `out`。路径相对启动目录。仅在本机保存，已有文件请自行限制访问。表格不记录授权，交互修正也不写回文件。核对程序路径及 SHA-256 后再决定是否输入 `RUN`。`q` 可取消。接入向导只请求模型输入，详见[实际采集量](V7-CAPTURE.md)。

`./pixelaudit guide recheck` 按固定参考重算旧候选。只有同版旧报告时用 `./pixelaudit guide recheck --report`。`./pixelaudit guide inspect` 只读验包，复验时可选择核对包内旧报告。查看旧版本的包须用可信的同版程序，或从原始记录在一个新版本上重建两轮。

## 直接比较和复验

```sh
./pixelaudit compare --batch records --answer=2 -o audit
./pixelaudit recheck --previous-run previous --batch records --answer=2 -o after
./pixelaudit recheck --previous audit/report.json --batch records-next --answer=2 -o next
```

三条命令均保留本地证据，只向标准输出写一条 [短答复](AGENT.md#直接回复核验结果)。要看网页时去掉 `--answer=2`，运行后打开结果目录的 `index.html`。需要同一次结果的短答时运行 `./pixelaudit inspect audit --answer=2`，不再读取原始数组。裸 `--answer` 仍为旧协议。两份孤立 NPY 可用 `diff --answer=3`，兼容 `diff --agent`。[新版短答和证据边界](ANSWER.md)

`previous` 指旧候选目录，内含 `run.json` 与实物。`--previous-run` 用本轮同一套件、策略、参考记录和原件范围重新读取旧候选并核对附件。旧轮可以有已确认违规，不能缺证。`--previous` 直接使用可信同版报告原文，不重读历史数组。两种方式互斥，均要求两次独立采集，参考记录相同，候选生产者和入口连续。不要改写旧文件来消除版本差异。带构建身份的复验请使用 `ci --previous`。

已有两个可信、接好 Live 采集的程序时，可运行 `./pixelaudit pair --images images --ref-program ./ref --cand-program ./cand --width 640 --height 640 --full --answer=2 -o live`。输出在 `live/report/`，两份采集凭据在 `live/ref/` 和 `live/cand/`。目录含原始快照，应按敏感数据保管。采集按图片内容核对，不假定图片名是样本 ID。去掉 `--full` 只要求最终输入。只运行明确授权的程序，每图每端默认超时 120 秒。现场采集不能替代部署构建验证。

## 从手头材料开始

在解包目录或源码根目录运行 `./pixelaudit guide`。选择材料，按提示逐行输入路径。路径可含空格，无需转义。请给出真实路径，路径按字面读取。输入 `4i`，查看接入示例和命令模板后自动退出，全程只读。选 `4` 再输入 `pair` 可逐项填写，也可用 `guide pair` 预填参数。两种路径都先列出两端程序和 SHA-256，再由你核对。仅当你确认两个可信入口均已获准并输入 `RUN`，向导才会执行现场采集。无效路径可当场重填。比较已有记录时，请核对参考端、候选端、检查范围、容差和新输出位置，输入 `y` 确认。输入 `q`、关闭输入或拒绝确认会取消，不创建报告。取消和查看说明均返回 0，只代表本次交互结束。

| 选项 | 输入顺序 | 查看结论 |
|---|---|---|
| 1 合成演示 | 新目录 | 打开目录下的 `index.html`，各场景均为合成数据 |
| 2 两份数组 | 参考 NPY、候选 NPY、新 HTML 文件 | 默认精确比较。通道轴有歧义时分别确认 NCHW 或 NHWC，无法验证原件 |
| 3 正式比较 | 套件、策略、参考记录目录、候选记录目录、新目录 | 打开 `index.html`。保留同目录 `report.json` 和配套分析，以便交接 |
| 4i 只读说明 | 无需输入其他参数 | 显示 Python 与 C++ 接入位置、可编辑命令和核验路径后退出 |
| 4 项目源码 | 回车查看完毕。已有获准运行的两端程序时输入 `pair` | 核对图片、程序摘要、实际宽高与输出后再确认。现场采集结果在 `report/` |
| 5 标准批次 | 批次目录、新输出目录。`y` 首次比较，`2` 旧报告，`3` 旧候选 | 自动核对原件并试算，输出整批结论、`review.json` 和 HTML |
| 6 离线结果 | 结果目录、原序号或回车。`e` 添加独立摘要，`p` 提供旧报告，`y` 确认 | 只读核对目录内材料。输入 `5` 或 `#5` 查第 5 例，空行查概况，均返回整批的码 |

**快捷选项**　首次进入菜单时可直接输入 `5r`（重算旧候选）或 `5p`（引用同版旧报告）。依次填写本批目录、新输出、历史材料，再确认。已从可信渠道取得 `review.json` 摘要时选 `6v`，填写结果目录、原序号和独立摘要。输入 `y+` 同时核对包内 `previous.json`，或先按 `p` 另选旧报告。只按 `y` 且未指定旧报告时，历史不核验。

核对两份数组时，确认页可用 `s` 交换两端、`r` 或 `c` 更正一侧、`o` 更改输出位置。两份 FP32 数组默认精确比较。有明确约定时在确认页输入 `t`，依次填写绝对与相对容差，核对新规则后确认。uint8 始终精确。过小或精度超出可交接范围的数值会被拒绝，例如 `1e-400` 不能当作 0。正式比较只读策略。预览后修改 NPY、套件、策略或任一清单会中止，请重新核对。附件与清单不符则保留证据不足。

向导生成 HTML 时默认不嵌入整图和关键点像素。先读整批状态，再看所选样本。一个样本可以同时缺证和超差，不能将两项相加。首差只表示最早观察到异常的阶段。跳过表示未做该阶段的业务判定。检查过程中缺件、错源或摘要无效时，先处理对应的证据缺口。可独立验证的其他差异仍然有效。

### 人和 Agent 接力

普通比较与复验的网页可按原序号查看两轮对照。“复制本例结论”保留整批决定和该例的可比数值。切到 JSON 后复制的是该例片段。“复制整批结论”优先列出本次异常和已核验恢复项。“复制排查摘要”随当前样本变化，默认省略路径、业务 ID 和原始色值。本地 HTML、试算文件与详细的 Agent JSON 即使未嵌入整图也可能包含实测边带色值。正式报告可按原序号搜索 `#4`，点“交接当前样本”保留该例与整批状态。“复制整批摘要”最多展开三个异常样本。数组页使用“复制给 Agent”。保留 `attachments.json` 查看逐侧逐阶段核验结果。核验成功只说明附件与声明相符，错源仍不可比较。样本序号从 1 开始，像素坐标从 0 开始。剪贴板不可用时，可在预览框中手选复制。完整 JSON 仍可能包含标识和配置。精简摘要保留尺寸、数值统计与正式报告摘要值，分享前仍要核对授权，外部 Agent 的上下文可能离开本机。

`diff`、`compare` 和 `recheck` 均可加 `--agent`。标准输出只有一条 `pixelaudit.agent/1` JSON，与 `--json` 二选一。可同次写出 HTML。进程码 2 时先区分 `INCOMPLETE` 和 `ERROR`，前者是有效的缺证报告，后者没有业务判定。详见[命令和字段](AGENT.md)与[可按需加载的技能](../skills/pixelaudit/SKILL.md)。

复验时需要旧候选或可信同版旧报告、原套件、原策略、原参考和一次新的候选采集。复制文本、两份裸 NPY 和历史构建快照不能替代这些材料。跨引擎版本不直接复验。旧归档保留原字节，用对应可信旧版只读。若升级，请在同一新版本对两轮原始记录重建，保留旧版原件和结果。

## 标准批次与原件

两份最终数组直接用 `./pixelaudit diff py.npy cpp.npy --explain -o input.html`。只有需要正式核对同源记录时才需要套件和策略。已备好的批次在同一层使用下列固定名称。

```text
本次记录/
  suite.json
  policy.json
  reference/run.json
  reference/data/
  candidate/run.json
  candidate/data/
  originals/<id>.png
```

1. 套件使用两次采集时共同引用的原始 `suite.json`。从既定规则取得 `policy.json`，例如将 `full.json` 按原字节复制并改名。保留两端的整个记录目录，不编辑清单。
2. 按套件中每个合法 ID 放置对应的原始 PNG。即使两个 ID 的摘要相同，也要分别保留各自文件。不要靠排序猜配、重新编码 PNG 或使用符号链接。未建立记录时先看[采集两端](#采集两端)。
3. 选用一个新输出目录。程序不递归查找其他批次，不执行快照目录内的程序。标准路径自动启用原件核对和只读试算。

```sh
./pixelaudit compare --batch "./本次记录" -o audit
./pixelaudit compare --batch "./本次记录" --agent --no-html -o audit-agent
./pixelaudit recheck --batch "./修后记录" --previous audit/report.json -o after
```

第二条是只需要机器输出时的替代路径。第三条要求之前的 `audit/report.json` 完整可信、策略及核验范围一致，且使用同一版引擎，不能从缺证批次复验。请保留原件、参考端、覆盖和策略，候选端须为真实的新跑次。带构建绑定的历史继续走 CI。

自有目录无需重排，按实际路径显式给出下列参数。不要与 `--batch` 混用。

```sh
./pixelaudit compare --suite spec/suite.json --policy spec/full.json \
  --ref py --cand cpp --originals "./原始 PNG" --explain -o checked
```

| 核验层级 | 可以确认什么 |
|---|---|
| 未传原件 | 按原策略核对清单声明、附件和可比数组。两端声明一致仍属于**未核原件**。 |
| 要求核原件 | 读取 `<id>.png` 的完整字节 SHA-256，核对解码、尺寸、套件和两侧来源声明。按侧看声明与实物的对应关系，附件核验另计。 |
| 原件缺失、损坏或不符 | 隔离受影响的样本，禁止跨端作差或算作恢复。其他样本的有效结论仍保留。即使 8 份附件各自通过也不能抵消错源。 |

缺少整个必需目录时先补齐目录或改用适合现有材料的完整命令。额外文件、重名或别名问题须核实，不能仅凭已列样本均通过而放行。保留结果目录原貌，勿在输入记录树或 `originals/` 内创建输出。

## 轻量交接包

适用于需要逐例交班的离线快照。先运行 `./pixelaudit compare --help`。本版支持 `--handoff`。旧包请先确认该选项存在。下列两种生成方式按任务任选其一。输出名不能已存在。

```sh
./pixelaudit compare --batch "./本次记录" --handoff -o packet
./pixelaudit recheck --previous old/report.json --batch "./修复后记录" --handoff -o after
```

人读 `PixelAudit.md`。加 `--agent` 后标准输出为一条 `pixelaudit.agent/1` JSON，另含 `review_sha256`，班报仍写进目录。请将该摘要通过可信渠道单独传递。核实旧报告时，若文件名为 `report.json` 且同层已有 `review.json`，两者须一致。无索引的独立旧报告仍可用，来源须自行核实。

包内保留 `PixelAudit.md`、`review.json`、`report.json`、`attachments.json` 和 `explain.json`。复验另含 `changes.json` 和当时使用的 `previous.json`。自动启用试算，不含 HTML、行列曲线、`analysis.json` 或单独的 `handoff.json`。不能同时用 `--preview`、`--sample` 或 `--json`。完整结果仍可能含客户标识、环境信息和边带色值。只在获授权范围内传整个目录，避免拼接文件。

接手人在可信程序所在目录执行对应命令。把 `SHA256` 换成另行收到的索引摘要。

```sh
./pixelaudit inspect packet --expect SHA256 --all --agent
./pixelaudit inspect after --previous after/previous.json --expect SHA256 --all --agent
```

先确认 `read_status=OK`，且 `integrity`、`expectation`、`brief_status` 均为 `MATCH`。复验另须 `history=VERIFIED` 才可引用变化。少了字段、班报或可信摘要均不得声称已完整核验。未指明 `--previous` 时历史和复验班报未核实，即使目录里存在旧报告。核验成功仍返回业务退出码 0、1 或 2。读取失败时没有业务判定。检查只约束上述文件和判定关系，不会重读实物，也不等于对客户身份、实际生产构建或模型精度作出保证。冲突请回到可信原件和快照。

## 离线查看与核对

| 接手任务 | 需要带走的材料 |
|---|---|
| 看结论、按序号定位和复制简短工单 | 一个 `index.html`。断网双击即可。HTML 展示生成时的记录，不会重读原件或认证文件。 |
| 核对材料关联 | 完整结果目录和通过可信渠道另行取得的 `review.json` SHA-256。要核实复验历史还需旧 `report.json` 原文。 |
| 重新比较 | 原套件、原策略、两端原始快照及当时纳入核验的 PNG。需要确认当前构建时使用可信 CI 现场采集。 |

```sh
./pixelaudit inspect audit
./pixelaudit inspect audit --sample 5
./pixelaudit inspect audit-agent --all --agent
./pixelaudit inspect after --previous audit/report.json --sample 4 --agent
./pixelaudit inspect audit --expect "$TRUSTED_REVIEW_SHA256" --all
```

最后一条需先将独立取得的 64 位十六进制摘要存入环境变量。查询只读，不需要网络、原模型、源 NPY、Python 或写权限。更换机器时使用目标平台对应的同版解包程序。

- 打开本地 HTML，在首屏选择“复制交接说明”取得整批简短工单，包含省略数。点击说明内的样本序号可定位明细。还可点“说明外的异常”下的编号，或搜索 `#5` 查未列出的样本。“下载全表 JSON”按原始字节保存 `review.json`，单独下载不等于核对整套材料。
- `inspect` 将读取是否成功、目录关联是否一致、外部摘要、历史核对状态和原报告结论分开。无独立摘要最多说明内部一致。无旧报告只能标记历史未核，不能据此断言恢复。即便全部匹配也不证明签发方、采集过程或本次构建。
- 成功时退出码仍是原批次的 0、1 或 2。选中正常项不会把整批改为通过。读取失败也返回 2，先看读取状态。遇到混包、截断、序号错配或摘要冲突，请取回同一批的完整目录及可信摘要，不能现场重写摘要消除冲突。
- 旧版没有 `review.json` 时可直接看可信原版 HTML，或在同一新版用原始快照重新建立基线。不要拼接不同版本的结果。完整目录可能包含业务标识和实测边带色值，只向获准接收方移交。

## 核对补边与半精度

先看整批判定、缺口和策略。试算只读本次实际核验的数组。退出码 0、1、2 仍对应原始通过、差异和证据不足或执行错误。错源记录两项都禁止，其他可比样本照常检查。使用 `--explain` 的命令示例在下面，按手上的材料选择其一。套件与策略必须来自可信档案，输出目录应当全新。

```sh
./pixelaudit diff ref.npy cand.npy --explain --agent -o input.html
./pixelaudit compare --suite spec/suite.json --policy spec/full.json --ref ref --cand candidate --explain --agent -o before
./pixelaudit recheck --previous before/report.json --suite spec/suite.json --policy spec/full.json --ref ref --cand fixed --explain --agent -o after
```

`diff` 默认绝对、相对容差均为 0。有明确约定才加 `--atol` 或 `--rtol`。仅有 NPY 时无法检查同源、补边或责任端。HTML 内有单独的“下载验证详情”，按原字节保存为 `explain.json`。不写 HTML 时，`--agent` 仍给出试算。若只用 `--json --explain` 且不指定输出文件，标准输出是原始数组结果，标准错误给出试算 JSON。

正式比较和复验使用策略中的容差。开启试算会新增 `explain.json`，即使使用 `--no-html` 也保留。试算不可用时查看 `reason`。保留 `report.json`、`analysis.json`、`attachments.json` 及其他配套文件。首次已知故障与正常对照应各留一份。复验时原始套件、参考端、覆盖和策略不可变化，缺证批次不可当作已知基线。

| 项目 | 确认范围 | 不能推出的结论 |
|---|---|---|
| 边带与内容 | 同源同阶段、相同 HWC BGR uint8 画布。两侧缩放尺寸和四边距必须与画布相符、内容框对齐。只接受实测几何，合成例外且明示。四角归上下边，侧边只含中间内容行 | 普通图的边缘恰好同色无法证明存在补边。某条边不同、边带异色或内容有残差都不能直接说仅填充值不同 |
| 半精度往返 | 同形、同布局、有限的 FP32 数值。参考端独立行缓冲按 IEEE binary16 最近舍入、中点取偶，再转 FP32。保留次正规，正负零相等。绝对值达到 65520 的参考值不可安全往返 | 逐值相等只说明试算相容。原本相等或转换没有改变任何参考值时，试算不支持半精度假设。缺解码阶段即使最终输入相容也仍缺证 |

试算前后超差数之差不能解释成修复率。原始与残差均按 `绝对容差 + 相对容差 × |原始参考值|` 判断，严格大于才计超差。坐标从零开始，顺序 [x, y, c]，并列峰值按 y、x、c 首次出现选取。不等数和超差数可以不同。试算对原本正常的样本也可能引入偏差，不计入原始异常。

内容尺寸不同时先核对两端真实几何。可按[探针](#探针)说明另做实验，取整候选要求固定 640×640、居中等比、无裁剪、关闭 auto，并按程序每次生成的校验图逐次记录内容高度。不能把业务图的单个高度当成该序列。怀疑色序时可另取恒等几何的标准色卡。取整、通道重排和半精度相容均不足以单独判断根因。

### 在离线目录完整练习一次

运行 `python3 examples/review.py review`。随包程序需要 Python 3.11+ 和 NumPy。程序生成确定性合成图、五组本地记录与报告，并把原始命令、状态和摘要写入 `review/evidence.json`。重复运行请换新路径。按下表核对。

| 文件 | 应见结果 |
|---|---|
| `review/mixed/index.html` | #1 正常。#2 仅边带常量不同。#3 缺候选解码且最终输入与半精度往返完全相容。#4 记录错源，八份附件均已核，禁止作差。#5 内容区 [46,65,1] 留下一个差异 |
| `review/mixed-sample-4.json` | 选中第四例，批次仍为 INCOMPLETE。用 `python3 -I examples/verify_handoff.py review/mixed-sample-4.json review/mixed` 复核关联 |
| `review/before/index.html` | 同一批五例的完整历史，#2、#3 存在差异。仅这个完整历史用于下两行复验 |
| `review/regression/changes.json` | #2 恢复，#3 仍异常，#5 新增异常，#1 与 #4 维持通过 |
| `review/corrected/changes.json` | #2、#3 恢复，另三例维持通过。快照复验不代表部署代码已经更正 |
| `review/arrays.html` | 只有数值试算。用 `python3 -I examples/verify_handoff.py review/arrays-agent.json review/arrays.html` 核验绑定 |

正式判断只看 `report.json`。混合批次的整批摘要仅列 #2、#3、#4，需按 `sample` 从 `explain.json` 读取 #5，不能把摘要按数组位置和全表配对。#1 通过不改变整批缺证和退出码 2。详见[按原序号查试算](AGENT.md#读取试算并留存可复核材料)。

向导自动展示试算。向导的整批复制保留基础范围，选择“交接当前样本”或数组的“交接试算结果”才带试算详情。显式 `--explain` 生成的整批摘要已经包含代表样本试算。64 例起的网页会无损压缩交接数据，需支持 DecompressionStream 的现代浏览器。未授权时不要把报告、摘要或边带常量发送给外部服务。

## 首次接入

只看演示时，解压 CLI 后运行 `./pixelaudit demo --preview local -o demo` 即可，无需其他运行库。若要试用两种语言的现场采集，请在新虚拟环境安装最小示例依赖。Ubuntu 需要 `g++`、`pkg-config`、`libpng-dev` 和 `python3-venv`。macOS 需要 Xcode 命令行工具和可由 `pkg-config --exists libpng` 找到的 libpng。自有程序无需采用示例的解码库。

```sh
python3 -m venv pa-env
. pa-env/bin/activate
python -m pip install --only-binary=:all: numpy pillow
./examples/first-run.sh trial
```

首跑脚本需要 Python 3.11+。若需与 CI 一致，在 Python 3.12 环境固定 `numpy==2.2.6` 和 `pillow==13.0.0`。`trial/images/chart.png` 是工具生成的测试色卡。`trial/audit` 下的 `spec`、`ref`、`cand`、`report` 分别是清单、参考记录、候选记录和报告。浏览器打开 `trial/audit/report/index.html` 应看到输入通过。示例只做读取、布局转换和除以 255，未执行模型。它不缩放任意图片。

### 接入自己的一对程序

已集成的两个入口可通过向导预填。先核对受信构建输出和下面的参数，确认执行时只接受 `RUN`，缺项或输入无效时可更正单个字段。执行成功后打开 `first/report/index.html`。普通现场采集的摘要绑定不能替代 CI 中独立的构建核验。

```sh
./pixelaudit guide pair --images images --ref-program ./reference \
  --cand-program ./candidate --width 640 --height 640 -o first
```

为两端各准备一个可执行入口。每个进程接收一张本地 PNG，用原有流程处理，在模型调用前同步记录实际 CPU 张量。通过 `Live` 取得源文件和采集标识。下例中 `preprocess` 和 `model` 代表项目中原有的函数。

```python
from pixelaudit_capture import Live

job = Live()
x = preprocess(job.input)
job.tensor(x)  # 若为 CPU PyTorch 张量则传 x.detach().numpy()
model(x)
```

```cpp
#define PIXELAUDIT_ORT
#include "pixelaudit.hpp"

pixelaudit::Live job;
auto input = preprocess(job.input);
job.tensor(input);  // CPU Ort::Value，或 job.tensor(cpu, elements, height, width)
auto output = session.Run(Ort::RunOptions{nullptr}, names, &input, 1, outputs, 1);
```

将 `adapters/python` 加入 Python 模块路径，C++17 加入 `adapters/cpp` 头文件路径。两个可直接执行的完整预处理示例见 [reference.py](../examples/reference.py) 和 [candidate.cpp](../examples/candidate.cpp)。C++ 的 `Live` 为显式诊断调用，和后文可在编译期禁用的宏独立。请在诊断入口使用。一个进程对应一个样本，只建立一个 `Live` 实例。

```sh
./pixelaudit pair --images images --ref-program ./reference --cand-program ./candidate \
  --width 640 --height 640 --out audit
```

`pair` 默认仅比较模型输入，要求 RGB、NCHW、FP32，图像阶段默认按 BGR、HWC 记。宽高指定预期尺寸，工具不会代为缩放。加入 `--full` 时请在两端调用 `job.image("decoded", ...)`、`job.image("letterbox", ...)` 及 `job.geometry(...)`，可选 `job.image("resized", ...)`。Python 几何参数依次为 `[w,h]`、`[left,top,right,bottom]`。C++ 依次传六个整数，图像可用 `cv::Mat` 或行步长和有效字节数明确的 CPU 缓冲区。使用 `cv::Mat` 时须在包含 `pixelaudit.hpp` 前定义 `PIXELAUDIT_OPENCV` 并链接 OpenCV。有效但缺少必需证据时返回 2，保留现有差异。需要项目身份时另传 `--ref-producer`、`--cand-producer` 和各自的公开配置文件。未提供时使用通用标识。

双机或不同声明时在一端运行一次 `init`，向两端分发相同字节的清单和图片，分别执行下列形式的采集命令。收回两个输出目录后运行 `compare`。

```sh
./pixelaudit capture --suite spec/suite.json --images images --program ./reference \
  --producer reference.json --layout nchw --channels rgb --image-channels bgr -o py
./pixelaudit capture --suite spec/suite.json --images images --program ./candidate \
  --producer candidate.json --layout nchw --channels rgb --image-channels bgr -o cpp
```

程序路径由调用者直接指定，不能从证据包提供。需要参数时使用受信任的启动器。CLI 按原件摘要匹配图片，校验完再交给子进程。对每张图提供 `PIXELAUDIT_INPUT`、`PIXELAUDIT_OUTPUT`、`PIXELAUDIT_CASE`、`PIXELAUDIT_CHALLENGE`。输入是临时 PNG，输出是空目录。标准输入和标准输出指向空设备，错误输出继承终端，默认每张 120 秒，`--timeout` 可调。超时会清理该进程组，主动离开进程组的程序不在此保证内。

现场采集请同步使用本版 Python 和 C++ 适配器。`pixelaudit.live/2` 对每份实际写入的 NPY 和几何生成回执，包含本次随机标识、样本、成员名及覆盖完整文件的 CRC32。它用于检测误替换，正式证据仍按 SHA-256 绑定。请通过 `job.image`、`job.tensor` 和 `job.geometry` 写入，单独复制文件没有回执。没有模型输入、程序异常退出、回执不符时不提交该批。仅有既存数组时，使用下文的离线采集方式。

## 选择检查方式

- 已有两份 NPY 时先用 `./pixelaudit diff py.npy cpp.npy -o report.html`。加 `--json` 可同时取回 `pixelaudit.diff/1`。它核对物理布局、dtype、shape、有限性和未经变换的数值。不会推断原图、色序或语义值域。若有多个可能的通道轴，请传 `--layout nchw` 等明确值，或分别传 `--ref-layout` 与 `--cand-layout`。仅支持 `hwc`、`nchw` 和 `nhwc`。
- 有成对真实采集记录时，使用 `compare`。正式的 `input` 策略要求模型输入，其余三个阶段跳过判定。所有声明过的文件仍须通过格式和完整性检查。`full` 还要求解码、补边画布和实际几何，缩放快照在双方均有时才比较。
- 确认问题是否消失时，使用 `recheck`。旧报告应来自可信的只读制品。程序复核结构、状态、身份、摘要、策略、覆盖和版本，无法证明历史文件确实由某台机器签发。
- 未知原因时，再用探针增加证据。不要用模拟变换后的相似度代替原始检查。

仅当两份数组可比、有限且确有数值超差时，`diff` 会在固定原始判定后逐项检验其余五种通道排列。若存在使所有标量均满足原始容差的排列，JSON 的 `compatible_candidate_orders` 会列出所有相容项。例如 `[2,1,0]` 表示拿候选通道 2、1、0 依次对照参考 0、1、2。它无法确定真实颜色含义、哪一端有误或交换次数。只要还有一个像素超差，这个排列就不会出现在列表中。uint8 均按精确相等检验。此项仅辅助解释，`compare` 与 `recheck` 始终用原始数组判定。

## 建立套件

```sh
./pixelaudit init --images images --out spec --width 640 --height 640
```

将静态、无透明、无 eXIf 的 8 位 RGB PNG 放在同一层目录内。除 macOS 的 .DS_Store 外，遇到其他文件、子目录、链接或不合规 PNG 会拒绝初始化。生成的 `suite.json`、`full.json`、`input.json` 不含文件路径。ID 以文件 SHA-256 前缀和重复序号生成。相同内容出现多次会保留多条记录。

`capacity.json` 按每个 NPY 头 128 字节、每张目标输入 12 字节/像素、解码及画布各 3 字节/像素估算单文件和单端容量。单个输入含头超过 256 MiB，或每侧必需记录超过 16 GiB，会在发布清单前拒绝。可选缩放图按目标画布大小另列估算，接近上限时发出提醒。若只需要最终输入，添加 `--input-only` 将只生成输入策略，并按该模式核算。估算不能替代实际文件头、全套大小、磁盘和可用内存检查。

手写策略也会进行容量预检。现场采集前按随包写入器的 128 字节头计算，超限时不会启动候选程序。离线比较已有数组时，若估算只因头长超限，仍可用两端完整的合法短头文件核验实际字节数。缺失、截断或摘要不符的数组不能证明容量符合限制。单文件和单端上限不变。

两台机器应拿到同一份清单文件和相同原始字节，不要分别重新序列化。ID 与完整摘要可从清单读取。为每次采集使用新的 run ID，共享方只使用公开的组件、系统架构、版本和函数别名。不要放入环境变量、用户名、客户信息、路径、权重名或密钥。程序会限制字段与字符，无法判断一个合法的别名是否有商业敏感性。

## 采集两端

### Python

使用 Python 3.11+ 和 NumPy。把 `adapters/python` 加入项目的模块搜索路径。下例假定调用方已经有实际的解码函数、预处理函数和模型调用。只插在现有边界，采集器不重新实现这些步骤。

```python
from pixelaudit_capture import Capture

public = {
    "name": "python", "version": "1", "kind": "captured",
    "platform": "Darwin-arm64", "entry": "predict", "model_family": "detector",
    "libraries": ["numpy=2.2.6", "opencv=4.12.0"],
    "settings": ["backend=torch", "device=cpu", "layout=NCHW", "rect=false"],
}
with Capture("py", "spec/suite.json", "py-01", public) as run:
    for sample_id, original_bytes in inputs:
        with run.case(sample_id, original_bytes):
            bgr = decode(original_bytes)
            run.image("decoded", bgr)
            x = preprocess(bgr)
            run.tensor(x.detach().numpy(), layout="NCHW", channels="RGB")
            prediction = model(x)
```

按实际环境改写公开配置。示例只够 `input` 策略。若 `x` 已是 NumPy 数组，直接传给 `run.tensor(x)`。只接受 CPU 数组，禁止将设备地址当作主机地址。图像快照默认为 HWC、BGR。若确实能访问缩放和补边实参，在实际操作之后分别调用以下方法。

```python
run.image("resized", content)
run.geometry([content.shape[1], content.shape[0]], [left, top, right, bottom])
run.image("letterbox", canvas)
```

几何必须来自生效值。融合算子没有暴露数据时省略对应记录。不要按公式补造实测。Python 写入器按逻辑顺序保存负步幅视图，按样本串行使用。任何失败都会阻止提交。[最小采集示例](CAPTURE.md)演示如何在工作副本中准备记录、发现缺件并复验。

### C++17

将 `adapters/cpp/pixelaudit.hpp` 放到 include 路径。诊断构建定义 `-DPIXELAUDIT_ENABLE=1`。默认禁用宏且参数不求值。单头文件的基础接口只需要标准库，启用下列扩展时需要对应项目的头文件和库。

```cpp
#define PIXELAUDIT_OPENCV
#define PIXELAUDIT_ORT
#include "pixelaudit.hpp"

// 在实际 Mat 生命周期内同步拷贝，支持非连续 ROI。
PIXELAUDIT_CAPTURE(pixelaudit::mat(decoded_path, decoded));
PIXELAUDIT_CAPTURE(pixelaudit::mat(resized_path, content));
PIXELAUDIT_CAPTURE(pixelaudit::mat(letterbox_path, canvas));

// input 为下一行实际使用的 CPU Ort::Value。
PIXELAUDIT_CAPTURE(pixelaudit::ort(input_path, input));
auto result = session.Run(Ort::RunOptions{nullptr}, names, &input, 1, outputs, 1);
```

基础接口为 `hwc_u8(path, cpu, height, width, step_bytes, available_bytes)` 与 `nchw_f32(path, cpu, elements, height, width)`。调用方保证 CPU 内存在整个调用期间有效。输出必须为新文件，不能指向现有证据。采集失败会抛异常，调用方应在诊断边界处理并废弃该采集批次。生产构建保持宏关闭。

### 离线打包 C++ 快照

将每个样本的快照放在对应套件 ID 的子目录，文件名如下。使用采集端实际读取的原始 PNG 字节作为 `source.png`。本地存放原图需确认有相应权限。

```text
snapshots/
  <suite-case-id>/
    source.png
    decoded.npy
    resized.npy
    letterbox.npy
    geometry.json
    model_input.npy
```

除原件以外，仅放真实拿到的文件。实测几何示例如下。

```json
{"resized_wh":[640,360],"pad_ltrb":[0,140,0,140],"evidence":"observed"}
```

将 `adapters/cpp/producer.example.json` 复制为 `producer.json` 并按实际环境填写。配置和库名按键排序，不得重复。以下命令只需 NumPy，无需在部署端运行 Python。

```sh
python3 adapters/python/pack.py --suite spec/suite.json --root snapshots \
  --producer producer.json --run-id cpp-01 --out cpp \
  --layout NCHW --channels RGB --image-channels BGR
```

这个脚本面向受控的本地采集输出。源文件摘要一致只能说明所提供文件一致。对于不可信的第三方包，请直接使用 Rust 读包端验证，勿执行随包代码。源码中的 C++ 示例额外计算送入解码器的字节摘要，Python 驱动会与套件核对。

### 只有连续或带行填充的 BIN

缺少参数时停止，先向采集端确认。下面的例子为每行 6 个字节像素、步长 8 字节的两行 RGB8 图像，末行也带 2 个字节填充。步长按物理轴顺序给出，单位为字节，转换只整理端序和存储顺序。

```sh
python3 adapters/python/bin_to_npy.py frame.bin frame.npy \
  --dtype u8 --endian none --layout HWC --shape 2 2 3 --strides 8 3 1 --trailing 2
python3 adapters/python/bin_to_npy.py x.bin x.npy \
  --dtype f32 --endian little --layout NCHW --shape 1 3 640 640 \
  --strides 4915200 1638400 2560 4
```

`--offset` 和 `--trailing` 默认为 0。仅支持正步长、非重叠的常规排列。NPY 连续化以后无法从文件恢复原指针步长。

## 比较与快照复验

正式比较需要两个不同的 run ID。将同一次采集放在左右两端会返回 `CASE_SET` 和退出码 2。原件不匹配时 HTML 会列出套件和采集两侧的 SHA-256 前缀，不做像素相减。在交互终端批量比较时会显示当前样本和进度。可用 Ctrl+C 取消。若被强制终止，未提交的数据可能留在同目录下以 `.pixelaudit-` 开头的临时目录内，不能据此判定本次通过。

```sh
./pixelaudit compare --suite spec/suite.json --policy spec/input.json \
  --ref py --cand cpp --out input-01

./pixelaudit compare --suite spec/suite.json --policy spec/full.json \
  --ref py --cand cpp --out full-01

./pixelaudit recheck --previous full-01/report.json \
  --suite spec/suite.json --policy spec/full.json \
  --ref py --cand cpp-new --out full-02
```

`report.json` 和 `index.html` 记录本次判定。`recheck` 另写 `changes.json`，包含前后报告的原始字节摘要、候选环境变化及每例的 `resolved`、`persistent`、`new`、`unchanged` 或 `unverified`。重新采集后不得复用旧候选 ID。候选的生产方名称和入口应相同。旧报告不完整、覆盖变化或比较器行为版本不同会触发 `BASELINE_CHANGED`。若参考、策略或套件变了，先重建基线。

在 `full` 模式下，只有两侧都提供 `resized` 才参与该阶段比较。缺失与单侧快照都属于跳过，仍校验已有证据的完整性。由跳过变成双方参与比较，或反向变化，需要新基线。合法单侧 NHWC 不会自行触发基线变更。有实测几何时，历史形状、峰值和几何须能同时成立。上版报告不能跨比较器版本直接复验，可在新版用保存的原始记录重新比较。

自 `0.1.0-alpha.5.1` 起，参考端同一阶段在两轮都能核实时，接口、形状、非有限值和值域违规也必须一致。拼入另一份参考清单摘要但保留矛盾的历史结论会触发 `BASELINE_CHANGED`。现在无法读取参考附件时，该例只能记 `unverified`。交接脚本同步核对此约束。它不认证签发者，仍须使用可信的原始制品。

`recheck` 的 `resolved` 仅表示两次快照之间原有差异消失。离线包可被重命名，无法用它证明当前构建发生过。构建关联的历史报告必须继续用 `ci --previous`，不允许转成普通快照复验。

普通快照可以用 `ci-live-local` 这样的 ID。现场采集的 `captured` 报告保留完整的 `ci-live-` 加 56 位小写十六进制数格式。即使遗失 `build.json`，该标识也会阻止离线降级。同目录中与这份报告或候选记录匹配的构建凭据也会生效。如果标识和所有构建凭据都被篡改或移除，离线报告本身无法自证来源。请保存受信的原始目录，并在 CI 设置 `PIXELAUDIT_REQUIRE_BUILD=1`。

## 在 CI 中校验本次构建

[GitHub Actions 工作流](../.github/workflows/pixelaudit.yml)使用完整源码仓库的 `Cargo.lock`、`examples` 和 `adapters`。支持 PR 和手动运行，默认不上传制品。仅手动运行时勾选 `upload_report` 才可把已核验的无像素 ZIP 保留 7 天。预编译包附带工作流供参考，运行其构建步骤需要源码。可先在 Git 工作树内、使用首跑示例的 Python 环境执行以下命令。

```sh
./examples/ci.sh ci-trial
```

脚本生成色卡和新参考，先编译刻意颠倒通道的负对照，必须得到 `VALUE` 和退出码 1。然后编译正常 C++ 候选，启动新进程现场采集，核验构建、参考、套件、策略与报告。示例中的负对照仅用于验证检查链路。请勿把故障注入带到实际项目。

| 现场结果 | 脚本退出码 | 本机 `reports.zip` |
| --- | --- | --- |
| 负对照符合预期，当前通过且 `resolved` | 0 | 9 件。两侧各有 `report.json`、`analysis.json`、`index.html`、`build.json`，另含 `changes.json` |
| 当前程序仍有已核验的输入差异 | 1 | 默认跳过。运行前设置 `PIXELAUDIT_KEEP_FAILURE_REPORT=1`，只保留两侧的 `report.json`、`build.json` 和一份 `changes.json` |
| 当前比较返回 1，但归档核验失败 | 1 | 拒绝归档，当前结论标记为 `UNVERIFIED` |
| 负对照失效、构建失败、关键证据缺失或通过记录无法核验 | 2 | 无可信归档 |

示例成功创建输出目录后，在标准输出和 `ci-trial/summary.json` 记录 `negative_control`、`current`、各自的原始返回码及归档状态。Actions 步骤摘要也分开显示两次检查。运行前就被拒绝的调用只输出简短错误。日志不转发受测子进程的原始输出。完整本地目录含原图、捕获值和程序，切勿直接上传。可选归档仍包含样本标识、报告数值和构建摘要。

`tested_revision` 是受测程序的源提交。解压的预编译包或源码 ZIP 没有 Git 元数据，请用 `GITHUB_SHA` 提供该包对应的完整源提交。在 Git 检出中，显式传入值必须与 HEAD 一致。提交号不会自动涵盖未提交改动。`tool_sha256` 是执行检查的工具摘要，源码树默认记录 `target/release/pixelaudit`。如指定 `PIXELAUDIT_BIN`，请直接指向可信二进制，传入脚本时只能证明脚本自身的字节。受测候选程序的摘要另见 `build.json` 的 `capture.identity.program_sha256`。实际项目应从受信构建步骤提供程序和摘要，冻结参考和策略，保留实际退出码。

```sh
export PIXELAUDIT_REQUIRE_BUILD=1
./pixelaudit ci --suite spec/suite.json --policy spec/input.json \
  --images images --ref reference --program ./candidate --program-sha256 "$PROGRAM_SHA256" \
  --revision "$GITHUB_SHA" --job-id "$GITHUB_RUN_ID.$GITHUB_RUN_ATTEMPT.current" \
  --producer candidate.json --out checked --json > checked.stdout.json
```

上例在 Actions 环境中使用。首次建立正式基线时保留 `checked/report.json` 和同目录 `build.json`。下次换用新任务 ID 和输出目录，增加 `--previous checked/report.json`。若一并提供旧的 `changes.json`，它也必须匹配历史构建。`--no-html` 可省略 HTML。`--json` 的 stdout 只含正式报告，shell 必须传播进程码。`PIXELAUDIT_REQUIRE_BUILD=1` 将阻止普通比较或快照复验代替 CI。工具不会在判定超差时自动重试、改阈值或使用缓存候选。

`ci` 不接受 `--cand`。每次核验可执行文件的摘要，直接启动该文件，临时保存本次采集，完成后清理候选数组。`build.json` 记录 Git 提交、任务、程序、原件、输入摘要、每例独立挑战值和候选记录摘要。历史复验还绑定上一份构建与本次变化记录。即使输出张量与上次完全一样，只要确实来自新的现场采集，也能合法通过。GitHub Actions 下会校验环境的提交、运行编号与尝试次数。

**信任边界**　这些措施可发现误用旧快照、误换程序或混用报告。仍需信任构建任务、预期摘要、执行程序和历史制品。它不提供远程证明，不能判断恶意程序是否故意重读缓存，也不会自动验证启动器依赖的解释器、共享库或权重。请单独锁定这些依赖及构建来源。对外分享前检查样本 ID、组件名、提交与摘要。

## 解释数据

- uint8 精确比较。FP32 提升至 f64，以 `abs(c-r) <= atol + rtol * abs(r)` 为准，等号通过。正式策略的两种容差都在 [0,1] 内。`init` 生成的策略默认 `atol=1e-6`、`rtol=0`。不应为了得到绿色报告调整既有策略。
- 每个像素的三个通道按逻辑或计数。最大差并列时按 y、x、c 顺序取第一项，记录位置按 [x,y,c] 写出。无差异的位置为空。存在 NaN 或无穷值时数值统计为空。
- 先核对原始物理形状，再做逐点比较。两侧都违反通道、布局、值域或目标尺寸也会失败。不同原件不做相减。仅依据实际几何比较补边，像素完全相同也可能因两侧实测边距不同而违反几何约定。

### 统计与空间分析

未核原件时 `report.json` 保持格式 1，要求核验时用格式 2 并记录 `originals`。正式快照 `compare` 和 `recheck` 同次生成 `review.json`，覆盖正常样本和全部异常，关闭 HTML 也保留。`compare`、`recheck`、`ci` 和演示中的每份正式报告均另写 `analysis.json`，即使传入 `--no-html` 也保留它。它的 `format` 为 `pixelaudit.analysis/1`，`report_sha256` 按报告原始字节计算。`pair` 的两份文件位于 `report/` 下。`diff --json` 直接在 `analysis` 中返回单对数组的空间统计。

| 汇总字段 | 按样本计算 |
|---|---|
| `total` | 总样本数 |
| `passed` | 状态为 PASS |
| `incomplete` | 状态为 INCOMPLETE |
| `confirmed_diff` | 有至少一个已确认违规的阶段，含同时缺证据的样本 |
| `input_diff` | 模型输入处有已确认违规，包含值、ABI、形状、非有限和范围问题 |
| `incomplete_with_diff` | 既是 INCOMPLETE，又有已确认差异 |

HTML 中的计数可点击筛选。输入违规包含在已确认差异中。只把 RGB 声明换成 BGR 时，超差标量可为 0，仍须因输入约定违规拦截。同一批 13 个缺项样本可以有 6 个已确认输入异常。不能把这些数字直接相加。某端原件错配时不会对两端相减，另一端可独立核实的越界、非有限等事实仍能计入。状态与退出码保持证据不足优先。

在 `cases[样本 ID][阶段名]` 读取以下字段。缺失、未比较或非有限的数组没有该阶段的空间统计，快速检查相应返回 `null`。数值相同的可比数组会给出零误差。当数组索引累计接近 4 MiB 时，新增的完整记录可改存为 `profiles/*.json`，索引保留相对路径 `file` 与 `sha256`。转移报告时保留整个目录。

| 字段 | 计算方法 |
|---|---|
| `row_mae[y]`、`column_mae[x]` | 该行或列全部位置、三个通道的绝对误差平均值，包含零和容差内的值 |
| `p999_abs` | 全部 N 个标量绝对差升序排列，取从 1 起第 `ceil(0.999 × N)` 个，不插值 |
| `region_count` | 任一通道严格超差即标记该像素，统计八邻域连通区域总数 |
| `regions` | 最多 8 个区域，按超差通道峰值降序、超差像素数降序，再按峰值位置 y、x、c 升序 |
| `bbox_xyxy` | `[x0,y0,x1,y1]`，左上含、右下不含，宽 `x1-x0`、高 `y1-y0` |
| `different_pixels`、`different_elements`、`max_abs`、`max_at_xyc` | 该区域超差像素和标量个数、仅限超差通道的最大绝对差和坐标 |

全局最大绝对误差按所有通道计算。使用相对容差时，绝对值最大的偏差可能仍在容差内，因此区域峰值可能与全局峰值不同。小面积异常也可能让 P99.9 为 0，应结合最大差和区域数判断。以上分析只提供定位证据，不改变正式判定。

### 像素预览

默认 HTML 不嵌入整图或关键点像素，开启补边试算仍可能记录实测边带色值。可比较的异常阶段会显示行列误差分布和区域，图表最多 96 格，每格保留峰值。完整策略下，可在缩放、补边和模型输入面板核对两侧的缩放宽高以及左、上、右、下边距。留意记录的来源。两侧声明色序不同时，按相同物理通道编号相减。例如参考 RGB 与候选 BGR 的通道 0 表示候选 B 减参考 R。报告不重排数据。用下面的形式显式开启本地像素预览。

```sh
./pixelaudit compare --suite spec/suite.json --policy spec/full.json \
  --ref py --cand cpp -o inspect --preview local --preview-budget-mib 4
```

- 批量报告优先为异常模型输入分配完整预览，然后考虑其他异常阶段。完整预览默认预算为 4 MiB，按压缩后的 Base64 和调色表预计字节计，不含页面、报告和关键点。`--preview-case ID` 只为指定样本嵌入像素，默认 12 MiB。`--preview-budget-mib` 接受 1 到 48。任一对数组的原始数据之和还须不超过 48 MiB。预算和筛选均不会改变整批判定。
- 只要有一对可比的有限原值，在所选范围内即使整图放不下，仍为异常阶段保留首次超差、全局峰值和已列区域峰值的实际通道读数。同一像素的不同通道分别保留。形状不一致时仅列两端尺寸，缺失数据不会用 0 补出。
- 热图每个显示格记录对应的原始最大差位置。点击显示格读取该位置，方向键移动到相邻原始坐标。可以跳转到首差、最大差和局部峰值。带符号差为候选减参考，显示截断不改变判定。快速检查中，超出 [0,1] 的浮点原图仅在显示时使用两端共享的极值范围，常数图显示为中灰。正式比较仍按策略检查。极窄图的短边会放大以便点击。
- 使用支持本地 JavaScript 和 `DecompressionStream` 的现代浏览器。下载的 JSON 与相应原始报告字节相同。即使没有像素，图表、摘要与样本标识仍可能敏感。仅向获准的接收者提供报告。

## 探针

先固定 640 方形、居中等比、无自动矩形缩小、无裁剪。测量真实内容高度，不能填入补边后的高度。

```sh
./pixelaudit probe rounding -o first.png
./pixelaudit probe rounding 360 -o second.png
./pixelaudit probe rounding 360 359
```

第一次若得到 360，工具追加 1280×719。第二次实测若为 359，在四种列出的候选中只剩正数截断。第一次若为 361，改用 `probe rounding 361 -o other.png` 生成 1600×901。探针只能筛选与观测相容的行为。

`probe color -o chart.png` 生成 640 方形 16 色块。保持恒等几何，使用 `probe color --input recorded.npy --reference RGB --json` 比较六个有效排列。12 块拟合各输出通道的斜率与截距，4 块留出复核，每块检验中心及周围四个点。`--tolerance` 默认为 0.00001，以观测值为单位。缺少参照时只描述行为，多解时保留全部候选。探针运行成功返回 0，包括无相容候选。它不自动识别内容边缘、推断插值库或判断模型精度。

## 支持边界

每套 1 至 1,000 个样本，边长最多 8,192，单个 NPY 含头至多 256 MiB，每侧累计至多 16 GiB，JSON 至多 8 MiB。按阶段处理一对数组，不预加载整套。接近单数组上限的输入会需要相应内存。正式输入限制为单图 CPU FP32 RGB NCHW，图像阶段要求 uint8 BGR HWC。物理上支持 NHWC 以便报告布局违规。NPY 仅接受 v1.0、C 顺序、`|u1` 或 `<f4`。FP16、布尔、对象、Fortran、灰度、RGBA、JPEG、EXIF、设备地址和多输入不在首版范围。
