//! Interactive parameter collection and human summaries. The selected
//! command performs comparisons and publishes via the regular CLI path.
use crate::{
    Command, Compare, Diff, Inspect, Preview,
    error::{Code, Result, require},
    format::{Dtype, Kind, Layout, Mode, Policy, Run, Stage, Suite},
    npy, quick,
    report::{Changes, Report, Status},
    storage,
};
use serde_json::Value;
use std::{
    io::{self, Write},
    path::{Path, PathBuf},
};

#[derive(clap::Args)]
pub struct Options {
    #[command(subcommand)]
    action: Option<Action>,
}

#[derive(clap::Subcommand)]
enum Action {
    /// 按现有材料列出命令、预期、输出与恢复。只打印，不启动程序
    Start {
        /// Show the same offline entry points in English
        #[arg(long)]
        english: bool,
    },
    /// 在授权副本接入后，只请求两端实际输入。显示程序摘要并等待 RUN
    Connect {
        /// 本地六字段 JSON。不存在时创建空白模板，已有时只读。路径从当前工作目录算
        #[arg(long)]
        form: Option<PathBuf>,
    },
    /// 重算旧候选。只有同版旧报告时选择 --report
    Recheck {
        #[arg(long)]
        report: bool,
    },
    /// 用独立保管的 review.json 摘要只读验包。y+ 同时核包内旧报告
    Inspect,
    /// 预填双端现场采集。核实两端路径与摘要，明确授权后才执行
    Pair(PairForm),
}

#[derive(clap::Args, serde::Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct PairForm {
    #[arg(long)]
    images: PathBuf,
    #[arg(long)]
    ref_program: PathBuf,
    #[arg(long)]
    cand_program: PathBuf,
    #[arg(long)]
    width: usize,
    #[arg(long)]
    height: usize,
    #[arg(short, long)]
    out: PathBuf,
}

// These examples are source-controlled documentation, never shell input.
// Embedded at build time so the single executable works in any directory.
#[derive(serde::Deserialize)]
struct EntryText {
    need: String,
    expect: String,
    output: String,
    recovery: String,
}

#[derive(serde::Deserialize)]
struct Entry {
    command: String,
    zh: EntryText,
    en: EntryText,
}

#[derive(serde::Deserialize)]
struct EntryGuide {
    routes: Vec<Entry>,
    handoff: std::collections::BTreeMap<String, String>,
}

fn start(english: bool) -> Result<u8> {
    let guide: EntryGuide = serde_json::from_str(include_str!("../examples/start/entries.json"))
        .map_err(|_| Code::Schema.err("内置命令清单损坏，请使用完整可信版本"))?;
    let mut out = io::stdout().lock();
    let (title, output, retry, agent, lang) = if english {
        (
            "Pick one route in a trusted bundle. Use a fresh output path.",
            "Output",
            "Recovery",
            "Read-only request",
            "en",
        )
    } else {
        (
            "在可信解包目录按材料选一条。输出请用新路径。",
            "产物",
            "恢复",
            "只读委托",
            "zh",
        )
    };
    writeln!(out, "PixelAudit {} · {title}", crate::format::ENGINE)?;
    for entry in guide.routes {
        let item = if english { entry.en } else { entry.zh };
        writeln!(
            out,
            "\n{}\n  {}\n{}\n{output}  {}\n{retry}  {}",
            item.need, entry.command, item.expect, item.output, item.recovery
        )?;
    }
    writeln!(out, "\n{agent}\n{}", guide.handoff[lang])?;
    Ok(0)
}

/// Called only after a human-facing report was committed. Never construct
/// a shell command from a user's path. Escape terminal control characters.
pub fn saved_quick(q: &quick::Quick, out: &Path) {
    let path = out.to_string_lossy();
    let shown = if path.contains(char::is_control) {
        format!("{path:?}")
    } else {
        path.into_owned()
    };
    if crate::first_use::english() {
        eprintln!(
            "Comparison complete ({} / {}). Open {shown}.",
            q.status.name(),
            q.exit_code
        );
        return;
    }
    let result = if q.status == Status::Pass {
        "在当前容差内一致"
    } else {
        "检测到差异"
    };
    eprintln!(
        "比较已完成，{result}（{} / {}）。打开 {shown} 查看。\nComparison complete. Open the saved report above.",
        q.status.name(),
        q.exit_code
    );
}

/// Only the terminal error path calls this. Machine protocols keep their
/// existing diagnostics, redaction and stdout/stderr boundaries.
pub fn failure_hint(error: &crate::error::Error, is_diff: bool) {
    use crate::error::{Cause, Failure};
    let role = match error.object {
        Some("ref") => "参考端 / Reference · ",
        Some("cand") => "候选端 / Candidate · ",
        _ => "",
    };
    eprintln!("ERROR / 2 · {role}操作未完成，未取得有效判定。No valid verdict.");
    match error.failure {
        _ if error.cause == Some(Cause::UnsupportedVersion) => eprintln!(
            "Read this archive with its trusted original CLI or recompute both runs from the original records."
        ),
        Failure::OutputExists if is_diff => eprintln!(
            "保留原文件，换一个未占用的输出名。The file already exists. Use a new name.\n./pixelaudit diff ref.npy cand.npy --explain -o input-new.html"
        ),
        Failure::OutputExists => eprintln!(
            "保留已有结果，重试同一操作时使用新路径，例如 -o audit-new。\nKeep the existing results. Retry the same operation with a fresh output path, for example -o audit-new."
        ),
        Failure::OutputWrite => {
            eprintln!(
                "确认父目录存在，核对可用空间和写权限。改用有权限的新位置，不覆盖已有结果。\nCheck free space and write permissions. Choose a fresh path in an existing writable directory."
            )
        }
        Failure::LayoutAmbiguous | Failure::LayoutConflict if is_diff => eprintln!(
            "从导出代码确认真实通道轴。相同布局用 --layout，分开声明用 --ref-layout 和 --cand-layout，按实际选 hwc、nchw 或 nhwc。不要猜测或转换数组。\nCheck the channel axis in the exporter. Set the verified layout for each file."
        ),
        _ if is_diff
            && matches!(
                error.cause,
                Some(Cause::UnsupportedFormat | Cause::UnsupportedLayout)
            ) =>
        {
            eprintln!(
                "从实际 CPU 缓冲区另存 NPY 1.0，C 顺序，单图三通道 HWC、NCHW 或 NHWC，uint8 或小端 float32。保留原件，别靠改类型或容差求通过。\nExport a C-order NPY 1.0 copy of the actual input. Use a supported layout and native uint8 or little-endian float32."
            )
        }
        Failure::InputRead if is_diff => eprintln!(
            "先核对参考和候选的路径、读取权限与 NPY 1.0 格式。路径含空格请加引号，文件名以 - 开头用 ./。\nCheck both files and read permissions. Quote spaces and prefix leading hyphens with ./\n./pixelaudit diff './ref data.npy' ./-cand.npy --explain -o input-new.html"
        ),
        Failure::InputRead => eprintln!(
            "取回同一批次所需的原件，核对路径和读取权限。\nRestore missing files from the same batch. Check paths and read permissions."
        ),
        _ => {}
    }
}

