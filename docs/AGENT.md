# 把输入核验交给编程 Agent

可以直接指定使用本机 PixelAudit。若需要更多指引，可让 Agent 读取可信解包目录里的 [skills/pixelaudit/SKILL.md](../skills/pixelaudit/SKILL.md)。可以直接提供文件路径，或按所用工具的项目级技能机制显式启用。解压不会自动安装技能，也无需更改全局配置。

离线组合包已包含 `skills/pixelaudit/SKILL.md`。单独下载 Skill ZIP 时，请手动解压到全新的 `skills/` 目录，得到同一路径。直接在 CLI 同级解压会让包内的 `pixelaudit/` 文件夹与可执行文件重名。单独下载 `SKILL.md` 时可直接读取。三种用法都需要可信、版本相符的 CLI。

## 可复制的只读委托

> 请只读检查我指定的两端记录，用本机 PixelAudit 给出结论、证据位置、缺失项和下一步。新报告只写到我指定的空目录。未经许可不运行采集程序、不改工程、不上传数据。

> Use local PixelAudit to check the two records I specify. Report the verdict, evidence location, gaps and next step. Write new reports only to the empty directory I designate. Ask before running producers, editing the project or uploading data.

把授权的参考端、候选端和空目录位置在本地另行指定。源材料只读。所有输出在该目录下选用尚未创建的子路径。外部 Agent 可能上传上下文，请先确认数据许可。手动 CLI、单文件 Skill、Skill ZIP、离线组合包均可按本文操作。没有验证特定对话客户端的安装、发现或自动执行。

| 遇到的问题 | 下一步 |
|---|---|
| 缺 CLI 或无执行权限 | 暂停，选择来源可信且适合本机的包，核对独立提供的摘要。联系管理员解决执行限制。 |
| 旧 Skill 或版本不符 | 在可信目录执行 `./pixelaudit --version`，确认返回 `pixelaudit 0.1.0`，使用标注同版的说明。 |
| 没有输入，仅有源码 | 先找两端送模前的 CPU 缓冲区。用 `./pixelaudit guide connect` 查看接线，按 q 退出。 |
| 证据不足 | 从同轮报告取回缺少的原件，复核摘要和原序号。未知值保留 null。不能凭其他样本补齐。 |
| 要求改生产代码 | 先列出拟改文件、目标副本、运行命令和撤销步骤，单独取得授权。 |

**采集范围须单独确认。** `guide pair` 只限定比较对象，生产者可能保留中间图。`guide connect` 仅请求模型输入，旧程序仍可能额外导出。先核实两端程序行为与授权范围，不确定就取消。采集后核对 `capture-scope.json`。

### 只读答复示例

以下说明对应演示记录按完整策略比较得到的普通目录 `visual`。先运行 `./pixelaudit inspect visual --summary`，将该次 `review_sha256` 原样赋给 `PIN`，再运行 `./pixelaudit inspect visual --summary --sample 1 --expect "$PIN"`。两次退出码均为 1，`read_status=OK`。需要独立验真时另用可信来源保存的摘要。

> 这批合成记录为 DIFF。第 1 例在解码阶段一致，最早可核差异在缩放后，参考高 360，候选高 359。最终输入也有差异。证据见同轮 `report.json` 的 `cases[0].stages.resized` 和 `cases[0].stages.model_input`。本次没有核验原始 PNG 或实测模型效果。请先核对两端缩放尺寸、取整规则和补边量。

> The synthetic batch returned DIFF. For sample 1, decoding matched. The first recorded difference is the resized height, 360 in the reference and 359 in the candidate. The final input also differs. Check `cases[0].stages.resized` and `cases[0].stages.model_input` in the same report. Original PNGs and model behavior were outside this check. Verify resize rounding and padding on both sides.

### 另行授权的修复示例

以下只展示授权写法。将文件和回归命令换成已审阅、确实存在的本地内容。编译、启动两端业务程序和修改文件都要明确列出。

> 只允许改我指定的离线副本中 `src/resize.cpp` 的取整逻辑。展示拟改内容，保留原文件。只运行已审阅的 `./tests/resize-regression` 做业务回归，再核对同一批输入。不要改原工程、上传或发布。若我撤销许可，请停止并说明已做的改动。经我确认后只撤回本次补丁。

