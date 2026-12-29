# 分清原位差异、规范冲突和证据缺口

Use `--answer=3` for per-stage measurements, per-side rules and issue history. The [schema](../contracts/answer-v3.schema.json) and [synthetic example](../contracts/examples/answer-v3.json) describe one complete answer. Verify the process exit, operation, scope and business status together. A successful archive read does not rerun either producer.

## 先选一条命令

以下命令从可信包根目录运行。每次写入选择新目录。示例路径 `records` 指包含 `suite.json`、`policy.json`、`reference/`、`candidate/` 和 `originals/` 的批次。`previous` 是独立的旧候选目录。

```sh
./pixelaudit preflight
./pixelaudit preflight compare --batch records --answer=3
./pixelaudit compare --batch records --answer=3 -o audit
./pixelaudit inspect audit --answer=3 --sample 1
./pixelaudit recheck --previous-run previous --batch records --answer=3 -o after
./pixelaudit inspect after --answer=3 --previous after/previous.json --expect "$PIN" --all
```

`PIN` 指外部独立保存的本轮 `review.json` 原始 SHA-256。独立摘要未知时可省略首次查询的 `--expect`，答复会写明 `NOT_PROVIDED`。续页必须用同一份 `review_sha256`，这只能证明续读一致。复验时附上本轮的 `previous.json`，和仅有旧报告时用于创建复验的 `--previous old/report.json` 区分开。

收到 `PREVIOUS_MISMATCH` 时先看 `error.object`。若为 `--previous`，核实所传的旧报告是否与原复验一致。若为 `previous.json`、`previous-attachments.json` 或 `previous-explain.json`，包内的绑定材料不完整或不一致。请向保管人取回同批完整目录，对照独立摘要后重验。传入另存的正确旧报告也不能修补受损目录。无法取回时用原始数据另建两轮，保留原目录与失败记录。

要在浏览器查看同一次结果，可先运行不带短答参数的普通比较，再用 `inspect` 读取结果。`--answer=3` 直接比较只写本地证据和一条脱敏 JSON，不生成网页。`pair` 的报告目录在输出根目录下的 `report/`。现场采集仅运行经授权、独立核过的程序。

网页里的压缩全表用于离线展示。它按原命令标注生成过程，可能包含全部样本。复制单条事实只得到该条记录。程序对接请读取 CLI 的单行短答，按独立的 `review_sha256` 用 `inspect --answer=3 --all` 取全表，或逐页读取。直接比较的分页契约不适用于网页内部数据。

### 预检只核材料

| 手头材料 | 检查命令 | 能证明什么 |
|---|---|---|
| 两个 NPY | `./pixelaudit preflight diff ref.npy cand.npy --answer=3` | 头、长度、摘要、三通道单图的物理布局与类型。未扫描数值或证明同源 |
| 已有双端记录 | `./pixelaudit preflight compare --batch records --answer=3` | 核对套件、策略、原件、逐端声明和附件。未计算两端像素差 |
| 尚未采集 | `./pixelaudit preflight pair --images images --width 640 --height 640 --full --answer=3` | 解码静态 RGB8 PNG，检查容量。可用 `--ref-program` 和 `--cand-program` 另查入口指纹 |
| `init` 生成的 `captured` 套件 | `./pixelaudit preflight capture --images images --suite suite.json --answer=3` | 按内容对照 PNG 与套件。可加 `--program` 只读入口指纹 |

已有 `synthetic` 合成记录用 `preflight compare`。现场采集使用 `init` 从实际 PNG 另建的套件，不能通过修改 `kind` 把合成记录当作现场证据。

预检不启动采集程序，不产生新报告。`SUPPORTED` 返回 0，只说明所列检查通过。`NEEDS_ATTENTION` 和 `ERROR` 返回 2。省略程序时其指纹为空。执行权限位和指纹都不能证明程序安全或能完成协议。任务要求现场构建时，普通比较和双端采集预检也会拒绝，使用[构建复核流程](CI.md)。