// These lines are safe to select and share. Keep local paths, IDs and
// production settings in the regular detailed output outside this block.
fn next_step(summary: &Value) {
    eprintln!(
        "边界  {}",
        summary["scope_note"].as_str().unwrap_or_default()
    );
    eprintln!(
        "下一步  {}",
        summary["next_step"].as_str().unwrap_or_default()
    );
    eprintln!("── 脱敏结论结束 · 下方为本机详情 ──");
}

pub fn quick_decision(q: &quick::Quick, summary: &Value) {
    eprintln!("── 可复制的脱敏结论 ──");
    let decision = match q.status {
        Status::Pass => "两份数组在当前容差内一致",
        _ if q.result.codes.contains(&Code::Shape) => "数组形状不同",
        _ if q.result.codes.contains(&Code::Abi) => "类型或布局不同",
        _ if q.result.codes.contains(&Code::Nonfinite) => "数组中存在非有限值",
        _ => "两份数组的数值超差",
    };
    eprintln!("{decision} · {} · 仅检查数组", q.status.name());
    if let Some(m) = &q.result.metrics {
        eprintln!(
            "超差 {} 像素 / {} 标量，最大绝对误差 {}",
            m.different_pixels, m.different_elements, m.max_abs
        );
    } else {
        eprintln!("不可逐元素比较，数值差未知。");
    }
    next_step(summary);
    eprintln!(
        "参考在前，候选在后。若经核实放反，请交换两份输入再查。\nReference first, candidate second. Swap only if you confirmed the order was reversed.\n./pixelaudit diff cand.npy ref.npy --explain -o swapped.html"
    );
}

pub fn report_decision(r: &Report, changes: Option<&Changes>, summary: &Value, live: bool) {
    let counts = &summary["summary"];
    let verdict = if r.status == Status::Pass {
        "所核范围通过"
    } else {
        "本批暂不放行"
    };
    eprintln!("── 可复制的脱敏结论 ──");
    eprintln!(
        "{verdict} · {} · {} 例中 {} 例确认差异，{} 例缺证，重叠 {} 例。",
        r.status.name(),
        counts["total"],
        counts["confirmed_diff"],
        counts["incomplete"],
        counts["incomplete_with_diff"]
    );
    if r.scope == Kind::Synthetic {
        eprintln!("合成示例，仅用于教学。同端连续性、跨阶段传播和模型效果均未核。");
    }
    if r.mode == Mode::Input {
        eprintln!("仅核验最终输入，未判定前序处理是否一致。");
    }
    if live {
        eprintln!("现场已按套件读取图像并核对采集绑定，未另做 --originals 目录核验。");
    } else if let Some(originals) = summary.get("originals") {
        eprintln!(
            "图像原件核验通过 {}/{}，额外 {} 项。",
            originals["verified"], counts["total"], originals["extra"]
        );
    } else {
        eprintln!("未核原件，仅核对两端声明和套件。");
    }
    if !r.errors.is_empty() {
        eprintln!("批次错误 {}，单例通过也不能放行。", crate::codes(&r.errors));
    }
    if let Some(changes) = changes {
        for (name, label) in [
            ("resolved", "恢复"),
            ("persistent", "持续"),
            ("new", "新增"),
            ("unchanged", "持续通过"),
            ("unverified", "未核"),
        ] {
            let ids = changes
                .cases
                .iter()
                .enumerate()
                .filter(|(_, c)| c.change == name)
                .map(|(i, _)| format!("#{}", i + 1))
                .take(10)
                .collect::<Vec<_>>();
            if !ids.is_empty() {
                let suffix = if summary["changes"][name].as_u64().unwrap_or(0) > 10 {
                    " 等，详见 changes.json"
                } else {
                    ""
                };
                eprintln!("{label} {}{suffix}", ids.join("、"));
            }
        }
    }
    for row in summary["cases"].as_array().into_iter().flatten() {
        let Some(n) = row["sample"].as_u64().filter(|&n| n > 0) else {
            continue;
        };
        let Some(case) = r.cases.get(n as usize - 1) else {
            continue;
        };
        let first = match case.first_diff {
            Some(Stage::Decoded) => "解码",
            Some(Stage::Resized) => "缩放",
            Some(Stage::Letterbox) => "补边",
            Some(Stage::ModelInput) => "模型输入",
            None => "未确认（缺证）",
        };
        let mut detail = String::new();
        // Prefer checked raster shapes. Declared geometry can be derived,
        // missing or inconsistent with the actual resized snapshot.
        let resized = &case.stages.resized;
        if case.first_diff == Some(Stage::Resized)
            && resized.status == Status::Diff
            && let Some(a) = resized.ref_shape.as_deref().and_then(|s| Layout::Hwc.wh(s))
            && let Some(b) = resized
                .cand_shape
                .as_deref()
                .and_then(|s| Layout::Hwc.wh(s))
        {
            detail = format!(" · 缩放宽高 {a:?} → {b:?}");
        } else if let Some(stage) = case.first_diff
            && let Some(m) = &case.stages.get(stage).metrics
            && m.different_elements > 0
        {
            detail = format!(
                " · 超差 {} 标量，最大绝对误差 {}",
                m.different_elements, m.max_abs
            );
        }
        eprintln!(
            "#{n} {} · 首差 {first}{detail} · 最终输入 {}",
            case.status.name(),
            case.final_input.name()
        );
        for stage in crate::format::STAGES {
            let d = case.stages.get(stage);
            for (role, codes) in [("参考", &d.ref_codes), ("候选", &d.cand_codes)] {
                if !codes.is_empty() {
                    let note = if codes.contains(&Code::Abi)
                        && d.metrics.as_ref().is_some_and(|m| m.max_abs == 0.)
                    {
                        " · 数值相等仍违反接口约定"
                    } else if codes.contains(&Code::Missing) {
                        match stage {
                            Stage::Decoded => " · 缺解码记录",
                            Stage::Resized => " · 缺缩放记录",
                            Stage::Letterbox => " · 缺补边证据",
                            Stage::ModelInput => " · 缺模型输入",
                        }
                    } else {
                        ""
                    };
                    eprintln!("  {role} {} {}{note}", stage.name(), crate::codes(codes));
                }
            }
        }
    }
    if summary["omitted_cases"].as_u64().unwrap_or(0) > 0 {
        eprintln!(
            "另有 {} 例异常，请查 report.json。",
            summary["omitted_cases"]
        );
    }
    if summary["build_bound"] != true {
        eprintln!("未验证本次构建。");
    }
    eprintln!("未核同一端各阶段间的内容连续性。");
    next_step(summary);
    if r.status == Status::Incomplete {
        eprintln!(
            "INCOMPLETE / 2 · Keep confirmed differences. Restore missing evidence and recheck under the same policy."
        );
    }
}