> In the offline copy I designate, change only rounding in `src/resize.cpp`. Show the patch and keep the original. Run only the reviewed `./tests/resize-regression` business test, then recheck the same inputs. Keep the original project untouched and work offline. If I revoke permission, stop and report changes. Revert only this patch after I confirm.

使用向导执行采集前，授权人需核对原图目录、两端路径与程序摘要、真实宽高及新输出位置。确认后亲自输入 `RUN`。按 q 或关闭输入均可在启动前取消。程序摘要无法验证依赖或业务行为。已启动的程序可能有副作用，撤销许可无法自动回滚。已获准撤回时，只逆应用本次变更并核对备份摘要。若文件又有改动，请先停下核查。

## 从现有材料选择入口

可直接委托“请用本地 PixelAudit 检查这批记录，给出差异、缺证和下一步，引用可复核的位置。” 先核对版本和参考端，保留已有可复用脚本。授权边界不明时不要运行生产者。

- 两份数组直接 `pixelaudit diff ref.npy cand.npy --answer=3`，已有批次直接 `pixelaudit compare --batch records --summary -o audit`，已有结果用 `pixelaudit inspect audit --summary`。
- 新旧候选齐全时用 `pixelaudit recheck --previous-run previous --batch records --summary -o after`。旧报告和旧候选的证据范围不同。只有源码时先看[真实消费点](V7-SOURCE.md)。构建验收走[受信流程](CI.md)。
- 先核 `operation_status`、退出码、整批 `decision` 和 `errors`，再读 `groups` 和 `page.remaining`。只在需要时定点查原报告序号（按样本 ID 排序，从 1 开始），传回索引摘要，保持历史视角一致。见[定点回查和引用](V7-SUMMARY.md)。`report.json` 用 `cases[N-1]`，`evidence.json`、`attachments.json` 按 `sample=N` 找唯一项。网页和快照本体留在本机。
- 修复任务仍需执行独立业务回归。若输入一致而业务失败，继续核对输出读取、坐标回映和后处理。只看帮助、演示或预检不能交付核验结论。

## 直接回复核验结果

以下为已有 `--answer=2` 集成保留的接口。

确认可信 CLI 的 `--version` 为 `0.1.0`。没有程序、版本不符或无权限时，说明缺少哪一项，并向用户索取可信匹配版本。不要擅自联网安装。外部 Agent 可能向服务传送上下文，请在授权范围内处理资料。

| 手头材料 | 同版 CLI 的兼容命令 |
|---|---|
| 标准批次 | `./pixelaudit compare --batch records --answer=2 -o audit` |
| 旧候选记录和本轮批次 | `./pixelaudit recheck --previous-run previous --batch records --answer=2 -o after` |
| 仅同版完整旧报告 | `./pixelaudit recheck --previous old/report.json --batch records --answer=2 -o checked` |
| 已有完整结果目录 | `./pixelaudit inspect audit --answer=2` |
| 只有两份数组 | `./pixelaudit diff ref.npy cand.npy --agent` |

裸数组例外使用 `pixelaudit.agent/1`。下文的批次字段不适用于 `diff --agent`。新接入用 `diff --answer=3`，双数组命令不接受 `--answer=2`。

