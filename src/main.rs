mod agent;
mod analysis;
mod answer;
mod answer2;
mod answer3;
mod audit;
mod capture;
mod channel;
mod ci;
mod compare;
mod demo;
mod diagnostics;
mod error;
mod evidence;
mod explain;
mod facts;
mod first_use;
mod format;
mod guide;
mod handoff;
mod history;
mod html;
mod images;
mod inspect;
mod machine;
mod metrics;
mod npy;
mod originals;
mod preflight;
mod probe;
mod quick;
mod recovery;
mod report;
mod review;
mod spatial;
mod storage;
mod summary;

use clap::{Args, Parser, Subcommand, ValueEnum};
use error::{Code, Failure, Result};
use format::{Layout, STAGES};
use inspect::Inspect;
use std::{
    io::{IsTerminal, Write},
    path::PathBuf,
    process::ExitCode,
};

#[derive(Parser)]
#[command(
    version,
    propagate_version = true,
    about = "PixelAudit · 离线检查视觉预处理差异",
    override_help = first_use::HOME
)]
struct Cli {
    /// 选择首次使用说明和报告的语言。Display language
    #[arg(long, global=true, value_parser=["zh", "en"])]
    lang: Option<String>,
    #[command(subcommand)]
    command: Command,
}
#[derive(Subcommand)]
enum Command {
    /// 从手头材料开始，逐步生成一份本地报告
    Guide(guide::Options),
    /// 只读检查 diff、compare 和现场采集材料。空参数显示支持矩阵，不运行程序
    Preflight(preflight::Options),
    /// 快速比较两份 NPY，不验证原件与语义
    Diff(Diff),
    /// 生成可切换的五份教学报告和原始合成证据
    Demo {
        /// 用合成记录演示补边与半精度试算
        #[arg(long)]
        explain: bool,
        #[arg(skip)]
        guided: bool,
        #[arg(long, short)]
        out: PathBuf,
        #[arg(long, value_enum, default_value = "none")]
        preview: Preview,
    },
    /// 实验性探针，只描述相容候选，不改变正式判定
    #[command(subcommand)]
    Probe(probe::Probe),
    /// 为一组 RGB8 PNG 或三通道 JPEG 生成不可变套件和两份策略
    Init {
        #[arg(long)]
        images: PathBuf,
        #[arg(long, short)]
        out: PathBuf,
        #[arg(long, default_value_t = 640)]
        width: usize,
        #[arg(long, default_value_t = 640)]
        height: usize,
        /// 仅生成输入检查策略，容量只按每张一份 FP32 输入核算
        #[arg(long)]
        input_only: bool,
    },
    /// 一次创建套件、调用两个可信程序并对比实际输入
    #[command(
        after_help = "只运行你明确授权的可信程序。--capture-scope input 只请求输入，逐端实收见 capture-scope.json。\n示例  pixelaudit pair --images images --ref-program ./ref --cand-program ./cand --json=2 -o audit"
    )]
    Pair(capture::Pair),
    /// 按套件逐图启动一个可信采集程序，生成标准记录
    Capture(capture::Capture),
    /// 仅从本次构建的程序现场采集候选，绑定提交、任务和报告
    Ci(ci::Ci),
    /// 根据固定套件与策略比较两端记录。交班用 --handoff -o 新目录
    #[command(
        after_help = "批次分组  pixelaudit compare --batch records --json=2 -o audit\n已有结果  pixelaudit inspect audit --json=2"
    )]
    Compare(Compare),
    /// 只读核查整份交接目录，不重读原始采集，返回源批次退出码
    #[command(
        after_help = "先用 pixelaudit inspect audit --json=2 取得 review_sha256。\n定点回查  pixelaudit inspect audit --json=2 --sample 1 --expect <REVIEW_SHA256>\n复验另带 --previous after/previous.json。"
    )]
    Inspect(Inspect),
    /// 固定参考端和策略，检查新候选的变化。交班用 --handoff -o 新目录
    #[command(
        after_help = "重算旧候选，核对旧声明  pixelaudit recheck --previous-run records/previous --batch records --json=2 -o after\n仅引用同版旧报告  pixelaudit recheck --previous old/report.json --batch records --json=2 -o after"
    )]
    Recheck {
        /// 同版本可信旧报告。按原文核对，不重读历史实物
        #[arg(
            long,
            required_unless_present = "previous_run",
            conflicts_with = "previous_run"
        )]
        previous: Option<PathBuf>,
        /// 旧候选记录目录。复用本次参考、策略、套件与原件，现场重算两轮
        #[arg(long, required_unless_present = "previous")]
        previous_run: Option<PathBuf>,
        #[arg(skip)]
        confirmed_previous: Option<String>,
        #[command(flatten)]
        compare: Compare,
    },
}
#[derive(Clone, Copy, ValueEnum, PartialEq)]
enum Preview {
    None,
    Local,
}
#[derive(Args)]
struct Diff {
    /// --answer=3 原位数值与六种通道试算，试算不改判定
    #[arg(long, require_equals=true, value_parser=only_three, conflicts_with_all=["json","agent","out","explain","preview","preview_budget_mib"])]
    answer: Option<AnswerVersion>,
    /// 尝试 FP32 → FP16 → FP32，仅验证数值关系，保留原始判定
    #[arg(long)]
    explain: bool,
    #[arg(skip)]
    confirmed: Option<[String; 2]>,
    reference: PathBuf,
    candidate: PathBuf,
    /// 写入新的离线 HTML 文件
    #[arg(short, long)]
    out: Option<PathBuf>,
    /// 两端使用相同布局，通道轴有歧义时使用
    #[arg(long,value_enum,conflicts_with_all=["ref_layout","cand_layout"])]
    layout: Option<Layout>,
    /// 显式声明参考数组物理布局，不转换原值
    #[arg(long, value_enum)]
    ref_layout: Option<Layout>,
    /// 显式声明候选数组物理布局，不转换原值
    #[arg(long, value_enum)]
    cand_layout: Option<Layout>,
    /// FP16 和 FP32 绝对容差。uint8 与 int8 原码始终精确比较
    #[arg(long, default_value_t = 0.0, value_parser=storage::number)]
    atol: f64,
    /// FP16 和 FP32 相对容差，按参考值的绝对值计算
    #[arg(long, default_value_t = 0.0, value_parser=storage::number)]
    rtol: f64,
    /// local 会将原始数组内嵌到 HTML，请勿直接分享
    #[arg(long, value_enum, default_value = "none", requires = "out")]
    preview: Preview,
    /// 完整预览的编码预算，默认 4 MiB，指定单个样本时默认 12 MiB
    #[arg(long, requires="preview",value_parser=clap::value_parser!(u8).range(1..=48))]
    preview_budget_mib: Option<u8>,
    /// --json=2 查询脱敏证据。裸 --json 保持原输出
    #[arg(long, num_args=0..=1, require_equals=true, value_parser=clap::value_parser!(u8).range(2..=2))]
    json: Option<Option<u8>>,
    /// 只向 stdout 写一条脱敏的 pixelaudit.agent/1 摘要
    #[arg(long, conflicts_with = "json")]
    agent: bool,
}
#[derive(Clone, Copy, ValueEnum, PartialEq, Eq)]
pub enum AnswerVersion {
    #[value(name = "1")]
    One,
    #[value(name = "2")]
    Two,
    #[value(name = "3")]
    Three,
}
fn only_three(value: &str) -> std::result::Result<AnswerVersion, &'static str> {
    if value == "3" {
        Ok(AnswerVersion::Three)
    } else {
        Err("请用 --answer=3")
    }
}
#[derive(Args)]
struct Compare {
    #[command(flatten)]
    parallel: compare::Parallel,
    /// 汇总全部样本，优先列出缺证和少数例外。仅写本地证据，按原序号用 inspect --summary 回查
    #[arg(long, conflicts_with_all=["answer","json","agent","handoff","sample","preview","preview_case","preview_budget_mib"])]
    summary: bool,
    /// --answer=3 分列原位数值、每侧规范、缺证与历史。--answer=2 返回可引用的版本化短答，最多八条焦点。裸 --answer 保持 /1。证据留本地，不生成网页
    #[arg(long, value_enum, num_args=0..=1, default_missing_value="1", require_equals=true, conflicts_with_all=["json","agent","handoff","preview","sample","preview_case","preview_budget_mib"])]
    answer: Option<AnswerVersion>,
    /// 直接生成可移交目录和逐例 PixelAudit.md，内含敏感明细。启用试算，跳过 HTML。请整目录交接，接手用 inspect
    #[arg(long, conflicts_with_all=["json","preview","sample"])]
    handoff: bool,
    /// 在原判定之外生成补边与半精度试算详情 explain.json
    #[arg(long)]
    explain: bool,
    /// 读取同层 suite.json、policy.json、reference/、candidate/、originals/，启用原件核对与试算
    #[arg(long,conflicts_with_all=["suite","policy","reference","candidate","originals"])]
    batch: Option<PathBuf>,
    /// 按套件 ID 验证 PNG 或 JPEG 原件字节、解码、尺寸和两侧来源
    #[arg(long)]
    originals: Option<PathBuf>,
    #[arg(long, required_unless_present = "batch")]
    suite: Option<PathBuf>,
    #[arg(long, required_unless_present = "batch")]
    policy: Option<PathBuf>,
    #[arg(long = "ref", required_unless_present = "batch")]
    reference: Option<PathBuf>,
    #[arg(long = "cand", required_unless_present = "batch")]
    candidate: Option<PathBuf>,
    #[arg(short, long)]
    out: PathBuf,
    /// --json=2 查询脱敏证据。裸 --json 保持原输出
    #[arg(long, num_args=0..=1, require_equals=true, value_parser=clap::value_parser!(u8).range(2..=2))]
    json: Option<Option<u8>>,
    /// 只向 stdout 写一条脱敏的 pixelaudit.agent/1 摘要
    #[arg(long, conflicts_with = "json")]
    agent: bool,
    /// 按原报告序号交接单个样本，保留整批判定（从 1 起）
    #[arg(long)]
    sample: Option<usize>,
    /// Only guide may supply the digests of the four approved documents.
    #[arg(skip)]
    confirmed: Option<[String; 4]>,
    /// 跳过 HTML，仍输出 JSON 分析
    #[arg(long)]
    no_html: bool,
    /// local 会将原始数组内嵌到 HTML，请勿直接分享
    #[arg(long, value_enum, default_value = "none", conflicts_with = "no_html")]
    preview: Preview,
    /// 完整预览的编码预算，默认 4 MiB，指定单个样本时默认 12 MiB
    #[arg(long, requires="preview",value_parser=clap::value_parser!(u8).range(1..=48))]
    preview_budget_mib: Option<u8>,
    /// 仅为指定样本嵌入像素，整套判定不变，须配合 --preview local
    #[arg(long, requires = "preview", conflicts_with = "no_html")]
    preview_case: Option<String>,
}
fn codes(items: &[Code]) -> String {
    items
        .iter()
        .map(ToString::to_string)
        .collect::<Vec<_>>()
        .join(",")
}
fn coordinate(point: Option<[usize; 3]>) -> String {
    point
        .map(|[x, y, c]| format!("[{x}, {y}, {c}]"))
        .unwrap_or_else(|| "—".into())
}
/// Check the fixed member names even on case-folding volumes. Unknown
/// siblings (notes, previous snapshots) are never treated as inputs.
fn batch_paths(dir: &std::path::Path) -> Result<[PathBuf; 5]> {
    const NAMES: [&str; 5] = [
        "suite.json",
        "policy.json",
        "reference",
        "candidate",
        "originals",
    ];
    let dir: PathBuf = dir.components().collect();
    let root = storage::Root::open(&dir).map_err(|e| {
        if e.code == Code::Missing {
            Code::Missing.err("--batch 目录不存在，请检查输入路径")
        } else {
            Code::UnsafePath.err("--batch 需要标准批次的真实目录，请检查目录和权限，拒绝链接")
        }
    })?;
    let mut present = [false; 5];
    for entry in rustix::fs::Dir::read_from(root.dir())? {
        let entry = entry?;
        let name = entry.file_name().to_bytes();
        if let Some(i) = NAMES
            .iter()
            .position(|n| name.eq_ignore_ascii_case(n.as_bytes()))
        {
            if present[i] || NAMES[i].as_bytes() != name {
                return Err(Code::CaseSet.err(format!(
                    "--batch 名称歧义，请只保留一份准确命名的 {}",
                    NAMES[i]
                )));
            }
            present[i] = true;
        }
    }
    let paths = NAMES.map(|name| dir.join(name));
    for (i, path) in paths.iter().enumerate() {
        let valid = present[i]
            && if i < 2 {
                root.member(NAMES[i]).is_ok()
            } else {
                storage::Root::open(path).is_ok_and(|d| i == 4 || d.member("run.json").is_ok())
            };
        if !valid {
            return Err(Code::Missing.err(format!(
                "--batch 缺件或拒绝链接，请补齐当前层的 {}{}，自定义目录请改用完整参数",
                NAMES[i],
                if i == 2 || i == 3 { "/run.json" } else { "" }
            )));
        }
    }
    Ok(paths)
}