fn input(label: &str) -> Result<Option<String>> {
    eprint!("{label}  ");
    io::stderr().flush()?;
    let mut line = String::new();
    if io::stdin().read_line(&mut line)? == 0 || line.trim().eq_ignore_ascii_case("q") {
        return Ok(None);
    }
    Ok(Some(line.trim().to_owned()))
}

fn ask<T>(label: &str, parse: impl Fn(&str) -> Result<T>) -> Result<Option<T>> {
    while let Some(line) = input(label)? {
        match parse(&line) {
            Ok(value) => return Ok(Some(value)),
            Err(e) => eprintln!("  {e}。请重新输入，或按 q 取消。"),
        }
    }
    Ok(None)
}

fn pasted_path(line: &str) -> &str {
    // Accept a single pasted pair of quotes. Never interpret shell syntax.
    ['"', '\'']
        .into_iter()
        .find_map(|q| line.strip_prefix(q)?.strip_suffix(q))
        .unwrap_or(line)
}

fn path<T>(label: &str, check: impl Fn(&Path) -> Result<T>) -> Result<Option<(PathBuf, T)>> {
    ask(label, |line| {
        let name = pasted_path(line);
        require(
            !name.is_empty() && !name.contains(char::is_control),
            Code::UnsafePath,
            "请输入有效路径",
        )?;
        Ok((PathBuf::from(name), check(Path::new(name))?))
    })
}

fn output(roots: &[&Path]) -> Result<Option<PathBuf>> {
    Ok(path("新输出目录（尚未创建）", |p| {
        storage::check_destination(p, roots)
    })?
    .map(|(p, ())| p))
}

fn layout_name(l: Layout) -> &'static str {
    match l {
        Layout::Hwc => "HWC",
        Layout::Nchw => "NCHW",
        Layout::Nhwc => "NHWC",
    }
}

fn layout(side: &str, allowed: &[Layout]) -> Result<Option<Layout>> {
    if let [only] = allowed {
        return Ok(Some(*only));
    }
    ask(
        &format!("{side}通道轴有歧义，请选布局（1 NCHW / 2 NHWC）"),
        |line| {
            let choice = match line {
                "1" => "NCHW",
                "2" => "NHWC",
                name => name,
            };
            allowed
                .iter()
                .copied()
                .find(|&l| choice.eq_ignore_ascii_case(layout_name(l)))
                .ok_or_else(|| Code::Schema.err("请根据数组实际布局选择 NCHW 或 NHWC"))
        },
    )
}

fn confirm() -> Result<Option<String>> {
    eprintln!("离线 HTML 默认关闭原始像素预览。附加只读试算，不改变原判定。");
    input("确认执行？[y/N]")
}

fn approved(command: Command) -> Result<Option<Command>> {
    Ok(confirm()?
        .is_some_and(|s| s.eq_ignore_ascii_case("y"))
        .then_some(command))
}

fn demo() -> Result<Option<Command>> {
    let Some(out) = output(&[])? else {
        return Ok(None);
    };
    eprintln!("\n合成演示 · 参考 A / 候选 B、C、D、E · 仅用于教学");
    eprintln!("范围  完整阶段及仅输入，共 5 份报告");
    eprintln!("容差  FP32 atol=0.000001，rtol=0，uint8 精确比较");
    eprintln!("输出  {}（含合成证据）", out.display());
    approved(Command::Demo {
        out,
        preview: Preview::None,
        explain: true,
        guided: true,
    })
}

fn tolerance(label: &str, absolute: Option<f64>) -> Result<Option<f64>> {
    ask(label, |line| {
        let value = storage::number(line)
            .map_err(|_| Code::Schema.err("请输入可精确记录的非负数，例如 0 或 0.00001"))?;
        let (atol, rtol) = absolute.map_or((value, 0.), |a| (a, value));
        quick::validate_tolerances(atol, rtol)?;
        Ok(value)
    })
}

struct ArrayChoice {
    file: PathBuf,
    preview: npy::Preview,
    layout: Option<Layout>,
}

impl ArrayChoice {
    fn select(role: &str) -> Result<Option<Self>> {
        let Some((file, preview)) = path(&format!("{role} NPY 文件"), npy::layouts)? else {
            return Ok(None);
        };
        let layout = match preview.choices.as_slice() {
            [only] => Some(*only),
            _ => None,
        };
        Ok(Some(Self {
            file,
            preview,
            layout,
        }))
    }

    fn describe(&self, role: &str) {
        let dtype = match self.preview.dtype {
            Dtype::F32 => "float32",
            Dtype::F16 => "float16",
            Dtype::I8 => "int8",
            Dtype::U8 => "uint8",
        };
        eprintln!(
            "{role}  {} · 形状 {:?} · 类型 {dtype} · 布局 {}",
            self.file.display(),
            self.preview.shape,
            self.layout.map_or("待选", layout_name)
        );
    }

    fn choose_layout(&mut self, role: &str) -> Result<Option<Layout>> {
        if self.layout.is_none() {
            self.describe(role);
            self.layout = layout(role, &self.preview.choices)?;
        }
        Ok(self.layout)
    }
}

fn html_output() -> Result<Option<PathBuf>> {
    Ok(path(
        "新报告文件（例如 report.html）",
        storage::check_file_destination,
    )?
    .map(|(p, ())| p))
}