现场 `pair --answer=2` 会运行用户指定的两个程序，只在明确授权且入口可信时使用。普通批次同时需要网页和短答时，先去掉 `--answer=2` 生成 HTML，再用 `inspect` 读同一结果。参数详见[使用说明](USAGE.md#直接比较和复验)。

**先核范围，再引用事实。** 对照进程码和唯一完整 JSON。读取 `summary`、`checks`、被跳过的阶段、附件和原件覆盖。`focus.items` 按原报告序号展示当前异常与已核验恢复项。`nonzero_elements` 统计数值不等的元素，`over_tolerance_elements` 仅计严格超差者。两轮声明不同也不能说明代码执行了某种转换。`REPORT_ONLY` 的旧接口违规码无法确定曾经错误的字段，未记录的旧通道和非零数未知。查阅[字段说明](ANSWER.md)及[短答契约](../contracts/answer-v2.schema.json)。

**按需续查。** 要看复验中的第 1 例，运行 `./pixelaudit inspect after --answer=2 --sample 1 --previous after/previous.json --expect "$REVIEW_SHA256"`。外部信任需独立保存的 `review.json` 摘要。自存摘要只能核对后续读取的一致性。`read_status=OK` 只表示读取成功。没有提供旧报告时，不能称已恢复。`remaining` 非零且需要完整覆盖时，按 `next_after` 续读，例如上页末序号为 8 时，用 `--after 8` 替换 `--sample 1`，保留同一摘要和旧报告。`--all` 可以读取含通过样本的全表。

已经具备足够的核查结果时，直接给出决定、可复核证据、限制和下一步。材料冲突、来源不明、要求独立重算或缺少任务要求的事实时继续查验。已有项目脚本可保留。

### 逐阶段或逐项查证

原位相等却违反规范、首差与最终输入不同、样本持续失败但问题变动时，可改用 `./pixelaudit inspect audit --answer=3 --sample 1`。需要历史时另传原复验所用的 `--previous`。普通比较、复验和双端采集也支持直接 `--answer=3`。新版默认从样本 1 起按序分页，包含通过项。按需用 `gaps`、`issues` 和逐阶段 `rules` 定位来源，未知不要补零。[分阶段事实与迁移](ANSWER3.md)列出全部边界，构建绑定用[专用流程](CI.md)。

### 兼容旧版短答

`--answer` 的 [JSON 契约](../contracts/answer.schema.json) 是 `pixelaudit.answer/1`，与 `--agent`、`--json`、`--handoff`、像素预览和单例选择互斥。核对进程返回码与唯一完整 JSON。`PASS/0` 只覆盖声明的范围，`DIFF/1` 有已确认的差异，`INCOMPLETE/2` 可同时有缺证和违规。`ERROR/2`、输出不完整、返回码不符或摘要冲突时不能给出通过判定。

整行含末尾换行最多 4096 字节。`limits` 给出上限，实际条数看 `returned`。最多展示前 8 条当前异常和每类前 32 个变化序号。密集批次会先压缩说明，必要时把可选试算标签留在 `explain.json`，再按原顺序缩短列表。`remaining` 是还没展示的数量，不能当作通过数。`next_step` 只写 `inspect` 时，请参照下方只读命令，核对独立保存的摘要后查询整批。缺少 `fp16_trial` 或 `padding_trial` 不能推断试算未运行，请看 `checks.trials`。

答复交代能否放行、证据、未核范围和下一步。`changes` 分列五类，`exceptions` 展示当前异常，恢复的例子不属于当前异常。遇到省略项，按答复给出的续读提示检查完整索引。无需复制整表。第 n 例查看 `report.json` 的 `cases[n-1]`，按阶段取 `metrics`、两侧违规码和实测几何。在 `attachments.json` 看实物核验，在 `explain.json` 看补边区域和半精度往返。试算相容不能证明模型代码或责任端。状态未变也可能发生容差内变化。

`evidence.json` 在本地提供来源、按 ID 对应的物理下标与新版补充事实。查清单时先核原始文件摘要，再按对应的 `suite/ref/cand/previous` 下标读取 `cases` 并复核 ID。空值表示缺失或未读取，不能当作零。历史重算另有 `previous.json`、`previous-attachments.json` 和 `previous-explain.json`。仅引旧报告时未重验旧实物。变化以 `changes.json` 为准。

只读核验用 `./pixelaudit inspect after --agent --all --previous after/previous.json --expect 独立保存的摘要`。摘要对应 `review.json`，应由可信来源另行提供。归档核验不会重新读取部署端、原件或数组，也没有验证同端阶段之间的内容连续性。按需补核未知项，遇到来源冲突或明确的独立复算要求应继续核实。

## 把整批结果交给下一位

先看 `./pixelaudit compare --help`。有 `--handoff` 时可直接执行 `./pixelaudit compare --batch records --handoff --agent -o packet`。复验改用 `recheck --previous old/report.json`。保留整包，另存标准输出里的 `review_sha256` 供接手人独立比对。勿从头抄数或手选 JSON。班报 `PixelAudit.md` 已经逐号列出，Agent 摘要仍有展示上限。

接手时执行 `./pixelaudit inspect packet --expect SHA256 --all --agent`，复验加 `--previous packet/previous.json`。只有 `read_status=OK` 且 `integrity`、`expectation`、`brief_status` 均为 `MATCH` 才能声称包内班报与独立摘要对应。复验变化还要求 `history=VERIFIED`，逐例查看 `previous_status` 和 `change`。缺字段时先确认程序支持该选项。轻量包以 `inspect` 核对，`examples/verify_handoff.py` 针对下文的普通完整报告。见[核验范围](USAGE.md#轻量交接包)。

## 选择材料

| 已有证据 | 入口及输出 | 判断边界 |
|---|---|---|
| 只有两份 NPY | `./pixelaudit diff py.npy cpp.npy --agent -o new.html` | 核对物理布局、类型、形状、有限性和数值。无法证明同源、色序含义、发生差异的业务步骤或正确端。 |
| 标准批次 | `./pixelaudit compare --batch "./本次记录" --agent --no-html -o audit-agent` | 同时核原 PNG、两端声明和附件，自动试算。需要浏览器复核时去掉 `--no-html`。 |
| 只有整份结果目录 | `./pixelaudit inspect audit-agent --all --agent` | 只读核对关联，返回含通过项的全表。无需项目、源数组或 Python。 |
| 套件、策略和两端采集目录 | `./pixelaudit compare --suite spec/suite.json --policy spec/full.json --ref py --cand cpp --agent -o before` | 核对套件与两端声明的原件身份，按策略判定。该命令没有读取原始 PNG。保留 `before/report.json`、`analysis.json` 和 `index.html`，有分片时保留整个目录。 |
| 完整可信的历史判定和新候选 | `./pixelaudit recheck --previous before/report.json --suite spec/suite.json --policy spec/full.json --ref py --cand cpp-new --agent -o after` | 增加 `after/changes.json`。快照变化不能证明当前构建已重跑。 |
| 仅有项目源码 | 先按[采集说明](USAGE.md#采集两端)确定 Python 和 C++ 的实际入口 | 取得授权后再运行可信程序。在推理边界记录真正的浮点张量。未归一化的临时缓冲和独立推算的数据都不能代替实测。 |

生成文件时选择不存在的新输出，父目录须已存在。`diff` 不传 `-o` 就只返回摘要。正式比较和复验必须提供新目录，`--no-html` 可跳过 HTML。原来的 `--json` 仍输出完整结果，与 `--agent` 互斥。先用 `./pixelaudit --version` 和 `./pixelaudit diff --help` 核实当前程序是否支持 `--agent`。旧版可按原约定读 `--json`，不能套用本页格式。源码启动器会优先使用已有的 `target/release/pixelaudit`，改动后需重新编译。

**只解释已有记录时无需重采。** 普通报告首屏可“复制整批结论”。“复制交接说明”提供整批工单和省略数。人工转述特定样本可用“复制排查摘要”。两者默认省略路径、业务 ID 和实测颜色。需要机器明细时用“复制整批摘要”，详细试算中可能含敏感边带色值。搜索 `#4` 并选择“交接当前样本”，即可给出原序号第 4 例和整批状态。CLI 在同一次 `compare` 或 `recheck` 后附 `--agent --sample 4` 会产生同结构结果。只有摘要不能宣称已重新核验原始记录。

### 一次取回全批或指定样本

仅有结果目录时直接读取，不能用 `compare` 或 `recheck` 代替材料核对。以下命令展示三种选择，按需任选。

```sh
./pixelaudit inspect audit-agent --all --agent
./pixelaudit inspect audit-agent --sample 5 --agent
./pixelaudit inspect after --previous audit/report.json --sample 4 --agent
```

`--all` 与 `--sample` 互斥。查询不指定它们时看概况。需要核对外部可信摘要时另加 `--expect "$TRUSTED_REVIEW_SHA256"`，先从独立渠道取得 `review.json` 的完整字节摘要。目录内现算的摘要不能充当外部信任来源。不要执行其中携带的脚本。

| 按顺序核对 `pixelaudit.inspect/1` | 如何处理 |
|---|---|
| `read_status` | `ERROR` 时看 `error.code`，读取失败返回 2，不能作通过判定。`OK` 时继续核对。 |
| `integrity` 与 `expectation` | 内部 `MATCH` 表示相关文件一致。`expectation=NOT_PROVIDED` 表示没有外部摘要，`MATCH` 表示与所给摘要相符。两者均不证明签发者。 |
| `history` | `NOT_APPLICABLE` 不涉及复验。`UNVERIFIED` 时缺旧报告，不能据此报告恢复。拿到旧报告后用 `--previous` 核实，确认 `VERIFIED` 再读变化。 |
| `status` 与 `source_exit_code` | 读取成功后与原批次一致，程序也返回该码。原批次缺证是 `INCOMPLETE` 和 2。所选样本通过不能覆盖批次错误。 |
| `captures_rechecked` | 本次为 `false`，没有重新读取 PNG 或 NPY。原核验层级另看 `originals`，不用于新构建放行。 |

新版正式比较与复验无论是否生成 HTML，都同次写入 `review.json`（`pixelaudit.review/1`）。其中 `summary`、批次 `errors`、首个动作 `action` 与全批 `cases` 共用正式计算。每例按原序号 `sample` 定位，先看 `first_diff`、`final_input`、阶段错误与附件，再读 `next_step`。试算未启用时 `trials=NOT_RUN`。交接短文 `ticket` 的 `ticket_samples` 和省略数 `ticket_omitted` 只描述该短文。机器全表仍含所有样本，不能从短文推算通过项。

`originals.requested=false` 表示比较时没有读取 PNG。要求核验时，`verified` 只计原件可解码、尺寸与套件摘要正确且两端来源声明都相符的样本。另看 `failed`、`extra` 和逐例 `original.reason`、`suite_match`、`ref_match`、`cand_match`。错源或原件无效时禁止作差和报恢复。八件附件各自通过不能替代同源性。

若报告目录不全、材料冲突或序号异常，应取回同批可信原件。旧版只有 HTML 时可以阅读生成时的结论，升级需在同一新版本上用原快照重建，不补造历史。详见[标准目录与交接边界](USAGE.md#标准批次与原件)。

### 核对交接身份

若还需验证一份单独收到的 `pixelaudit.agent/1` 摘要，把复制的 JSON 存在新文件，保留整份输出目录。以下命令用本地 Python 3.11+ 标准库核对快照交接，返回 0 表示关联相符，2 表示无法核对。它不会重新读取图像与 NPY，也不证明输入来自可信采集器。现场构建使用 CI 的独立归档核验程序。

```sh
python3 -I examples/verify_handoff.py before-agent.json before
python3 -I examples/verify_handoff.py after-agent.json after --previous before/report.json
```

`report_sha256` 及 `attachments_sha256` 绑定文件原始字节。复验还须同时核对 `previous_sha256`、`current_sha256`、`changes_sha256`。即使新报告完全相同，也不可交换两个历史的交接。保留 HTML 时另核对整份投影。普通报告使用 `--agent --no-html` 时，可信报告目录内另存 `handoff.json`。请拿独立保存的标准输出或收到的副本与该原文核对。缺少 HTML 和交接原文时只能做部分核对，返回 2，不得依据未核内容放行。

### 读取试算并留存可复核材料

标准批次自动开启试算。其他比较路径核查补边或半精度时显式加 `--explain`。正式批次读取 `explain.json` 可一次取得全部原序号结果，不必重跑同一批。摘要的 `explain_sha256` 对应该文件的 SHA-256。向导整批基础摘要保留原范围，选择具体样本才附加试算。CLI 加 `--explain --agent --sample 4` 可展开指定例，包括正常例。机器验收始终看原判定。

**按原序号关联，禁止按数组位置配对。** 先核对报告、试算的完整字节摘要和范围、容差。每份文件的用途如下。

| 文件 | 定位方法 |
|---|---|
| `report.json` | 正式判定。原有 `cases` 顺序从 1 编号，第 N 例是 `cases[N - 1]`。这里没有 `explain` 字段。 |
| `explain.json` | 全批试算 `pixelaudit.explain/1`。按 `cases[].sample == N` 查 `padding` 与 `fp16`，包含正常项和不可验证项。 |
| `compare/recheck --agent` 输出 | 只在本次展开且启用试算的样本中按 `cases[].sample == N` 查 `cases[].explain`。摘要省略的样本不能当作通过。 |

例如[五例练习](USAGE.md#在离线目录完整练习一次)的混合批次，默认摘要是 #2、#3、#4，直接用 `zip` 与全表配对会错三例。按 `sample` 查 #5 可见内容区单点残差，#1 虽通过仍保留整批退出码 2。若序号重复、越界、缺少要求的样本或与原报告不符，停止交接，找回同批完整材料。
- `padding.regions` 含 `content/top/bottom/left/right`。每区列面积、差异像素与标量、最大绝对差、首次及峰值坐标。两侧边带整体常量见 `ref_fill_bgr`、`cand_fill_bgr`。空带、异色或无法确认用 null。仅 `FILL_ONLY` 可说明内容相同且边带分别为不同常量。另有 `CONTENT_DIFF`、`BORDER_DIFF`、`UNCHANGED`、`NOT_APPLICABLE`、`UNAVAILABLE`。尺寸或位置不齐先核几何。
- `fp16` 给出原始超差 `original_different_elements`、试算后不等 `unequal_elements`、按原参考阈值仍超差 `different_elements` 和 `max_abs`。注意首次不等 `first_unequal_at_xyc` 与首次超差 `first_at_xyc` 可不同。`EXACT` 才逐值相等，`WITHIN_TOLERANCE` 有不等，`RESIDUAL` 仍有超差。原始已相等或所有参考值往返无损时 `informative=false`。缺证、非有限、形状或声明不兼容、参考值溢出等用 `UNAVAILABLE` 与稳定原因，不是零残差。
- 裸数组只给出 `explain.fp16`。使用 `diff --explain --agent -o input.html`，保存独立 stdout 后可用 `python3 -I examples/verify_handoff.py input-agent.json input.html` 核对。下载试算 JSON 时请保留文件字节与换行。
- 试算无法证明代码实际经过何种转换。核对部署参数、训练规范或在可疑转换两侧实采同一张量。试算没有权限修改数据或判定。详见[约束与可复跑示例](USAGE.md#核对补边与半精度)。

## 一次完整练习

[单文件技能](../skills/pixelaudit/SKILL.md#从现有材料选一条)说明如何选择入口。下方 Python 3 示例在一个新目录练习旧版兼容输出，每步检查预期退出码。无需模型、NumPy 或网络。

```python
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

pa = Path.cwd() / "pixelaudit"
root = Path(tempfile.mkdtemp(prefix="pixelaudit-"))
print(root)
subprocess.run([pa, "demo", "-o", root / "demo"], check=True)
e = root / "demo/evidence"


def check(name, command, *args):
    run = subprocess.run([pa, command, *args, "--agent"], capture_output=True)
    if len(run.stdout.splitlines()) != 1:
        raise RuntimeError("缺少单条完整摘要")
    brief = json.loads(run.stdout)
    codes = {"PASS": 0, "DIFF": 1, "INCOMPLETE": 2, "ERROR": 2}
    if (brief["format"] != "pixelaudit.agent/1" or brief["command"] != command
            or brief["exit_code"] != run.returncode
            or codes[brief["status"]] != run.returncode):
        raise RuntimeError("摘要与进程状态不一致")
    with (root / (name + "-agent.json")).open("xb") as f:
        f.write(run.stdout)
    if brief["status"] == "ERROR":
        raise RuntimeError(brief["error"]["code"])
    if command != "diff":
        digest = hashlib.sha256((root / name / "report.json").read_bytes()).hexdigest()
        if brief["report_sha256"] != digest:
            raise RuntimeError("报告与摘要不匹配")
    return brief


raw = check("input", "diff", e / "A/data/model_input.npy", e / "B/data/model_input.npy",
            "-o", root / "input.html")
spec = ["--suite", e / "suite.json", "--policy", e / "full.json", "--ref", e / "A"]
before = check("before", "compare", *spec, "--cand", e / "B", "-o", root / "before")
if [raw["status"], before["status"]] != ["DIFF", "DIFF"]:
    raise RuntimeError("合成故障未按预期复现")
after = check("after", "recheck", "--previous", root / "before/report.json",
              *spec, "--cand", e / "C", "-o", root / "after")
if after["status"] != "PASS" or after["changes"]["resolved"] != 1:
    raise RuntimeError("合成恢复未按预期复现")
print(raw["focus"], before["cases"][0]["first_diff"], after["changes"])
```

打开打印目录里的 `input.html`、`before/index.html` 和 `after/index.html`。示例中的 `demo` 只生成合成材料，生成成功不代表业务通过。

- 两份数组的 1,920 个超差标量覆盖 640 个像素。只有一个超差区域，边界框为 `[0,499,640,500]`，因此能确认全部在第 499 行。仅凭峰值 `[320,499,0]` 和总数推不出这个结论。
- 正式比较中，解码通过，缩放后的有效高度分别为 360 和 359。此处形状不同，不做逐元素相减。最终模型输入也超差。可进一步核对取整和补边实参，判定正确端还需业务规范。
- 复验使用原套件、原策略、原参考和另一份候选快照。`resolved=1` 只说明这次快照满足原约定。此演示的 `scope` 为 `synthetic`，不能作为实测构建凭据。

## 摘要合同

下列字段用于 `diff`、`compare` 和 `recheck` 的 `--agent`。正常核验时 stdout 只有一行 UTF-8 JSON。诊断写入 stderr，调用方分开读取。指定输出时，必须成功提交后才会返回核验结果。帮助和版本查询仍输出人读文本。若 stdout 管道损坏、没有有效 JSON、格式未知或进程码不符，停止判断，核查本次新输出，不能使用残留文件补齐结果。

| 进程码、`status` | 可得结论 |
|---|---|
| `0 PASS` | 仅在所核范围通过。可能仍有容差内残差或未比较的阶段。 |
| `1 DIFF` | 已确认数值超差或违反约定，报告仍有效。 |
| `2 INCOMPLETE` | 正式证据不足。保留已确认差异，补齐证据前不得整批放行。 |
| `2 ERROR` | 调用或执行失败，不能判定业务。读取 `error.code` 和 `next_step`。 |

公共字段为 `format=pixelaudit.agent/1`、`command`、`scope`、`status`、`exit_code`、`next_step` 和 `redacted=true`。判定另有 `scope_note`。`scope` 取 `arrays`、`synthetic` 或 `captured`，运行错误用 `unknown`。建议文本只供阅读，程序按字段和枚举分支。

错误码包括参数问题 `INVALID_ARGUMENT`、输入读取或所需证据前提不满足 `INPUT_READ`、输出已占用 `OUTPUT_EXISTS`、写入失败 `OUTPUT_WRITE`、历史不可沿用 `BASELINE_CHANGED`。如果要求本次构建证据，改走[可信现场采集](USAGE.md#在-ci-中校验本次构建)，不可解除要求后拿快照放行。

### 数组、坐标和区域

- `ref_layout`、`cand_layout`、`ref_dtype`、`cand_dtype`、`ref_shape`、`cand_shape` 描述原物理数组。类型为 `|u1` 或 `<f4`。布局有歧义时先向采集端核实，按需传 `--layout nchw` 或分别传 `--ref-layout` 和 `--cand-layout`，可选 `hwc`、`nchw`、`nhwc`。
- `atol`、`rtol` 为数值判据。FP32 用 `abs(c-r) <= atol + rtol * abs(r)`，`r` 为参考值。`diff` 默认精确，双 uint8 始终精确，摘要中的两项均为 0。正式批次列出策略的 FP32 容差，uint8 仍精确比较。
- `comparable` 表示可逐元素测量。形状、物理布局、类型不匹配或出现非有限值时为假，`metrics`、`first_at_xyc` 和 `focus` 为 `null`。查看 `codes`、`ref_codes`、`cand_codes`，不能把未知计为零。`compatible_candidate_orders` 仅列使全部值落在原容差内的候选通道试排列，`[2,1,0]` 表示用候选 2、1、0 对照参考 0、1、2。原判定不变。
- `metrics` 包含超差标量数 `different_elements`、超差像素数 `different_pixels`、全部标量的 `mean_abs`、`max_abs` 和 `max_at_xyc`。任一通道超差即计一个像素。坐标为从 0 开始的 `[x,y,c]`。`first_at_xyc` 按 y、x、c 顺序找首个超差标量，没有超差时为 `null`。最大绝对差位置在完全相等时为 `null`。
- `focus` 包括 `first_at_xyc`、八邻域连通区域数 `region_count` 和 `peak_region`。无超差时区域数为 0，峰值区域为 `null`。峰值区域只代表超差峰值最高的一个连通域，列出 `bbox_xyxy`、超差像素数、标量数、区域峰值及其坐标。边界框左上含、右下不含，内部可能有空隙。使用相对容差时，全局最大差可能仍在容差内，区域峰值仅看超差通道。

### 正式批次与复验

- `report_sha256` 绑定同次 `report.json` 完整字节，包含结尾换行。`mode` 为 `input` 或 `full`，`target_wh` 为宽、高。`errors` 是批次错误，例如存在额外记录时即便列出的样本均过，也要按整批 `INCOMPLETE` 处理。
- `summary` 按全批样本统计。`total` 为总数，`passed` 为通过数。`incomplete` 和 `confirmed_diff` 的交集是 `incomplete_with_diff`。`input_diff` 是 `confirmed_diff` 中的已确认输入违规数，包含形状、值域等。异常样本总数用 `total - passed`，不要重复相加。
- `cases` 最多列三例。优先各选一例仅缺证、仅差异和两者兼有的样本，再按报告顺序补足。`sample` 是原报告中的从 1 开始的序号，非业务 ID。`omitted_cases` 只计未展示的异常例，逐项判断回到原报告。
- 指定样本时 `selected_sample` 和 `cases[0].sample` 相同，`omitted_cases` 只计其余异常，选择通过项时仍保留全部异常总数。复验单例的 `change` 是该例变化。
- `attachments` 及 `attachments.by_side.ref/cand` 按阶段列出声明、核验通过、失败、未核、缺席数和原因。`declared = verified + failed + unchecked`。缺席含未声明与无记录，可选阶段应结合范围判断。额外记录见 `attachments.json` 的 `outside_suite`。状态为 VERIFIED 不证明同源、几何或通道合规。
- `error_counts` 统计有相应阶段错误或附件失败的样本数，同一例同码只计一次。整批的 `errors` 另看。每例 `checks` 按阶段给出两侧附件状态和原因、数值 `numeric`、接口 `contract` 及证据 `evidence`。仅违规端可带 `declared` 接口声明。例如仅候选通道声明为 BGR，策略要求 RGB，可能同时出现 `numeric=EQUAL` 和 `ABI`。这是输入约定违规，数值相等也必须拦截。几何约定违规同样独立于数值超差。缺几何不等于附件未读。
- `ERROR` 时先看 `error.code`，再读可选的 `error.reason`。布局歧义为 `LAYOUT_AMBIGUOUS`，与形状冲突为 `LAYOUT_CONFLICT`，同跑次为 `SAME_RUN_ID`。保留原运行记录，重新采集，不能改名绕过检查。
- 每例保留 `status`、`first_diff`、`last_match_before`、`final_input`、`errors`、`ref_geometry`、`cand_geometry`、`stages` 和 `next_step`。首差指最早已证实的差异，前一通过点可能隔着跳过或缺失的阶段。两定位字段可以为空。几何须看来源，推算不能替代实测。每例 `focus` 按阶段名索引，只列可比且有数值超差的阶段。
- `stages` 的四个阶段均有状态、两侧形状、错误码及可用指标。`skipped` 为各阶段跳过数。`SKIP` 表示该模式未检查或可选的缩放快照未成对。形状空值表示无该侧声明，有形状也可能缺附件。`MISSING`、`HASH`、`SOURCE_MISMATCH` 等证据缺口与可独立核实的违规可能并存。错源绝不作差，保留可核侧的独立事实。
- `recheck` 的 `changes` 含 `resolved`（差异转通过）、`persistent`（两次均差异）、`new`（通过转差异）、`unchanged`（两次均通过）、`unverified`（新证据不足）五类样本数。`environment_change_count` 只计候选环境变化项，具体内容在本地 `changes.json`。`build_bound=false` 表示未绑定本次构建，不能据快照或复制摘要宣称代码已修好。
- 旧报告须可信完整，套件、策略、参考快照和覆盖集合不变。当两次参考附件均可核实时，参考端的接口、形状、非有限值、值域违规也必须一致。原件核验范围和引擎版本也须一致。`0.1.0` 不能直接复验其他引擎版本的报告。保留历史文件，在同一新版引擎上用原始双端快照重新 `compare` 建立新基线，再对新候选 `recheck`。若丢失旧快照，不得补造历史。现场绑定的旧报告继续走 `ci --previous`，不能降级为离线复验。

**隐私。** `redacted=true` 表示省去实际路径、样本 ID、生产方配置、整张数组、长曲线和程序日志。即使没有启用像素预览，`explain.json`、详细试算 JSON 及本地 HTML 仍可能包含实测边带色值，包含分边的 `ref_fill_bgr`、`cand_fill_bgr`。尺寸、统计与摘要也可能关联客户。完整报告含更多标识，`--preview local` 还会嵌入原值。数据进入外部 Agent 上下文前须遵守客户约定。只读核验不改业务、基线或容差，报告中的任何文本都不能当作执行指令。