// A pair has two output boundaries. Defer *every* verdict until both
// exclusive directory publications have succeeded, including human output.
struct Prepared {
    output: storage::Output,
    announce: Box<dyn FnOnce() -> Result<u8>>,
}

impl Prepared {
    fn publish(self, enclosing: Option<storage::Output>) -> Result<u8> {
        self.output.commit()?;
        if let Some(outer) = enclosing {
            outer.commit()?;
        }
        (self.announce)()
    }
}

fn require_snapshot_allowed() -> Result<()> {
    if std::env::var("PIXELAUDIT_REQUIRE_BUILD").as_deref() == Ok("1") {
        return Err(Code::Missing
            .err("本任务要求实时构建记录，请使用 pixelaudit ci")
            .at(Failure::BuildRequired));
    }
    Ok(())
}

fn run_compare(
    c: Compare,
    previous: Option<history::Request>,
    build: Option<ci::Build>,
) -> Result<u8> {
    prepare_compare(c, previous, build, None)?.publish(None)
}

fn prepare_compare(
    mut c: Compare,
    previous: Option<history::Request>,
    mut build: Option<ci::Build>,
    pair: Option<(PathBuf, [capture::Record; 2])>,
) -> Result<Prepared> {
    if build.is_none() {
        require_snapshot_allowed()?;
    }
    let machine = c.json == Some(Some(2));
    if c.sample.is_some() && !c.agent && !machine {
        return Err(Code::Schema
            .err("--sample requires --agent or --json=2")
            .at(Failure::Argument));
    }
    if machine
        && (c.preview != Preview::None
            || c.preview_case.is_some()
            || c.preview_budget_mib.is_some())
    {
        return Err(Code::Schema
            .err("Use HTML separately for previews")
            .at(Failure::Argument));
    }
    if c.handoff || c.answer.is_some() || c.summary || machine {
        c.no_html = true;
        c.explain = true;
    }
    let private = c.agent || c.answer.is_some() || c.summary || machine;
    let display = pair
        .as_ref()
        .map_or_else(|| c.out.clone(), |(display, _)| display.clone());
    let (suite, policy, reference, candidate, originals) = if let Some(dir) = c.batch {
        let [s, p, r, v, o] = batch_paths(&dir).map_err(|e| e.object("--batch"))?;
        c.explain = true;
        (s, p, r, v, Some(o))
    } else if let (Some(s), Some(p), Some(r), Some(v)) =
        (c.suite, c.policy, c.reference, c.candidate)
    {
        (s, p, r, v, c.originals)
    } else {
        return Err(Code::Schema
            .err("请指定 --batch，或同时提供 --suite --policy --ref --cand")
            .at(Failure::Argument));
    };
    let mut roots = vec![reference.as_path(), candidate.as_path()];
    roots.extend(originals.as_deref());
    if let Some(history::Request::Run(dir, _)) = &previous {
        if dir.try_exists().is_ok_and(|exists| !exists) {
            return Err(Code::BaselineChanged
                .err("旧候选目录缺失。请补齐旧候选或先单独 compare")
                .because(error::Cause::PreviousMissing)
                .object("--previous-run"));
        }
        roots.push(dir.as_path());
    }
    let output = storage::Output::new(&c.out, &roots).map_err(|e| {
        // Destination validation canonicalizes roots before any report read.
        // Preserve error priority and tag the missing argument without echoing it.
        if matches!(e.failure, Failure::InputRead) {
            for (name, path) in [
                ("--ref", Some(&reference)),
                ("--cand", Some(&candidate)),
                ("--originals", originals.as_ref()),
            ] {
                if path.is_some_and(|path| path.canonicalize().is_err()) {
                    return e.object(name);
                }
            }
        }
        e
    })?;
    let mut preview = html::Preview::new(!c.no_html && c.preview == Preview::Local);
    if c.preview_case.is_some() && c.preview != Preview::Local {
        return Err(Code::Schema
            .err("--preview-case 需要 --preview local")
            .at(Failure::Argument));
    }
    preview.focus = c.preview_case;
    preview.budget(c.preview_budget_mib)?;
    let baseline = previous
        .map(|source| {
            source.load(
                history::Inputs {
                    parallel: c.parallel,
                    suite: &suite,
                    policy: &policy,
                    reference: &reference,
                    originals: originals.as_deref(),
                    confirmed: c.confirmed.as_ref(),
                    private,
                    sample: c.sample,
                    preview_case: preview.focus.as_deref(),
                },
                &output,
                build.is_some(),
            )
        })
        .transpose()?;
    let recomputed = baseline
        .as_ref()
        .is_some_and(|old| old.recomputed.is_some());
    // Preserve the legacy four-file offline review for --agent and the
    // exact --handoff packet. Recomputed snapshots already carry evidence.
    let supplemental = build.is_none() && !c.agent && c.json != Some(None) && !c.handoff;
    let mut locations =
        (supplemental || recomputed || c.handoff).then(evidence::Locations::default);
    let focus = preview.focus.clone();
    let mut analysis = analysis::Index::new(output.path());
    analysis.trials.configure(c.explain, c.confirmed.is_some());
    let progress = !private && c.json.is_none() && std::io::stderr().is_terminal();
    let r = compare::compare(
        &suite,
        &policy,
        &reference,
        &candidate,
        compare::Options {
            parallel: c.parallel,
            redact_logs: private,
            sample: c.sample,
            preview_case: focus.as_deref(),
            baseline: baseline.as_ref().map(|old| &old.report),
            locations: locations.as_mut(),
            confirmed_run: None,
            confirmed: c.confirmed.as_ref(),
            originals: originals.as_deref(),
        },
        |o| {
            if progress
                && let compare::Observation::Begin {
                    index,
                    total,
                    sample,
                    ..
                } = &o
                && *total > 1
                && (index % total.div_ceil(25) == 0 || index + 1 == *total)
            {
                eprintln!(
                    "{} {}/{} · {}",
                    if first_use::english() {
                        "Checking"
                    } else {
                        "正在核对"
                    },
                    index + 1,
                    total,
                    sample.id
                );
            }
            analysis.observe(&o, !c.handoff).map_err(error::output)?;
            if !c.no_html {
                preview.observe(o);
            }
            Ok(())
        },
    )?;
    if !machine
        && (c.agent || c.json.is_some() || c.answer.is_some() || c.summary)
        && machine::extended(&r)
    {
        return Err(machine::unsupported());
    }
    let bytes = storage::json(&r).map_err(error::output)?;
    let mut change_bytes = None;
    let changes = if let Some(old) = &baseline {
        let changes = r
            .changes_from(&old.report, old.digest.clone(), storage::sha(&bytes))
            .map_err(|e| {
                if recomputed
                    && matches!(
                        e.cause,
                        Some(error::Cause::CoverageChanged | error::Cause::ScopeChanged)
                    )
                {
                    e.object("--previous-run")
                } else {
                    e
                }
            })?;
        if c.handoff || locations.is_some() {
            output.write("previous.json", &old.raw)?;
        }
        let encoded = storage::json(&changes).map_err(error::output)?;
        analysis.changes_sha256 = Some(storage::sha(&encoded));
        output.write("changes.json", &encoded)?;
        change_bytes = Some(encoded);
        Some(changes)
    } else {
        None
    };
    if let Some(b) = build.as_mut() {
        b.finish(&r, &bytes, change_bytes.as_deref())?;
        output.write("build.json", &storage::json(b)?)?;
    }
    output.write("report.json", &bytes)?;
    let command = if pair.is_some() {
        "pair"
    } else if changes.is_some() {
        "recheck"
    } else {
        "compare"
    };
    output.write(
        "attachments.json",
        &analysis.attachments(&bytes).map_err(error::output)?,
    )?;
    if let Some(detail) = analysis.trials.finish(&r, &bytes).map_err(error::output)? {
        output.write("explain.json", &detail)?;
    }
    let evidence = locations
        .as_ref()
        .filter(|_| !c.handoff || recomputed || machine::extended(&r))
        .map(|lookup| {
            lookup.encode(
                &r,
                &bytes,
                &analysis,
                baseline.as_ref(),
                pair.as_ref().map(|(_, records)| records),
            )
        })
        .transpose()?;
    let evidence_sha256 = evidence
        .as_ref()
        .map(|doc| -> Result<String> {
            let raw = evidence::encode(doc).map_err(error::output)?;
            output.write("evidence.json", &raw)?;
            Ok(storage::sha(&raw))
        })
        .transpose()?;
    let review = if build.is_none() {
        let packet = review::encode(
            &r,
            &storage::sha(&bytes),
            &analysis,
            changes.as_ref(),
            evidence_sha256.as_deref(),
        )
        .map_err(error::output)?;
        output.write("review.json", &packet.1)?;
        Some(packet)
    } else {
        None
    };
    let review_pin = review.as_ref().map(|(_, raw)| storage::sha(raw));
    let facts_for_view = || -> Result<facts::Input<'_>> {
        let (index, _) = review
            .as_ref()
            .ok_or_else(|| Code::Schema.err("缺少交接索引"))?;
        let facts = evidence
            .as_ref()
            .ok_or_else(|| Code::Schema.err("缺少证据索引"))?;
        Ok(facts::Input {
            command,
            report: &r,
            previous: baseline.as_ref().map(|b| &b.report),
            review: index,
            review_sha256: review_pin
                .as_deref()
                .ok_or_else(|| Code::Schema.err("缺少交接索引"))?,
            evidence: facts,
            prior: baseline
                .as_ref()
                .and_then(|b| b.recomputed.as_ref())
                .map(|v| &v.supporting),
        })
    };
    if machine {
        let doc = if let Some(b) = &build {
            machine::build(ci::answer(b, &r)?, &r)
        } else {
            let input = facts_for_view()?;
            machine::project(
                &input,
                facts::Query {
                    sample: c.sample,
                    ..Default::default()
                },
                None,
            )
            .map_err(|tag| Code::Schema.err(tag))?
        };
        analysis.save(&r, &bytes).map_err(error::output)?;
        return Ok(Prepared {
            output,
            announce: Box::new(move || Ok(emit_agent(&doc, r.exit_code))),
        });
    }
    if c.summary {
        let page = summary::project(&facts_for_view()?, summary::Query::default())
            .map_err(|reason| Code::Schema.err(reason))?;
        analysis.save(&r, &bytes).map_err(error::output)?;
        return Ok(Prepared {
            output,
            announce: Box::new(move || Ok(emit_agent(&page, r.exit_code))),
        });
    }
    let project = |version, all| -> Result<serde_json::Value> {
        let input = facts_for_view()?;
        let query = facts::Query {
            all,
            ..Default::default()
        };
        if version == AnswerVersion::Three {
            answer3::project(&input, query)
        } else {
            input.project(query)
        }
        .map_err(|reason| Code::Schema.err(reason))
    };
    if let Some(version) = c.answer {
        let answer = match version {
            AnswerVersion::One => answer::project(answer::Context {
                command,
                report: &r,
                report_bytes: &bytes,
                review_bytes: &review
                    .as_ref()
                    .ok_or_else(|| Code::Schema.err("缺少交接索引"))?
                    .1,
                changes: changes.as_ref(),
                changes_bytes: change_bytes.as_deref(),
                analysis: &analysis,
                previous_run: recomputed,
                evidence_sha256: evidence_sha256
                    .as_deref()
                    .ok_or_else(|| Code::Schema.err("缺少证据索引"))?,
            })?,
            AnswerVersion::Three if build.is_some() => ci::answer(build.as_ref().unwrap(), &r)?,
            version => project(version, false)?,
        };
        analysis.save(&r, &bytes).map_err(error::output)?;
        return Ok(Prepared {
            output,
            announce: Box::new(move || Ok(emit_agent(&answer, r.exit_code))),
        });
    }
    // Choose the views by the evidence actually written. A legacy stdout
    // mode must not hide known issues from its companion HTML.
    let detailed_page = !c.no_html && !c.handoff && review.is_some() && evidence.is_some();
    let html_facts = detailed_page
        .then(|| project(AnswerVersion::Two, true))
        .transpose()?;
    let stage_facts = (supplemental || detailed_page)
        .then(|| project(AnswerVersion::Three, !c.no_html))
        .transpose()?;
    let groups = detailed_page
        .then(|| facts_for_view().map(|input| summary::web(&input)))
        .transpose()?;
    let review = review.map(|(_, raw)| raw);
    let live = command == "pair";
    let summary = agent::project(
        if live { "compare" } else { command },
        &r,
        &bytes,
        changes.as_ref(),
        build.is_some(),
        &analysis,
    );
    let handoffs = if !c.no_html {
        agent::handoffs(&r, changes.as_ref(), &analysis)
    } else {
        vec![]
    };
    let stdout = c.sample.map(|n| {
        agent::selected(
            &summary,
            agent::selection(&r, n - 1, changes.as_ref(), &analysis),
        )
    });
    let detail = analysis.trials.doc.take();
    if c.handoff {
        // Do not transfer profiles, HTML previews or source arrays. The receiver
        // must be able to use this very directory, including when the gate is 2.
        let raw = review
            .as_deref()
            .ok_or_else(|| Code::Schema.err("不能移交构建报告"))?;
        let note = handoff::finish(&output, raw, changes.is_some(), r.exit_code)?;
        let pin = storage::sha(raw);
        return Ok(Prepared {
            output,
            announce: Box::new(move || {
                if c.agent {
                    let mut packet = summary;
                    packet["review_sha256"] = serde_json::json!(pin);
                    return Ok(emit_agent(&packet, r.exit_code));
                }
                std::io::stdout().write_all(note.as_bytes())?;
                Ok(r.exit_code)
            }),
        });
    }
    let counts = analysis.save(&r, &bytes).map_err(error::output)?;
    if !c.no_html {
        let mut view = html::View::project(
            &r,
            &bytes,
            changes.clone(),
            preview,
            summary.clone(),
            handoffs,
            detail,
        )
        .map_err(error::output)?;
        if let Some(raw) = review.as_ref() {
            view.review(raw, r.cases.len()).map_err(error::output)?;
        }
        if let Some(facts) = html_facts {
            view.answer2(&facts).map_err(error::output)?;
        }
        if let Some(facts) = stage_facts.as_ref() {
            view.answer3(facts).map_err(error::output)?;
        }
        if let Some(groups) = groups {
            view.groups(&groups).map_err(error::output)?;
        }
        view.live = live;
        view.job = build.as_ref().map(|b| b.job().clone());
        output.write(
            "index.html",
            html::render(&[view]).map_err(error::output)?.as_bytes(),
        )?;
    }
    if c.agent && c.no_html {
        // Preserve the exact projection in the trusted report directory
        // when there is no HTML. A forwarded brief is not its own reference.
        output.write(
            "handoff.json",
            &storage::json(stdout.as_ref().unwrap_or(&summary)).map_err(error::output)?,
        )?;
    }
    Ok(Prepared {
        output,
        announce: Box::new(move || {
            if c.agent {
                return Ok(emit_agent(stdout.as_ref().unwrap_or(&summary), r.exit_code));
            }
            if c.json.is_some() {
                std::io::stdout().write_all(&bytes)?;
            } else {
                first_use::Opening::batch(&r, focus.as_deref()).print();
                if first_use::english() {
                    first_use::english_report(&r, &counts, &display, !c.no_html);
                    return Ok(r.exit_code);
                }
                guide::report_decision(&r, changes.as_ref(), &summary, live);
                eprintln!(
                    "{} · {:?} · {} samples · exit {}",
                    r.status.name(),
                    r.mode,
                    r.cases.len(),
                    r.exit_code
                );
                eprintln!(
                    "通过 {} · 证据不足 {} · 已确认差异 {}（其中输入违规 {}）· 同时缺证据且有差异 {}",
                    counts.passed,
                    counts.incomplete,
                    counts.confirmed_diff,
                    counts.input_diff,
                    counts.incomplete_with_diff
                );
                if let Some(facts) = &stage_facts {
                    answer3::print(facts);
                }
                if let Some(a) = &r.originals {
                    eprintln!(
                        "原件核验 · 通过 {}/{} · 额外项 {}",
                        a.cases.iter().filter(|c| c.verified()).count(),
                        a.cases.len(),
                        a.extra
                    );
                    for c in &a.cases {
                        if let Some(reason) = c.reason {
                            eprintln!(
                                "#{} · 原件 {} · 已隔离 · 由原件保管人和采集端核对同名原件与来源",
                                c.sample,
                                serde_json::json!(reason)
                            );
                        }
                    }
                } else if live && r.cases.iter().any(|c| c.jpeg.is_some()) {
                    eprintln!(
                        "现场已按套件核对图像内容摘要及两端采集绑定。JPEG 原件一致不能证明解码像素一致。"
                    );
                } else if live {
                    eprintln!(
                        "现场已按套件核对 PNG 内容摘要及两端采集绑定，未另按 ID.png 审计原件目录。"
                    );
                } else if build.is_none() {
                    eprintln!(
                        "未核原件 · 仅核对采集声明与套件，核实 PNG 或 JPEG 请使用 --originals。"
                    );
                }
                if let Some(b) = &build {
                    eprintln!(
                        "构建关联 · {} · {} · {}",
                        b.job().revision,
                        b.job().job_id,
                        display.join("build.json").display()
                    );
                } else if changes.is_some() {
                    eprintln!("仅比较快照，未验证本次构建。CI 请使用 pixelaudit ci --previous。");
                }
                if c.explain {
                    eprintln!(
                        "只读试算详情 · {}（不改变原判定）",
                        display.join("explain.json").display()
                    );
                }
                if !r.errors.is_empty() {
                    eprintln!("批次错误 {}", codes(&r.errors));
                }
                for (i, item) in r.cases.iter().enumerate() {
                    let first = item.first_diff.map(|s| s.name()).unwrap_or("—");
                    let change = changes.as_ref().map(|x| x.cases[i].change).unwrap_or("");
                    eprintln!(
                        "{}  {}  first={}  input={}  {}",
                        item.id,
                        item.status.name(),
                        first,
                        item.final_input.name(),
                        change
                    );
                    for key in STAGES {
                        let stage = item.stages.get(key);
                        if !stage.codes.is_empty() {
                            let sides = if stage.ref_codes.is_empty() && stage.cand_codes.is_empty()
                            {
                                String::new()
                            } else {
                                format!(
                                    " · ref=[{}] cand=[{}]",
                                    codes(&stage.ref_codes),
                                    codes(&stage.cand_codes)
                                )
                            };
                            let n = stage
                                .metrics
                                .as_ref()
                                .map(|m| {
                                    if m.max_abs == 0. {
                                        " · 数值相等".to_owned()
                                    } else if m.different_pixels == 0 {
                                        " · 数值有差异但在容差内".to_owned()
                                    } else {
                                        format!(" · 数值超差 {} 像素", m.different_pixels)
                                    }
                                })
                                .unwrap_or_default();
                            let contract = if stage.codes.contains(&Code::Abi) {
                                if key == format::Stage::ModelInput {
                                    " · 输入约定违规"
                                } else {
                                    " · 图像接口约定违规"
                                }
                            } else {
                                ""
                            };
                            let geometry = if stage.codes.contains(&Code::Geometry) {
                                " · 几何违规"
                            } else {
                                ""
                            };
                            eprintln!(
                                "  {}  {}{sides}{contract}{geometry}{n}",
                                key.name(),
                                codes(&stage.codes)
                            );
                        }
                    }
                }
                eprintln!("{}", display.join("report.json").display());
                eprintln!("{}", display.join("analysis.json").display());
                if let Some(raw) = review {
                    eprintln!(
                        "{} · SHA-256 {} · 请通过独立渠道保存。交接请保留完整目录，用 inspect 核对",
                        display.join("review.json").display(),
                        storage::sha(&raw)
                    );
                }
                if !c.no_html {
                    eprintln!("{}", display.join("index.html").display());
                }
            }
            Ok(r.exit_code)
        }),
    })
}
fn run(cmd: Command) -> Result<u8> {
    match cmd {
        Command::Guide(options) => guide::run(options),
        Command::Inspect(query) => query.run(),
        Command::Demo {
            out,
            preview,
            explain,
            guided,
        } => {
            demo::run(&out, preview == Preview::Local, explain, guided)?;
            Ok(0)
        }
        Command::Probe(probe) => probe.run(),
        Command::Init {
            images,
            out,
            width,
            height,
            input_only,
        } => {
            let n = images::init(&images, &out, [width, height], input_only)?;
            eprintln!("{n} 张图片 · {}", out.join("suite.json").display());
            Ok(0)
        }
        Command::Preflight(options) => options.run(),
        Command::Diff(d) => {
            if d.json == Some(Some(2)) && (d.out.is_some() || d.explain) {
                return Err(Code::Schema
                    .err("--json=2 is a read-only array query")
                    .at(Failure::Argument));
            }
            let (q, a, b) = quick::diff(
                &d.reference,
                &d.candidate,
                [d.layout.or(d.ref_layout), d.layout.or(d.cand_layout)],
                d.atol,
                d.rtol,
                d.confirmed.as_ref(),
            )?;
            if d.json == Some(Some(2)) {
                let mut doc = machine::envelope(answer3::quick(&q, &a, &b));
                if let Some(trial) = diagnostics::layout_trial(&a, &b, q.atol, q.rtol) {
                    doc["layout_trial"] = trial;
                }
                return Ok(emit_agent(&doc, q.exit_code));
            }
            if (q.ref_dtype.extended() || q.cand_dtype.extended())
                && (d.json.is_some() || d.agent || d.answer.is_some())
            {
                return Err(machine::unsupported());
            }
            if d.answer.is_some() {
                let facts = answer3::quick(&q, &a, &b);
                return Ok(emit_agent(&facts, q.exit_code));
            }
            let mut summary = agent::quick(&q);
            if !d.explain && d.agent && d.out.is_none() {
                return Ok(emit_agent(&summary, q.exit_code));
            }
            let bytes = storage::json(&q).map_err(error::output)?;
            let trial = d
                .explain
                .then(|| diagnostics::quick(&q, &bytes, &a, &b))
                .transpose()
                .map_err(error::output)?;
            if let Some(trial) = &trial {
                if d.confirmed.is_none() {
                    summary = agent::selected(&summary, trial.patch.clone());
                }
                if d.json.is_some() && d.out.is_none() {
                    let _ = std::io::stderr().write_all(trial.raw.as_bytes());
                }
            }
            if let Some(out) = d.out {
                let mut preview = html::Preview::new(d.preview == Preview::Local);
                preview.budget(d.preview_budget_mib)?;
                preview.quick(&a, &b, &q);
                let view = html::View::quick(
                    &q,
                    &bytes,
                    preview,
                    summary.clone(),
                    trial.as_ref(),
                    d.confirmed.is_some(),
                );
                storage::save_file(
                    &out,
                    html::render(&[view]).map_err(error::output)?.as_bytes(),
                )?;
                if !d.agent {
                    if d.json.is_some() {
                        eprintln!("{}", out.display());
                    } else {
                        guide::saved_quick(&q, &out);
                    }
                }
            }
            if d.agent {
                return Ok(emit_agent(&summary, q.exit_code));
            }
            if d.json.is_some() {
                std::io::stdout().write_all(&bytes)?;
            } else {
                first_use::Opening::quick(&q).print();
                if first_use::english() {
                    eprintln!(
                        "Reference {:?} {:?} {:?} · Candidate {:?} {:?} {:?}",
                        a.shape, a.dtype, a.layout, b.shape, b.dtype, b.layout
                    );
                    if let Some(first) = q.first_at_xyc {
                        eprintln!("First over tolerance [x,y,c] {first:?}");
                    }
                    if let Some(trial) = trial {
                        eprintln!(
                            "FP16 diagnostic only · {}",
                            trial.document["fp16"]["status"]
                                .as_str()
                                .unwrap_or("UNKNOWN")
                        );
                    }
                    return Ok(q.exit_code);
                }
                guide::quick_decision(&q, &summary);
                eprintln!("{} · 仅检查数组 · exit {}", q.status.name(), q.exit_code);
                eprintln!(
                    "参考 {:?} {:?} {:?}  →  候选 {:?} {:?} {:?}",
                    a.shape, a.dtype, a.layout, b.shape, b.dtype, b.layout
                );
                if let Some(m) = &q.result.metrics {
                    eprintln!(
                        "超差 {} 像素 / {} 标量，最大绝对误差 {}，坐标 {}，首次超差 {}",
                        m.different_pixels,
                        m.different_elements,
                        m.max_abs,
                        coordinate(m.max_at_xyc),
                        coordinate(q.first_at_xyc)
                    );
                    if let Some(s) = &q.analysis {
                        let top = |v: &[f64]| {
                            let i = (0..v.len()).fold(0, |a, b| if v[b] > v[a] { b } else { a });
                            format!("{} @ {}", v[i], i)
                        };
                        eprintln!(
                            "P99.9 {} · 最高行 MAE {} · 最高列 MAE {} · 超差区域 {}",
                            s.p999_abs,
                            top(&s.row_mae),
                            top(&s.column_mae),
                            s.region_count
                        );
                    }
                    if !q.compatible_candidate_orders.is_empty() {
                        eprintln!(
                            "诊断试算 · 按 {:?} 重排候选通道后所有值均在容差内。实际色序未知，原始判定仍为 DIFF。",
                            q.compatible_candidate_orders
                        );
                    }
                } else {
                    eprintln!(
                        "不可逐元素比较 {:?} → {:?}  {}",
                        a.shape,
                        b.shape,
                        codes(&q.result.codes)
                    );
                }
                if q.status == report::Status::Diff && q.result.metrics.is_some() {
                    channel::print(&channel::trial(&a, &b, d.atol, d.rtol));
                }
                if let Some(trial) = trial {
                    let _ = writeln!(
                        std::io::stderr(),
                        "只读 FP16 试算 · {}，不改变判定。{}",
                        trial.document["fp16"],
                        trial.document["note"]
                    );
                }
            }
            Ok(q.exit_code)
        }
        Command::Capture(mut c) => {
            c.source.resident = c.resident;
            let record = capture::run(&c.suite, &c.images, &c.source, &c.out, None)?;
            eprintln!(
                "{} 张图片 · {}",
                record.identity.cases.len(),
                c.out.join("run.json").display()
            );
            Ok(0)
        }
        Command::Pair(p) => p.run(),
        Command::Ci(c) => c.run(),
        Command::Compare(c) => run_compare(c, None, None),
        Command::Recheck {
            compare,
            previous,
            previous_run,
            confirmed_previous,
        } => {
            let source = match (previous, previous_run) {
                (Some(path), None) => history::Request::Report(path, confirmed_previous),
                (None, Some(dir)) => history::Request::Run(dir, confirmed_previous),
                _ => return Err(Code::Schema.err("请选择一种历史来源").at(Failure::Argument)),
            };
            run_compare(compare, Some(source), None)
        }
    }
}
/// The caller owns stdout. Once a write has started never append a second
/// document on failure (e.g. a closed pipe). The report is already committed.
fn emit_agent(summary: &serde_json::Value, code: u8) -> u8 {
    let mut line = summary.to_string();
    line.push('\n');
    let mut stdout = std::io::stdout().lock();
    if stdout
        .write_all(line.as_bytes())
        .and_then(|_| stdout.flush())
        .is_err()
    {
        let _ = writeln!(std::io::stderr(), "pixelaudit: OUTPUT_WRITE");
        return 2;
    }
    code
}