fn arrays() -> Result<Option<Command>> {
    eprintln!("先填参考端，再填候选端。常见情形为 Python 参考、C++ 候选，请以本次实际角色为准。");
    let Some(mut left) = ArrayChoice::select("参考")? else {
        return Ok(None);
    };
    let Some(mut right) = ArrayChoice::select("候选")? else {
        return Ok(None);
    };
    let Some(mut out) = html_output()? else {
        return Ok(None);
    };
    let (mut atol, mut rtol) = (0., 0.);
    loop {
        let Some(a) = left.choose_layout("参考")? else {
            return Ok(None);
        };
        let Some(b) = right.choose_layout("候选")? else {
            return Ok(None);
        };
        left.describe("参考");
        right.describe("候选");
        eprintln!("范围  仅比较两份数组，无法验证同源、色序含义或根因。不会转置或转换类型。");
        let configurable =
            left.preview.dtype.is_float() && left.preview.dtype == right.preview.dtype;
        if !configurable {
            (atol, rtol) = (0., 0.);
        }
        if atol == 0. && rtol == 0. {
            eprintln!("容差  精确比较，atol=0，rtol=0");
        } else {
            eprintln!(
                "容差  {} atol={atol}，rtol={rtol}，允许误差为 atol + rtol × |参考值|",
                if left.preview.dtype == Dtype::F16 {
                    "FP16"
                } else {
                    "FP32"
                }
            );
        }
        eprintln!("输出  {}", out.display());
        if configurable {
            eprintln!("输入 t 可按双方约定设置浮点容差，设置后会再次确认。");
        } else if left.preview.dtype != right.preview.dtype {
            eprintln!("两端类型不同，无法逐元素比较。");
        } else if left.preview.dtype == Dtype::I8 {
            eprintln!("两端均为 int8，精确比较原码。");
        } else {
            eprintln!("两端均为 uint8，只能精确比较。");
        }
        eprintln!("更正  s 交换两端 · r 改参考 · c 改候选 · o 改输出 · q 取消");
        let Some(answer) = confirm()? else {
            return Ok(None);
        };
        match answer.to_ascii_lowercase().as_str() {
            "y" => {
                return Ok(Some(Command::Diff(Diff {
                    answer: None,
                    reference: left.file,
                    candidate: right.file,
                    out: Some(out),
                    layout: None,
                    ref_layout: Some(a),
                    cand_layout: Some(b),
                    atol,
                    rtol,
                    preview: Preview::None,
                    preview_budget_mib: None,
                    json: None,
                    agent: false,
                    explain: true,
                    confirmed: Some([left.preview.digest, right.preview.digest]),
                })));
            }
            "s" => std::mem::swap(&mut left, &mut right),
            "r" => {
                let Some(choice) = ArrayChoice::select("参考")? else {
                    return Ok(None);
                };
                left = choice;
            }
            "c" => {
                let Some(choice) = ArrayChoice::select("候选")? else {
                    return Ok(None);
                };
                right = choice;
            }
            "o" => {
                let Some(file) = html_output()? else {
                    return Ok(None);
                };
                out = file;
            }
            "t" if configurable => {
                let Some(absolute) = tolerance("绝对容差 atol（非负数）", None)? else {
                    return Ok(None);
                };
                let Some(relative) = tolerance("相对容差 rtol（无相对容差填 0）", Some(absolute))?
                else {
                    return Ok(None);
                };
                (atol, rtol) = (absolute, relative);
            }
            _ => return Ok(None),
        }
    }
}

// The human preview binds the same four manifests in both layouts. Actual
// PNGs and arrays are checked only by compare after consent.
struct Selection {
    paths: [PathBuf; 4],
    suite: Suite,
    rule: Policy,
    confirmed: [String; 4],
    ref_id: String,
    cand_id: String,
    cand_producer: crate::format::Producer,
}

fn suite_input(p: &Path) -> Result<(Suite, String)> {
    let (suite, digest) = storage::read_json::<Suite>(p)?;
    suite.validate()?;
    Ok((suite, digest))
}

fn policy_input(p: &Path, suite: &Suite) -> Result<(Policy, String)> {
    let (rule, digest) = storage::read_json::<Policy>(p)?;
    rule.needs_capacity_proof(suite)?;
    Ok((rule, digest))
}

fn manifest(dir: &Path, suite_hash: &str, reference: Option<&str>) -> Result<(Run, String)> {
    let (run, digest) = storage::Root::open(dir)?.manifest::<Run>()?;
    require(
        run.suite_sha256 == suite_hash,
        Code::Hash,
        "采集所用套件与当前文件不符",
    )?;
    require(
        reference != Some(run.run_id.as_str()),
        Code::CaseSet,
        "两端需要独立采集，请使用不同的 run_id",
    )?;
    Ok((run, digest))
}

fn records() -> Result<Option<Command>> {
    let Some((suite, (s, hash))) = path("套件文件 suite.json", suite_input)? else {
        return Ok(None);
    };
    let Some((policy, (rule, policy_hash))) =
        path("策略文件 policy.json", |p| policy_input(p, &s))?
    else {
        return Ok(None);
    };
    let Some((reference, (a, ref_hash))) = path("参考目录（含 run.json）", |p| {
        manifest(p, &hash, None)
    })?
    else {
        return Ok(None);
    };
    let Some((candidate, (b, cand_hash))) = path("候选目录（含 run.json）", |p| {
        manifest(p, &hash, Some(&a.run_id))
    })?
    else {
        return Ok(None);
    };
    let selected = Selection {
        paths: [suite, policy, reference, candidate],
        suite: s,
        rule,
        confirmed: [hash, policy_hash, ref_hash, cand_hash],
        ref_id: a.run_id,
        cand_id: b.run_id,
        cand_producer: b.producer,
    };
    preview_records(selected, None, None)
}

fn batch(from_run: Option<bool>) -> Result<Option<Command>> {
    eprintln!("同一层需有 suite.json、policy.json、reference/、candidate/ 和 originals/。");
    eprintln!(
        "PNG 原件用 originals/<id>.png，JPEG 原件用 originals/<id>.jpg。按套件 ID 复制原始字节，不要转码。"
    );
    eprintln!("只有两份数组请选 2。没有原件且只需核对快照声明请选 3。");
    eprintln!(
        "{}",
        match from_run {
            Some(true) => "重算旧候选。依次填写本次批次、新输出、旧候选目录，再核对并确认。",
            Some(false) => "引用旧报告。依次填写本次批次、新输出、旧报告文件，再核对并确认。",
            None => "先填本次批次与新输出。确认时可选首次比较、引用旧报告或重算旧候选。",
        }
    );
    let Some((dir, (selected, originals))) = path("标准批次目录", |root| {
        let [suite, policy, reference, candidate, originals] = crate::batch_paths(root)?;
        let (s, hash) = suite_input(&suite)?;
        let (rule, policy_hash) = policy_input(&policy, &s)?;
        let (a, ref_hash) = manifest(&reference, &hash, None)?;
        let (b, cand_hash) = manifest(&candidate, &hash, Some(&a.run_id))?;
        let selected = Selection {
            paths: [suite, policy, reference, candidate],
            suite: s,
            rule,
            confirmed: [hash, policy_hash, ref_hash, cand_hash],
            ref_id: a.run_id,
            cand_id: b.run_id,
            cand_producer: b.producer,
        };
        Ok((selected, originals))
    })?
    else {
        return Ok(None);
    };
    preview_records(selected, Some((dir, originals)), from_run)
}

struct Baseline {
    path: PathBuf,
    from_run: bool,
    sha256: String,
}