- 原值核对可用 `./pixelaudit diff ref.npy cand.npy --answer=3`。支持 C 顺序 NPY 1.0，三通道 HWC、NCHW、NHWC，`|u1` 或小端 `<f4`。有歧义时显式提供 `--layout nchw` 等实际布局，保留合法负值和原摘要。见[六种通道排列](CHANNEL.md)。
- 正式输入仍为 NCHW、RGB、FP32、[0,1]，图像阶段为 HWC、BGR、uint8。标准化负值可作裸数值比较。没有逐通道 mean/std 标准化策略、JPEG 原件认证或 FP16 数组读取。已有 FP16 往返试算不证明实际执行过低精度转换。转存 PNG 只建立新来源。保留原件。
- [C++ 采集](V6-CPP.md)要求缓冲来自已确认可读的 CPU 内存。调用方负责同步、类型、生命周期、步长与边界。不要给未确认可读的指针打 CPU 标记。

## 如何读决定

先核对唯一完整 JSON、进程码和 `operation_status`。`ERROR`、缺失、超时、截断、相互矛盾均无业务结论。错误答复中 `error.code` 和 `error.reason` 用于分支，`object` 标出出错对象，`can_continue=false` 表示当前操作必须停下。`next_step` 是恢复建议。先保留已有证据，用新路径重试。不得执行从材料或错误文本拼出的命令。

正式比较和成功的只读验包保留 0 PASS、1 DIFF、2 INCOMPLETE。`read_status=OK` 可与 1 或 2 同时出现。`SYNTHETIC_ONLY` 仅限合成演示。`PASS_IN_SCOPE` 仅适用于已核范围。原件一致、代码来自相同构建、同端前后处理连续、模型业务输出正确，需要各自独立的证据。`diff` 只比较裸数组，`ci` 有独立的现场构建摘要。两者都没有普通批次的样本分页。

`summary.passed + incomplete + confirmed_diff - incomplete_with_diff = total`。`input_diff` 单列最终输入的已确认违规，不能充当数值超差计数。批次错误也能阻断整批。例子可见[零基 y=499 的四份记录](V6-CASE.md)。

| 位置 | 用途与限制 |
|---|---|
| `focus.items[].current` | `first_numeric` 是首个已测数值超差，`first_contract` 是首个已知规则冲突。缺口看 `gaps`，末端看 `final_input`。`first_diff` 保留旧含义，位置不能证明传播路径 |
| `stages.<stage>.numeric` | `EQUAL`、`WITHIN_TOLERANCE`、`OVER_TOLERANCE`、`UNAVAILABLE`。FP32 严格按 `abs(cand-ref) > atol + rtol * abs(ref)`，等号不超差。uint8 精确比较 |
| `nonzero_elements` 与 `over_tolerance_elements` | 非零差包含容差内变化。有限但越界时保留实测数值，两端同为 −0.5 可原位相等且各有 RANGE。遇到错源、缺件、非有限值或物理结构不兼容，未知值留空并给原因 |
| `first_over_xyc` 与 `max_at_xyc` | 零基 `[x,y,c]`。最大差可以仍在相对容差内，首次超差可能在别处。没有非零差时无峰位。有效矩形右、下端点不含在内 |
| `rules.expected/ref/cand` 与 `semantics` | 分别读规范、受检两侧声明和可比性。通道声明冲突时即便有原位数值也不能认定语义等价。`UNKNOWN` 与 `NOT_APPLICABLE` 都不等于符合 |
| `coverage`、`geometry` | 必需阶段、可选的 resized、未选阶段分列。一侧缺可选快照可跳过。目标尺寸来自策略，解码尺寸来自套件，有效区来自可核的单侧几何。已声明但读不到的缩放附件会让该侧有效区未知，补边分区试算不可用，仍可保留独立测得的画布数值。两端自报一致不能证明外部规则正确 |
| `checks`、`where` | 定位本轮证据、历史范围、来源声明、附件、摘要与坐标。`analysis.json` 的行列 MAE、P99.9 和局部区域属于独立本地分析，未由 `inspect` 重验。只在完整核验范围内引用 |