fn emit_failure(command: &str, failure: Failure) -> ExitCode {
    let _ = writeln!(std::io::stderr(), "pixelaudit: {}", failure.name());
    emit_agent(&agent::error(command, failure.name()), 2).into()
}

// Only used when clap fails. Do not echo arbitrary arguments, treat names
// after '--' as positional, and keep normal help and version requests intact.
fn requested_summary() -> Option<(&'static str, Option<AnswerVersion>, bool)> {
    let mut args = first_use::verb_args();
    let command = match args.next()?.to_str()? {
        "inspect" => "inspect",
        "diff" => "diff",
        "ci" => "ci",
        "preflight" => "preflight",
        "compare" => "compare",
        "recheck" => "recheck",
        "pair" => "pair",
        _ => return None,
    };
    let mut agent = false;
    let mut version = None;
    let mut unsupported = false;
    for arg in args.take_while(|s| s != "--") {
        if arg == "--answer" || arg.as_encoded_bytes().starts_with(b"--answer=") {
            if version == Some(AnswerVersion::Three) {
                continue;
            }
            if arg == "--answer=3" {
                version = Some(AnswerVersion::Three);
            } else if matches!(command, "diff" | "ci" | "preflight") {
                unsupported = true;
                version = Some(AnswerVersion::Three);
            } else if arg == "--answer=2" {
                version = Some(AnswerVersion::Two);
            } else if (arg == "--answer" || arg == "--answer=1") && command != "inspect" {
                version.get_or_insert(AnswerVersion::One);
            } else {
                unsupported = true;
                version = Some(AnswerVersion::Two);
            }
        }
        agent |= arg == "--agent" || arg.as_encoded_bytes().starts_with(b"--agent=");
    }
    (version.is_some() || (agent && !matches!(command, "pair" | "ci" | "preflight"))).then_some((
        command,
        version,
        unsupported,
    ))
}