fn select_baseline(from_run: bool, selected: &Selection, out: &Path) -> Result<Option<Baseline>> {
    let [suite, policy, reference, candidate] = &selected.confirmed;
    let label = if from_run {
        "旧候选目录（含 run.json，将按本批条件重新比较）"
    } else {
        "可信旧报告原文（report.json，引用旧判定，不重读旧附件）"
    };
    let Some((path, sha256)) = path(label, |p| {
        let (id, producer, digest) = if from_run {
            storage::check_destination(out, &[p])?;
            let (old, digest) = manifest(p, suite, Some(&selected.ref_id))?;
            (old.run_id, old.producer, digest)
        } else {
            let (old, digest) = storage::read_json::<Report>(p)?;
            old.validate_export().map_err(|_| {
                Code::BaselineChanged
                    .err("旧报告与当前引擎不兼容或内容矛盾。请用对应的可信旧版只读验包，或用原始记录同版重建两轮。")
            })?;
            crate::inspect::check_baseline_index(p, &digest)?;
            require(
                matches!(old.status, Status::Pass | Status::Diff) && old.errors.is_empty(),
                Code::BaselineChanged,
                "旧报告缺证，不能作为复验基线",
            )?;
            require(
                &old.suite_sha256 == suite
                    && &old.policy_sha256 == policy
                    && &old.ref_sha256 == reference
                    && old.originals.is_some(),
                Code::BaselineChanged,
                "旧报告的套件、策略、参考或原件核验范围与本批不同",
            )?;
            require(
                !crate::ci::Build::requires_live_recheck(p, &old, &digest),
                Code::BaselineChanged,
                "现场构建需改用 ci --previous",
            )?;
            (old.cand_id, old.cand_producer, digest)
        };
        require(
            id != selected.cand_id && &digest != candidate,
            Code::BaselineChanged,
            "旧候选与当前候选必须来自不同跑次，请勿改写 run_id",
        )?;
        require(
            producer.name == selected.cand_producer.name
                && producer.entry == selected.cand_producer.entry,
            Code::BaselineChanged,
            "旧候选的生产方或入口与当前候选不符",
        )?;
        Ok(digest)
    })?
    else {
        return Ok(None);
    };
    Ok(Some(Baseline {
        path,
        from_run,
        sha256,
    }))
}

fn preview_records(
    selected: Selection,
    standard: Option<(PathBuf, PathBuf)>,
    from_run: Option<bool>,
) -> Result<Option<Command>> {
    let [suite, policy, reference, candidate] = &selected.paths;
    let s = &selected.suite;
    let rule = &selected.rule;
    let mut roots = vec![reference.as_path(), candidate.as_path()];
    if let Some((dir, originals)) = &standard {
        roots.extend([dir.as_path(), originals.as_path()]);
    }
    let Some(mut out) = output(&roots)? else {
        return Ok(None);
    };
    let kind = match s.kind {
        Kind::Synthetic => "合成演示",
        Kind::Captured => "采集快照",
    };
    let mode = match rule.mode {
        Mode::Full => "完整阶段 full",
        Mode::Input => "仅模型输入 input",
    };
    let [w, h] = rule.target_wh;
    let mut history = if let Some(from_run) = from_run {
        let Some(old) = select_baseline(from_run, &selected, &out)? else {
            return Ok(None);
        };
        Some(old)
    } else {
        None
    };
    loop {
        eprintln!("\n套件  {}", suite.display());
        eprintln!("策略  {}", policy.display());
        eprintln!("参考  {}", reference.display());
        eprintln!("候选  {}", candidate.display());
        if let Some((_, originals)) = &standard {
            let jpeg = s
                .cases
                .iter()
                .filter(|sample| sample.jpeg.is_some())
                .count();
            eprintln!(
                "原件  {} · PNG {} 张，JPEG {jpeg} 张 · 将核对原件字节、解码、编码尺寸及两端声明",
                originals.display(),
                s.cases.len() - jpeg
            );
        } else {
            eprintln!("原件  未核原件，仅核对套件与两端声明。");
        }
        eprintln!(
            "范围  {kind} · {mode} · {} 个样本 · 目标 {w} × {h}",
            s.cases.len()
        );
        eprintln!(
            "容差  浮点 atol={}，rtol={}，整数原码精确比较",
            rule.atol, rule.rtol
        );
        eprintln!("输出  {}", out.display());
        eprintln!("即使未嵌入整图，本地报告和详细试算 JSON 仍可能含实测边带色值。");
        if standard.is_some() {
            if let Some(old) = &history {
                let rule = if old.from_run {
                    "重算旧候选"
                } else {
                    "引用旧报告，未重读旧附件"
                };
                eprintln!(
                    "复验  {rule} {} · 复用上列套件、策略、参考与原件。",
                    old.path.display()
                );
                eprintln!("更正  1 改为首次比较 · 2 换旧报告 · 3 换旧候选 · o 改输出");
            } else {
                eprintln!("首次比较按 y，复验请选 2 有旧报告 / 3 有旧候选。输入 o 改输出。");
            }
        }
        let Some(answer) = confirm()? else {
            return Ok(None);
        };
        match answer.to_ascii_lowercase().as_str() {
            "y" => break,
            "1" if standard.is_some() => history = None,
            "2" | "3" if standard.is_some() => {
                let Some(old) = select_baseline(answer == "3", &selected, &out)? else {
                    return Ok(None);
                };
                history = Some(old);
            }
            "o" => {
                let mut restricted = roots.clone();
                if let Some(old) = history.as_ref().filter(|o| o.from_run) {
                    restricted.push(&old.path);
                }
                let Some(new) = output(&restricted)? else {
                    return Ok(None);
                };
                out = new;
            }
            _ => return Ok(None),
        }
    }
    let [suite, policy, reference, candidate] = selected.paths;
    let manual = standard.is_none();
    let compare = Compare {
        parallel: Default::default(),
        summary: false,
        answer: None,
        handoff: false,
        batch: standard.map(|(dir, _)| dir),
        suite: manual.then_some(suite),
        policy: manual.then_some(policy),
        reference: manual.then_some(reference),
        candidate: manual.then_some(candidate),
        originals: None,
        out,
        json: None,
        agent: false,
        explain: true,
        no_html: false,
        preview: Preview::None,
        preview_budget_mib: None,
        preview_case: None,
        sample: None,
        confirmed: Some(selected.confirmed),
    };
    Ok(Some(match history {
        None => Command::Compare(compare),
        Some(old) => Command::Recheck {
            previous: (!old.from_run).then(|| old.path.clone()),
            previous_run: old.from_run.then_some(old.path),
            confirmed_previous: Some(old.sha256),
            compare,
        },
    }))
}

fn review_pin() -> Result<Option<String>> {
    ask(
        "外部 SHA-256（独立取得的 review.json 摘要，64 位十六进制，切勿从待验包自行取得）",
        |line| {
            let pin = line.to_ascii_lowercase();
            require(
                crate::format::valid_hash(&pin),
                Code::Schema,
                "独立摘要格式无效",
            )?;
            Ok(pin)
        },
    )
}