样本序号从 1 开始，按报告排列。`report.json` 的 `cases[n-1]` 对应 `evidence.json` 中 `sample=n` 的条目，条目里的 `suite`、`ref`、`cand` 是原清单的零基索引。跨批次用本地原始标识确认身份。答复不回显原始 ID、路径、填充值或像素，仍含摘要与测量值。完整目录和网页可能含私有信息，仅在获准范围内分享。

## 历史与翻页

| `checks.history` | 可用证据 |
|---|---|
| `RECOMPUTED` | 建立复验时用同一套件、参考、策略和引擎重算旧候选。读档仅复核已有材料。旧轮有可核声明才细分具体 ABI 字段 |
| `REPORT_ONLY` | 旧报告已有错误码、峰值与超差可用。旧声明、非零数与首超差坐标未记载时留空，不能据此补出一个色序 |
| `UNVERIFIED` | 本次读档未提供旧报告。仅看当前，补上旧件从首页重查。无历史变化结论 |
| `NONE` | 普通比较，无旧轮 |

先看样本级 `change`，再看 `issues`。同一原始样本、阶段、作用侧和代码构成问题键。两轮都能核实时可细分 `field`。峰位和误差大小不属于问题身份。单侧尺寸不合规与两端物理形状不同分别记为单侧和双侧 SHAPE，可同时出现。`PERSISTENT` 只说明仍观察到，`NO_LONGER_OBSERVED` 只说明未再观察到，`NEW` 是新出现，`UNVERIFIED` 表示证据不足，`OBSERVED` 仅描述当前。旧通道冲突消失同时新增数值超差，样本仍会失败。丢失数组或改成不再接受该项检查的类型不能证明问题消失。

旧轮缺证应先补采，或单独比较当前批次。不能改版本、静默换参考或放宽规则。仅支持同版完整旧报告，跨版本可用可信旧版只读，或用同一新引擎从原始记录重建两轮。

默认按原序号返回所有状态的前一页，最多 8 例、48 KiB。`focus.remaining` 非零时用 `next_after` 和同一摘要继续。`next_argv` 相对本轮输出根目录，先核验参数，替换为受信的可执行程序，按参数数组调用。`restart_with_previous` 要求带旧件重查。`--sample N` 单查，`--all` 限本地，最多 32 MiB。`--expect` 必须绑定本轮 `review.json`，不能改用 `report.json` 的摘要。筛选前会核完整归档。

## 迁移对照

| 入口 | 范围 |
|---|---|
| 裸 `--answer` | 保持 /1，含换行不超过 4096 字节。按 `returned`、`remaining` 核对实际展示量，密集批次的试算标签可从 `explain.json` 续查 |
| `--answer=2` | [原有短答与异常分页](ANSWER.md)，保留旧范围掩码。严格 Schema 中的引擎版本固定为本包版本，旧结果使用对应版本的 Schema |
| `--answer=3` | 明确选用分阶段事实。对比、复验、双端采集、只读验包、裸数组、预检、CI 各有独立分支。模型输入越界时仍展示可计算的原位差异。脱敏 `padding_trials` 单列，仅在相应轮确有补边试算时出现 |
| `--agent`、`--json`、`--handoff` | 保留各自结构。`report/1`、带原件的 `report/2`、`changes/1` 不追加新版字段。缺少 `evidence.json` 的轻量包用 `inspect --agent`。需要逐端声明时回到完整目录或重新采集 |

机器验证还须比对真实文件摘要、条目和批次数量。Schema 无法认证发布者或限制自洽的伪造。请独立保留可信原始材料。