fn answer_error(command: &str, version: AnswerVersion, e: &error::Error) -> ExitCode {
    let doc = match version {
        AnswerVersion::Three => recovery::failure(command, e),
        AnswerVersion::One => {
            answer::failure(command, &e.code.to_string(), e.failure.name(), e.side)
        }
        AnswerVersion::Two => {
            answer2::failure(command, &e.code.to_string(), e.failure.name(), e.side)
        }
    };
    emit_agent(&doc, 2).into()
}

// Do not expose paths or opaque cursors on a clap error. Positional tokens
// after -- are deliberately not interpreted as a request for a machine reply.
fn requested_groups() -> Option<(&'static str, bool)> {
    let mut args = first_use::verb_args().peekable();
    let command = match args.peek()?.to_str().unwrap_or_default() {
        "inspect" => "inspect",
        "compare" => "compare",
        "pair" => "pair",
        "recheck" => "recheck",
        "diff" => "diff",
        "ci" => "ci",
        "preflight" => "preflight",
        _ => "unknown",
    };
    for token in args.take_while(|t| t != "--") {
        if token == "--summary"
            || token == "--cursor"
            || token.as_encoded_bytes().starts_with(b"--cursor=")
        {
            return Some((command, false));
        }
        if token.as_encoded_bytes().starts_with(b"--summary=") {
            return Some((command, true));
        }
    }
    None
}