fn inspect(with_pin: bool) -> Result<Option<Command>> {
    let Some((dir, count)) = path("离线结果目录（含 review.json）", |root| {
        let file = storage::Root::open(root)?.member("review.json").map_err(|e| {
            e.code.err("无法打开 review.json。请取回完整结果目录。旧版可查看原 HTML 或用原始快照在同一新版重建")
        })?;
        // This untrusted hint only helps select a sample. Inspect performs
        // every consistency, version and range check again on the whole set.
        let bytes = storage::bounded(file, crate::format::MAX_JSON)?;
        let doc: Value = serde_json::from_slice(&bytes)
            .map_err(|_| Code::Schema.err("review.json 无法解析，请找回完整结果"))?;
        doc["cases"]
            .as_array()
            .map(Vec::len)
            .filter(|&n| n > 0)
            .ok_or_else(|| Code::Schema.err("review.json 没有样本明细"))
    })?
    else {
        return Ok(None);
    };
    let mut query = Inspect {
        json: None,
        summary: false,
        cursor: None,
        dir,
        answer: None,
        after: None,
        sample: None,
        all: false,
        agent: false,
        previous: None,
        expect: None,
    };
    eprintln!(
        "只读验包。样本、原件和附件信息均来自历史记录。这次不重读原始图像或数组，不核实当前构建。"
    );
    loop {
        let Some((sample, all)) = ask(
            &format!("原报告序号（1–{count}，回车看整批概况，a 查看全部）"),
            |line| {
                if line.is_empty() || line.eq_ignore_ascii_case("a") {
                    return Ok((None, !line.is_empty()));
                }
                line.strip_prefix('#')
                    .unwrap_or(line)
                    .parse::<usize>()
                    .ok()
                    .filter(|n| (1..=count).contains(n))
                    .map(|n| (Some(n), false))
                    .ok_or_else(|| Code::Schema.err("请输入范围内的序号、a 或留空"))
            },
        )?
        else {
            return Ok(None);
        };
        query.sample = sample;
        query.all = all;
        if with_pin && query.expect.is_none() {
            let Some(pin) = review_pin()? else {
                return Ok(None);
            };
            query.expect = Some(pin);
        }
        loop {
            eprintln!("\n只读  {}", query.dir.display());
            if let Some(n) = query.sample {
                eprintln!("查看  原报告样本 #{n}，退出码仍按整批判定。");
            } else {
                eprintln!("查看  {}", if all { "全部样本" } else { "整批概况" });
            }
            if let Some(expected) = &query.expect {
                eprintln!("外部摘要  将核对 {expected}");
            } else {
                eprintln!("未提供外部摘要，无法确认收到的索引与独立可信副本一致。");
            }
            if let Some(old) = &query.previous {
                eprintln!("旧报告  将核对历史 {}", old.display());
            } else {
                eprintln!(
                    "未提供旧报告，直接按 y 将不核历史，不得宣称恢复。若要同时核对包内 previous.json，输入 y+。"
                );
            }
            eprintln!(
                "e 添加独立取得的 review.json 摘要（--expect） · p 添加复验旧报告（--previous） · s 换样本"
            );
            let Some(answer) = input("确认查看？[y/N]")? else {
                return Ok(None);
            };
            match answer.to_ascii_lowercase().as_str() {
                "y" => return Ok(Some(Command::Inspect(query))),
                "y+" if query.previous.is_none() => {
                    let bundled = query.dir.join("previous.json");
                    if storage::open_file(&bundled).is_err() {
                        eprintln!(
                            "包内没有可读的 previous.json。可按 p 指定复验所用的旧报告，或按 q 取消。"
                        );
                        continue;
                    }
                    query.previous = Some(bundled);
                    return Ok(Some(Command::Inspect(query)));
                }
                "s" => break,
                "e" => {
                    let Some(expected) = review_pin()? else {
                        return Ok(None);
                    };
                    query.expect = Some(expected);
                }
                "p" => {
                    let Some((old, _)) = path(
                        "复验所用的旧报告原文（report.json 或 previous.json）",
                        storage::open_file,
                    )?
                    else {
                        return Ok(None);
                    };
                    query.previous = Some(old);
                }
                _ => return Ok(None),
            }
        }
    }
}

// A CLI value is one literal path. Do not strip quotes or pass it through
// the interactive parser. Repair an invalid field without re-entering others.
fn prefill<T>(
    value: Option<&PathBuf>,
    label: &str,
    check: impl Fn(&Path) -> Result<T>,
) -> Result<Option<(PathBuf, T)>> {
    if let Some(p) = value {
        require(
            p.to_str()
                .is_some_and(|s| !s.is_empty() && !s.contains(char::is_control)),
            Code::UnsafePath,
            "预填路径为空、非 UTF-8 或含控制字符，无法安全显示",
        )?;
        match check(p) {
            Ok(data) => return Ok(Some((p.clone(), data))),
            Err(e) => eprintln!("  {label} · {e}。请重新输入，或按 q 取消。"),
        }
    }
    path(label, check)
}

fn trusted_program(
    role: &str,
    images: &Path,
    value: Option<&PathBuf>,
) -> Result<Option<(PathBuf, String)>> {
    use std::os::unix::fs::PermissionsExt;
    prefill(
        value,
        &format!("{role} · 已审查并获授权的可执行文件（拒绝链接，不填命令）"),
        |p| {
            let file = storage::open_file(p)?;
            require(
                file.metadata()?.permissions().mode() & 0o111 != 0,
                Code::UnsafePath,
                "文件不可执行。请检查可信构建产物及执行权限",
            )?;
            require(
                !p.canonicalize()?.starts_with(images.canonicalize()?),
                Code::UnsafePath,
                "请指定图片材料目录外的可信程序",
            )?;
            crate::capture::fingerprint(p)
        },
    )
}

fn source(read_only: bool) -> Result<u8> {
    eprintln!(
        "\n只看源码不能判断差异。请在授权工作副本接入，保留原工程。\n\
         两端从 job.input 读取同一张原始图像，按项目原有流程预处理，采集真正传给模型的缓冲区。\n\
         Python  将 adapters/python 加入本项目的模块路径，安装项目所需的 NumPy。随包示例另需 Pillow。\n\
         from pixelaudit_capture import Live\n\
         job = Live()\n\
         job.tensor(tensor)  # 紧靠 session.run 前，传入同一个 tensor\n\
         示例    examples/reference.py · adapters/python/pixelaudit_capture.py\n\
         C++     编译时添加 -Iadapters/cpp，使用 C++17。随包示例另需 libpng 与 pkg-config。\n\
         #include <pixelaudit.hpp>\n\
         pixelaudit::Live job;\n\
         job.tensor(input.data(), input.size(), h, w);  // 紧靠 session.Run 或 net.setInput 前\n\
         示例    examples/candidate.cpp · adapters/cpp/pixelaudit.hpp\n\
         无探针的真实消费点与撤销步骤见 docs/V7-SOURCE.md。ONNX Runtime 先确认 CPU 张量，用 job.tensor(tensor) 紧接推理前。\n\
         若归一化在模型内完成，请先确认真正的浮点输入位置。勿用演示数据替代实测。\n\
         可信入口须遵循采集协议。接入完成后可用以下模板预填向导。替换为本机路径和真实宽高，核对两端程序与摘要后再授权。\n\
         下方 guide pair 模板只限定比较对象，不会限制导出。若仅获准采集模型输入，先核实两端实际行为，再用 guide connect。\n\
         ./pixelaudit guide pair --images images --ref-program ./reference --cand-program ./candidate --width 640 --height 640 -o audit\n\
         先查 audit/ref/run.json 和 audit/cand/run.json，再看 audit/report/index.html。若采集失败，请核对报错端和缺少的快照。\n\
         0 本范围通过 · 1 确认差异 · 2 缺证或执行失败，不能放行。接入与复验见 docs/CAPTURE.md。\n\
         到此未执行项目代码，未写入文件。"
    );
    if read_only {
        return Ok(0);
    }
    if !input("已有两个可信入口且获准执行时，输入 pair 继续。回车结束。")?
        .is_some_and(|s| s == "pair")
    {
        return Ok(0);
    }
    pair(None, false)
}

fn connect(form: Option<PathBuf>) -> Result<u8> {
    source(true)?;
    eprintln!(
        "本次只请求两端保存模型输入。旧入口可能额外保存中间阶段，实际接收见 capture-scope.json。"
    );
    let Some(file) = form else {
        return pair(None, true);
    };
    require(
        file.to_str()
            .is_some_and(|name| !name.is_empty() && !name.contains(char::is_control)),
        Code::UnsafePath,
        "表单文件名须为可显示路径",
    )?;
    if !file.try_exists()? {
        // This is the only optional new file before approval. No command,
        // authorization field or path into a received data set is preselected.
        let blank = PairForm {
            images: PathBuf::new(),
            ref_program: PathBuf::new(),
            cand_program: PathBuf::new(),
            width: 0,
            height: 0,
            out: PathBuf::new(),
        };
        storage::save_file(&file, &storage::json(&blank)?)?;
        eprintln!(
            "已新建 {}。填写原图目录、两端程序、实际送模宽高与新输出目录，保存为 JSON。路径相对当前工作目录。取消后保留此表，不会写入授权。",
            file.display()
        );
        if !input("填写完成后按回车读取表单，按 q 取消。")?.is_some_and(|s| s.is_empty())
        {
            return cancelled();
        }
    }
    let fields = loop {
        let bytes = storage::bounded(storage::open_file(&file)?, 64 * 1024)?;
        match storage::parse::<PairForm>(&bytes) {
            Ok(form) => break form,
            Err(e) => {
                eprintln!(
                    "{e}。表单仅接受 images、ref_program、cand_program、width、height、out 六项。"
                );
                if !input("修正表单后按回车重读，按 q 取消。")?.is_some_and(|s| s.is_empty())
                {
                    return cancelled();
                }
            }
        }
    };
    pair(Some(&fields), true)
}

fn pair(form: Option<&PairForm>, connect: bool) -> Result<u8> {
    use clap::Parser;
    use std::ffi::OsString;
    eprintln!("现场采集会在本机启动程序。只接受经过审查的项目入口，切勿运行数据包内程序。");
    let Some((images, files)) = prefill(
        form.map(|f| &f.images)
            .filter(|p| !p.as_os_str().is_empty()),
        "原始 RGB8 PNG 或三通道 JPEG 目录",
        crate::images::paths,
    )?
    else {
        return cancelled();
    };
    let Some((reference, ref_hash)) = trusted_program(
        "参考端",
        &images,
        form.map(|f| &f.ref_program)
            .filter(|p| !p.as_os_str().is_empty()),
    )?
    else {
        return cancelled();
    };
    let Some((candidate, cand_hash)) = trusted_program(
        "候选端",
        &images,
        form.map(|f| &f.cand_program)
            .filter(|p| !p.as_os_str().is_empty()),
    )?
    else {
        return cancelled();
    };
    let dimensions = form
        .map(|f| [f.width, f.height])
        .filter(|wh| crate::format::valid_wh(*wh));
    let mut output = form
        .map(|f| f.out.clone())
        .filter(|p| !p.as_os_str().is_empty());
    let [w, h] = if let Some(wh) = dimensions {
        wh
    } else {
        if form.is_some() {
            eprintln!("预填尺寸不合法，请重新输入。");
        }
        let combine = connect && output.is_none();
        let prompt = if combine {
            "实际送模宽 高 | 新输出目录（例如 640 640 | 我的报告，省略 | 后另填路径）"
        } else {
            "实际送模宽 高（例如 640 640）"
        };
        let Some((wh, out)) = ask(prompt, |line| {
            let (size, dest) = if combine {
                line.split_once('|')
                    .map_or((line, None), |(size, name)| (size, Some(name.trim())))
            } else {
                (line, None)
            };
            let sides: Vec<_> = size.split_whitespace().collect();
            if let [w, h] = sides.as_slice()
                && let (Ok(w), Ok(h)) = (w.parse(), h.parse())
                && crate::format::valid_wh([w, h])
            {
                return Ok((
                    [w, h],
                    dest.filter(|s| !s.is_empty())
                        .map(pasted_path)
                        .map(PathBuf::from),
                ));
            }
            Err(Code::Schema.err("请用空格分隔两个正整数，单边最多 8192"))
        })?
        else {
            return cancelled();
        };
        if combine {
            output = out;
        }
        wh
    };
    let Some((out, ())) = prefill(output.as_ref(), "新输出目录（尚未创建）", |p| {
        storage::check_destination(p, &[&images])
    })?
    else {
        return cancelled();
    };
    eprintln!(
        "将逐图运行两端程序，仅核对 RGB、NCHW、FP32 输入，目标 {w} × {h}，使用通用采集标识。"
    );
    eprintln!(
        "原件  {} · {} 项\n参考  {} · SHA-256 {ref_hash}\n候选  {} · SHA-256 {cand_hash}",
        images.display(),
        files.len(),
        reference.display(),
        candidate.display()
    );
    eprintln!(
        "输出  {} · 包含敏感原始数组与报告，默认每图每端超时 120 秒。",
        out.display()
    );
    if connect {
        eprintln!(
            "仅请求输入。旧程序也可能导出中间图，须事先核准两端行为。范围不明请取消。\n\
             Input-only request. Older producers may export intermediate images. Cancel unless authorized."
        );
    } else {
        eprintln!(
            "未限制生产者导出范围，可能保存中间图。若仅获准采集输入，请取消并先核实两端实际导出范围。\n\
             Exports are unrestricted. Intermediate images may be saved. Cancel unless authorized."
        );
    }
    if !input("仅当两个程序均可信且已获授权，输入 RUN 确认执行。")?.is_some_and(|s| s == "RUN")
    {
        return cancelled();
    }
    // Reuse clap defaults and the regular pair execution/commit boundary.
    // No shell and no interpretation of values as flags.
    let mut values = vec![
        OsString::from("pixelaudit"),
        "pair".into(),
        "--images".into(),
        std::path::absolute(images)?.into_os_string(),
        "--ref-program".into(),
        std::path::absolute(reference)?.into_os_string(),
        "--cand-program".into(),
        std::path::absolute(candidate)?.into_os_string(),
        "--width".into(),
        w.to_string().into(),
        "--height".into(),
        h.to_string().into(),
        "-o".into(),
        std::path::absolute(out)?.into_os_string(),
    ];
    if connect {
        values.extend([OsString::from("--capture-scope"), OsString::from("input")]);
    }
    let mut cli = crate::Cli::try_parse_from(values)
        .map_err(|_| Code::Schema.err("采集参数无效，请检查 pair --help"))?;
    if let Command::Pair(pair) = &mut cli.command {
        pair.confirmed = Some([ref_hash, cand_hash]);
    }
    crate::run(cli.command)
}