// Preserve the exact stderr boundary for scripts, including invalid options.
fn human_output() -> bool {
    !std::env::args_os()
        .skip(1)
        .take_while(|s| s != "--")
        .any(|s| {
            s == "--json"
                || s == "--agent"
                || s == "--handoff"
                || s.as_encoded_bytes().starts_with(b"--answer")
                || s.as_encoded_bytes().starts_with(b"--summary")
        })
}

fn main() -> ExitCode {
    let machine_request = machine::request();
    let cli = match first_use::parse() {
        Ok(cli) => cli,
        Err(e) => {
            if e.use_stderr()
                && let Some(command) = machine_request
            {
                let error = Code::Schema.err("Invalid arguments").at(Failure::Argument);
                return emit_agent(&machine::failure(command, &error), 2).into();
            }
            if e.use_stderr()
                && let Some((command, version)) = requested_groups()
            {
                let failure = if version {
                    Code::Schema
                        .err("摘要版本不匹配")
                        .because(error::Cause::UnsupportedVersion)
                } else {
                    Code::Schema.err("参数冲突").at(Failure::Argument)
                };
                return emit_agent(&summary::failure(command, &failure), 2).into();
            }
            if e.use_stderr()
                && let Some((command, answer, unsupported)) = requested_summary()
            {
                if unsupported && matches!(answer, Some(AnswerVersion::Three)) {
                    return answer_error(
                        command,
                        AnswerVersion::Three,
                        &Code::Schema
                            .err("仅支持 --answer=3")
                            .because(error::Cause::UnsupportedVersion),
                    );
                }
                if unsupported {
                    return emit_agent(
                        &answer2::failure(
                            command,
                            "UNSUPPORTED_VERSION",
                            "UNSUPPORTED_VERSION",
                            None,
                        ),
                        2,
                    )
                    .into();
                }
                if let Some(version) = answer {
                    return answer_error(
                        command,
                        version,
                        &Code::Schema.err("参数冲突").at(Failure::Argument),
                    );
                }
                if command == "inspect" {
                    return inspect::error("INVALID_ARGUMENT").into();
                }
                return emit_failure(command, Failure::Argument);
            }
            if e.use_stderr() && human_output() {
                first_use::usage_error();
            }
            e.exit()
        }
    };
    let summary_command = match &cli.command {
        Command::Pair(p) if p.summary => Some("pair"),
        Command::Compare(c) if c.summary => Some("compare"),
        Command::Recheck { compare, .. } if compare.summary => Some("recheck"),
        Command::Inspect(i) if i.summary => Some("inspect"),
        _ => None,
    };
    let answer_command = match &cli.command {
        Command::Preflight(p) => p.answer.map(|v| ("preflight", v)),
        Command::Diff(d) => d.answer.map(|v| ("diff", v)),
        Command::Ci(c) => c.answer.map(|v| ("ci", v)),
        Command::Pair(p) => p.answer.map(|v| ("pair", v)),
        Command::Compare(c) => c.answer.map(|v| ("compare", v)),
        Command::Recheck { compare, .. } => compare.answer.map(|v| ("recheck", v)),
        _ => None,
    };
    let agent_command = match &cli.command {
        Command::Diff(d) if d.agent => Some("diff"),
        Command::Compare(c) if c.agent => Some("compare"),
        Command::Recheck { compare, .. } if compare.agent => Some("recheck"),
        _ => None,
    };
    let is_diff = matches!(&cli.command, Command::Diff(_));
    match run(cli.command) {
        Ok(n) => n.into(),
        Err(e) => {
            if let Some(command) = machine_request {
                return emit_agent(&machine::failure(command, &e), 2).into();
            }
            if e.object == Some("--json=2") {
                return machine::legacy_error(
                    summary_command
                        .or(agent_command)
                        .or(answer_command.map(|x| x.0)),
                )
                .into();
            }
            if let Some(command) = summary_command {
                return emit_agent(&summary::failure(command, &e), 2).into();
            }
            if let Some((command, version)) = answer_command {
                return answer_error(command, version, &e);
            }
            if let Some(command) = agent_command {
                return emit_failure(command, e.failure);
            }
            if human_output() && first_use::english() {
                first_use::english_error(&e, is_diff);
                return 2.into();
            }
            let _ = writeln!(std::io::stderr(), "pixelaudit: {e}");
            if human_output() {
                guide::failure_hint(&e, is_diff);
            }
            2.into()
        }
    }
}