// Supported hosts are macOS and Linux. Use absolute names so a leading
// dash stays data, and POSIX single quoting even for the program itself.
// Never put these paths in an HTML payload or a shareable summary.
fn quoted(p: &Path) -> Option<String> {
    let absolute = std::path::absolute(p).ok()?;
    let s = absolute.to_str()?;
    (!s.contains(char::is_control)).then(|| format!("'{}'", s.replace('\'', "'\\''")))
}

struct LocalCommands {
    inspect: Option<String>,
    repeat: String,
    recheck: Option<String>,
}
impl LocalCommands {
    fn from_command(cmd: &Command) -> Option<Self> {
        let cli = quoted(&std::env::current_exe().ok()?)?;
        let c = match cmd {
            Command::Compare(c) | Command::Recheck { compare: c, .. } => c,
            Command::Diff(d) => {
                let file = d.out.as_ref()?.with_extension("next.html");
                let repeat = format!(
                    "{cli} diff {} {} --ref-layout {} --cand-layout {} --atol {} --rtol {} --explain -o {}",
                    quoted(&d.reference)?,
                    quoted(&d.candidate)?,
                    layout_name(d.ref_layout?).to_ascii_lowercase(),
                    layout_name(d.cand_layout?).to_ascii_lowercase(),
                    serde_json::json!(d.atol),
                    serde_json::json!(d.rtol),
                    quoted(&file)?
                );
                return Some(Self {
                    inspect: None,
                    repeat,
                    recheck: None,
                });
            }
            _ => return None,
        };
        let old = match cmd {
            Command::Recheck { previous, .. } => {
                let file = previous
                    .clone()
                    .unwrap_or_else(|| c.out.join("previous.json"));
                format!(" --previous {}", quoted(&file)?)
            }
            _ => String::new(),
        };
        let inspect = format!("{cli} inspect {} --all{old}", quoted(&c.out)?);
        let leaf = c.out.file_name()?.to_str()?;
        let next = quoted(&c.out.with_file_name(format!("{leaf}-next")))?;
        let new_candidate = quoted(&c.out.with_file_name(format!("{leaf}-candidate")))?;
        let (fixed, current) = if let Some(batch) = &c.batch {
            let fixed = format!(
                "--suite {} --policy {} --ref {} --originals {}",
                quoted(&batch.join("suite.json"))?,
                quoted(&batch.join("policy.json"))?,
                quoted(&batch.join("reference"))?,
                quoted(&batch.join("originals"))?
            );
            (fixed, format!("--batch {}", quoted(batch)?))
        } else {
            let fixed = format!(
                "--suite {} --policy {} --ref {}",
                quoted(c.suite.as_ref()?)?,
                quoted(c.policy.as_ref()?)?,
                quoted(c.reference.as_ref()?)?
            );
            let current = format!(
                "{fixed} --cand {} --explain",
                quoted(c.candidate.as_ref()?)?
            );
            (fixed, current)
        };
        let repeat = format!("{cli} compare {current} -o {next}");
        let recheck = format!(
            "{cli} recheck --previous {} {fixed} --cand {new_candidate} --explain -o {next}",
            quoted(&c.out.join("report.json"))?
        );
        Some(Self {
            inspect: Some(inspect),
            repeat,
            recheck: Some(recheck),
        })
    }

    fn print(self, code: u8) {
        eprintln!("以下命令只供本机复制，包含完整路径。请使用未占用的新输出位置。");
        if let Some(command) = self.inspect {
            eprintln!(
                "只读查看全部（单例用 --sample 例号 替换 --all，独立摘要另加 --expect）\n{command}"
            );
        }
        if let Some(command) = self.recheck {
            if code == 2 {
                eprintln!(
                    "本批缺证，不能作为复验基线。补齐材料后按原策略重做比较\n{}",
                    self.repeat
                );
            } else {
                eprintln!(
                    "保留整份结果、套件、策略、参考与已核原件。下次仅需新候选，替换 --cand 后的示例目录，不要改写旧记录。"
                );
                eprintln!("复制复验命令\n{command}");
            }
            eprintln!("打开 index.html 可只看异常、按 #序号 定位或复制脱敏结论交给 Agent。");
        } else {
            eprintln!("复制数组复查命令\n{}", self.repeat);
        }
    }
}

fn cancelled() -> Result<u8> {
    eprintln!("已取消，未写入报告。");
    Ok(0)
}

pub fn run(options: Options) -> Result<u8> {
    let selection = match options.action {
        Some(Action::Start { english }) => return start(english || crate::first_use::english()),
        Some(Action::Pair(form)) => return pair(Some(&form), false),
        Some(Action::Connect { form }) => return connect(form),
        Some(Action::Recheck { report }) => Some(batch(Some(!report))?),
        Some(Action::Inspect) => Some(inspect(true)?),
        None => None,
    };
    let cmd = if let Some(command) = selection {
        command
    } else {
        eprintln!(
            "PixelAudit · 本地核验\n\
         快速查看  guide start · English  guide start --english\n\
         直接进入  guide connect 接入源码 · guide recheck 重算旧候选 · guide inspect 只读验包\n\
         1  还没有数据，生成合成演示\n\
         2  已有两份 NPY，快速比较数组\n\
         3  已有套件、策略和两端记录，正式比较\n\
         4  引导双端采集，授权后运行 · 4i 只看源码接入示例和命令模板后退出\n\
         5  比较标准批次，核对图像原件和两端记录\n\
         5r 重算旧候选 · 5p 引用同版旧报告（旧声明未知）\n\
         6  只读查看结果目录，可指定样本、摘要和旧报告\n\
         6v 已有独立的 review.json 摘要，确认时按 y+ 可同时核对包内旧报告\n\
         已有数据可离线分析，无需 Python 或 Rust。路径可含空格，直接粘贴即可。输入 q 随时取消。"
        );
        let choice = ask("请选择 1–6 或快捷选项", |line| {
            match line.to_ascii_lowercase().as_str() {
                "1" | "2" | "3" | "4" | "4i" | "5" | "6" | "5r" | "5p" | "6v" => {
                    Ok(line.to_ascii_lowercase())
                }
                _ => Err(Code::Schema.err("请输入 1 至 6 或 4i、5r、5p、6v")),
            }
        })?;
        match choice.as_deref() {
            Some("1") => demo()?,
            Some("2") => arrays()?,
            Some("3") => records()?,
            Some("4") => return source(false),
            Some("4i") => return source(true),
            Some("5") => batch(None)?,
            Some("5r") => batch(Some(true))?,
            Some("5p") => batch(Some(false))?,
            Some("6") => inspect(false)?,
            Some("6v") => inspect(true)?,
            _ => None,
        }
    };
    match cmd {
        Some(cmd) => {
            let commands = LocalCommands::from_command(&cmd);
            let code = crate::run(cmd)?;
            if let Some(commands) = commands {
                commands.print(code);
            }
            Ok(code)
        }
        None => cancelled(),
    }
}
