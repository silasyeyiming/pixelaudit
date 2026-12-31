//! Presentation only. Numeric facts and per-side findings come from the
//! verified stage result. Missing evidence never contributes a zero count.
use crate::{
    Cli,
    error::{Cause, Code, Error, Failure},
    format::{Dtype, Jpeg, JpegCoding, Kind, Layout, Mode, Quantization, STAGES},
    quick::Quick,
    report::{Report, StageResult, Status},
};
use clap::{CommandFactory, FromArgMatches, Parser};
use std::{ffi::OsString, path::Path, sync::OnceLock};

pub const HOME: &str = concat!(
    "PixelAudit CLI ",
    env!("CARGO_PKG_VERSION"),
    "\n",
    "选择一个入口，结果写到新位置。English: --lang en --help\n\n",
    "  暂无数据   ./pixelaudit demo --preview local -o demo\n",
    "  两份数组   ./pixelaudit diff ref.npy cand.npy --explain -o input.html\n",
    "  标准批次   ./pixelaudit compare --batch records -o audit\n\n",
    "参考在前，候选在后。批次练习可将 records 换为 demo/records。\n",
    "0 通过或生成成功    1 发现违规    2 缺证或操作失败，检查状态\n\n",
    "更多命令   ./pixelaudit guide start    详细帮助   ./pixelaudit <命令> --help\n",
    "选项       --lang zh|en    -h, --help    -V, --version\n",
    "接入与复核  init  pair  capture  preflight  probe  recheck  inspect  ci\n"
);
const HOME_EN: &str = concat!(
    "PixelAudit ",
    env!("CARGO_PKG_VERSION"),
    " · Offline input checks\n",
    "Choose one route. Use a fresh output path. 中文: --lang zh --help\n\n",
    "  No data    ./pixelaudit demo --preview local -o demo\n",
    "  Two files  ./pixelaudit diff ref.npy cand.npy --explain -o input.html\n",
    "  Batch      ./pixelaudit compare --batch records -o audit\n\n",
    "Reference first, candidate second. To practice, replace records with demo/records.\n",
    "0 passed or generated    1 violation found    2 incomplete or error, check status\n\n",
    "More routes   ./pixelaudit guide start --english\n",
    "Command help  ./pixelaudit <command> --lang en --help\n",
    "Options       --lang zh|en    -h, --help    -V, --version\n",
    "More tools    init  pair  capture  preflight  probe  recheck  inspect  ci\n"
);

// Determine the help language even if --help precedes --lang. Clap still
// validates the full command. A positional filename following -- is opaque.
pub fn english() -> bool {
    static VALUE: OnceLock<bool> = OnceLock::new();
    *VALUE.get_or_init(|| {
        let mut args = std::env::args_os().skip(1).take_while(|a| a != "--");
        while let Some(arg) = args.next() {
            if arg == "--lang" {
                return args.next().is_some_and(|s| s == "en");
            }
            if let Some(value) = arg.as_encoded_bytes().strip_prefix(b"--lang=") {
                return value == b"en";
            }
        }
        false
    })
}

// Even on parse failures, --lang in front of the verb must not change
// which protocol formats a redacted error. Stop before the verb.
pub fn verb_args() -> impl Iterator<Item = OsString> {
    let mut args = std::env::args_os().skip(1).peekable();
    while let Some(arg) = args.peek() {
        if arg.as_encoded_bytes().starts_with(b"--lang=") {
            args.next();
        } else if arg == "--lang" {
            args.next();
            if args
                .peek()
                .is_some_and(|s| !s.as_encoded_bytes().starts_with(b"-"))
            {
                args.next();
            }
        } else {
            break;
        }
    }
    args
}

pub fn parse() -> clap::error::Result<Cli> {
    if !english() {
        return Cli::try_parse();
    }
    let mut command = Cli::command()
        .override_help(HOME_EN)
        .mut_arg("lang", |arg| {
            arg.help("Display language for first-use messages")
        });
    for (name, text) in [
        (
            "demo",
            "Generate five synthetic comparisons and a reusable records/ batch",
        ),
        (
            "diff",
            "Compare two NPY files in place, reference first. Source identity and color semantics are unchecked",
        ),
        (
            "compare",
            "Check recorded stages against the supplied policy. Keep the output directory intact",
        ),
    ] {
        command = command.mut_subcommand(name, |sub| {
            sub.about(text).after_help("Exit 0 passed or generated, 1 violation found, 2 incomplete or error. Keep private reports local.").mut_args(|arg| {
                let label = match arg.get_id().as_str() {
                    "lang" => "Display language for first-use messages",
                    "reference" => "Reference, always first",
                    "candidate" => "Candidate to compare against the reference",
                    "out" => "New output location. Existing results are never overwritten",
                    "preview" => "Only choose local with permission to embed raw pixels in the report",
                    "preview_case" => "Limit pixel previews to one sample without changing the verdict",
                    "preview_budget_mib" => "Full preview budget in MiB",
                    "batch" => "Folder containing suite.json, policy.json, reference/, candidate/ and originals/",
                    "originals" => "Verify the original files against the suite and both sides",
                    "policy" => "Policy file",
                    "suite" => "Suite file",
                    "layout" => "Physical layout shared by both arrays",
                    "ref_layout" => "Physical layout of the reference",
                    "cand_layout" => "Physical layout of the candidate",
                    "atol" => "Absolute tolerance for floating point arrays",
                    "rtol" => "Relative tolerance based on the absolute reference value",
                    "agent" => "Print a redacted agent brief",
                    "sample" => "Focus on a sample by its one-based report number",
                    "summary" => "Group the batch in a compact machine reply",
                    "answer" => "Versioned evidence query",
                    "json" => "Use --json=2 for machine-readable evidence. Bare --json retains the old contract",
                    "handoff" => "Write a complete handoff directory. Review sensitive details before sharing",
                    "explain" => "Add read-only diagnostic trials without changing the verdict",
                    "no_html" => "Skip HTML generation",
                    _ => return arg,
                };
                arg.help(label)
            })
        });
    }
    Cli::from_arg_matches_mut(&mut command.try_get_matches()?)
}

fn show(english: bool, zh: &'static str, en: &'static str) -> &'static str {
    if english { en } else { zh }
}

fn values(d: &StageResult, en: bool) -> String {
    let name = match crate::audit::numeric(d) {
        "EQUAL" => show(en, "数值完全相同", "Exactly equal"),
        "WITHIN_TOLERANCE" => show(en, "数值不同，在容差内", "Different, within tolerance"),
        "DIFF" => show(en, "数值超差", "Values over tolerance"),
        _ => show(en, "无法逐点比较", "Values unavailable"),
    };
    let pixels = d
        .metrics
        .as_ref()
        .map(|m| m.different_pixels.to_string())
        .unwrap_or_else(|| show(en, "未知", "unknown").into());
    let label = show(en, "超差像素", "Pixels over tolerance");
    let mut text = format!("{name} · {label} {pixels}");
    if let Some(m) = &d.metrics {
        text.push_str(&format!(
            " · {} {}",
            show(en, "最大绝对差", "Max absolute error"),
            m.max_abs
        ));
        if let Some([x, y, c]) = m.max_at_xyc {
            text.push_str(&format!(" @ [{x},{y},{c}]"));
        }
    }
    text
}

fn rules(d: &StageResult, range: Option<&str>, en: bool) -> String {
    let mut lines = Vec::new();
    let both = d.ref_codes.contains(&Code::Range) && d.cand_codes.contains(&Code::Range);
    if let Some(bounds) = range
        && both
    {
        lines.push(format!(
            "{} {bounds} (RANGE)",
            show(en, "双侧超出", "Both sides outside")
        ));
    }
    for (side, codes, shape) in [
        (true, &d.ref_codes, &d.ref_shape),
        (false, &d.cand_codes, &d.cand_shape),
    ] {
        let label = if side {
            show(en, "参考端", "Reference")
        } else {
            show(en, "候选端", "Candidate")
        };
        if codes.contains(&Code::Nonfinite) {
            lines.push(
                show(
                    en,
                    if side {
                        "参考端含非有限值 (NONFINITE)"
                    } else {
                        "候选端含非有限值 (NONFINITE)"
                    },
                    if side {
                        "Nonfinite reference (NONFINITE)"
                    } else {
                        "Nonfinite candidate (NONFINITE)"
                    },
                )
                .into(),
            );
        }
        if range.is_none() {
            continue;
        }
        if codes.iter().any(|c| c.evidence()) || shape.is_none() {
            let gap = if shape.is_some() && d.quantization_missing(usize::from(!side)) {
                show(en, "缺量化参数", " missing quantization")
            } else {
                show(en, "缺证", " evidence missing")
            };
            lines.push(
                format!("{label}{} {}", gap, crate::codes(codes))
                    .trim_end()
                    .to_owned(),
            );
        } else if codes.is_empty() {
            lines.push(format!("{label}{}", show(en, "符合输入规则", " compliant")));
        }
        if !both && codes.contains(&Code::Range) {
            lines.push(format!(
                "{label}{} {} (RANGE)",
                show(en, "超出", " outside"),
                range.unwrap_or_default()
            ));
        }
        for code in codes
            .iter()
            .filter(|c| !c.evidence() && !matches!(c, Code::Range | Code::Nonfinite))
        {
            lines.push(format!("{label} {code}"));
        }
    }
    if range.is_none() {
        lines.push(
            show(
                en,
                "未核原件、色序或策略值域",
                "Source, color order and policy range unchecked",
            )
            .into(),
        );
    }
    if d.metrics.is_none() && !d.codes.is_empty() {
        lines.push(crate::codes(&d.codes));
    }
    lines.join(" · ")
}

fn interval([lo, hi]: [f64; 2]) -> String {
    fn edge(x: f64) -> String {
        if x == 0. {
            "0".into()
        } else if (1e-6..1e21).contains(&x.abs()) {
            x.to_string()
        } else {
            format!("{x:e}")
        }
    }
    format!("[{},{}]", edge(lo), edge(hi))
}

fn type_name(dtype: Dtype) -> &'static str {
    match dtype {
        Dtype::F32 => "float32",
        Dtype::U8 => "uint8",
        Dtype::F16 => "float16",
        Dtype::I8 => "int8",
    }
}

fn requirement(r: &Report, bounds: &str) -> String {
    let input = r.policy.input();
    let dtype = type_name(input.dtype);
    let layout = match input.layout {
        Layout::Nchw => "NCHW",
        Layout::Nhwc => "NHWC",
        Layout::Hwc => "HWC",
    };
    format!(
        "policy/{} · {dtype} · {layout} · RGB · {bounds}",
        r.policy.schema
    )
}

fn jpeg_label(jpeg: Jpeg, en: bool) -> String {
    let coding = match jpeg.coding {
        JpegCoding::Baseline => show(en, "基线", "baseline"),
        JpegCoding::Progressive => show(en, "渐进式", "progressive"),
    };
    let [w, h] = jpeg.encoded_wh;
    let orientation = jpeg
        .exif_orientation
        .map(|v| v.to_string())
        .unwrap_or_else(|| show(en, "无方向标签", "absent").to_owned());
    format!("JPEG {coding} · {w}×{h} · EXIF {orientation}")
}

fn jpeg_notes(r: &Report, index: usize, en: bool, notes: &mut Vec<String>) {
    let Some(jpeg) = r.cases[index].jpeg else {
        return;
    };
    notes.push(format!(
        "{} {}",
        show(en, "套件", "Suite"),
        jpeg_label(jpeg, en)
    ));
    if let Some(original) = r.originals.as_ref().and_then(|o| o.cases.get(index)) {
        if let Some(observed) = original.jpeg {
            let status = match original.jpeg_match {
                Some(true) => "MATCH",
                Some(false) => "MISMATCH",
                None => "UNKNOWN",
            };
            notes.push(format!(
                "{} {} · {status}",
                show(en, "原件", "Original"),
                jpeg_label(observed, en)
            ));
        }
        if let Some(name) = serde_json::json!(original.reason).as_str() {
            notes.push(name.to_owned());
        }
    } else {
        notes.push(
            show(
                en,
                "未另核 JPEG 原件",
                "JPEG original not separately checked",
            )
            .into(),
        );
    }
    notes.push(show(
        en,
        "原件核验按编码方向，不自动旋转 EXIF 或应用 ICC。两端解码像素另核。",
        "Original checks use encoded orientation without EXIF rotation or ICC transforms. Captured pixels are separate evidence.",
    ).into());
}

fn quant_label(q: Option<Quantization>, en: bool) -> String {
    q.map(|q| format!("scale {} · zero_point {}", q.scale, q.zero_point))
        .unwrap_or_else(|| show(en, "未声明", "Not supplied").to_owned())
}

fn typed_input(d: &StageResult, en: bool, lines: &mut Vec<String>) {
    if let Some(types) = d.observed_dtypes {
        let [left, right] = types.map(|t| t.map(type_name).unwrap_or(show(en, "未知", "unknown")));
        lines.push(format!("{left} → {right}"));
        if types == [Some(Dtype::I8); 2] {
            lines.push(
                show(
                    en,
                    "INT8 有符号原码逐值精确比较",
                    "Signed INT8 codes compared exactly",
                )
                .into(),
            );
        }
    }
    if let Some(q) = d.quantization {
        let expected = quant_label(q.expected, en);
        let statuses = [q.ref_status, q.cand_status].map(|s| serde_json::json!(s));
        let mut facts = vec![format!(
            "{} {expected}",
            show(en, "每张量量化策略", "Per-tensor policy")
        )];
        for (label, status, actual) in [
            (show(en, "参考", "Reference"), &statuses[0], q.reference),
            (show(en, "候选", "Candidate"), &statuses[1], q.cand),
        ] {
            facts.push(format!(
                "{label} {} · {}",
                status.as_str().unwrap_or("UNKNOWN"),
                quant_label(actual, en)
            ));
        }
        if let Some(x) = q.dequantized_max_abs {
            facts.push(format!(
                "{} {x}",
                show(
                    en,
                    "反量化最大绝对差（仅诊断）",
                    "Dequantized max error (diagnostic only)"
                )
            ));
        } else {
            facts.push(show(en, "反量化试算不可用", "Dequantization unavailable").into());
        }
        lines.push(facts.join(" · "));
    }
}

// Never interpolate user IDs, paths or producer text into a fallback page.
pub struct Opening {
    pub status: Status,
    pub number: Option<usize>,
    pub lines: [[String; 3]; 2],
}
impl Opening {
    pub fn quick(q: &Quick) -> Self {
        Self {
            status: q.status,
            number: None,
            lines: [false, true].map(|en| {
                [
                    values(&q.result, en),
                    {
                        let mut notes = vec![rules(&q.result, None, en)];
                        if q.ref_dtype.extended() || q.cand_dtype.extended() {
                            notes.push(format!("{} → {}",type_name(q.ref_dtype),type_name(q.cand_dtype)));
                            if q.ref_dtype == Dtype::I8 && q.cand_dtype == Dtype::I8 {
                                notes.push(show(en,"INT8 有符号原码逐值精确比较","Signed INT8 codes compared exactly").into());
                            }
                        }
                        notes.join(" · ")
                    },
                    show(
                        en,
                        "先核对参考顺序和采集点，需要定位过程时再采集分阶段记录。",
                        "Check reference order and capture points. Collect stage records to trace the discrepancy.",
                    )
                    .into(),
                ]
            }),
        }
    }

    pub fn batch(r: &Report, focus: Option<&str>) -> Self {
        let n = focus
            .and_then(|id| r.cases.iter().position(|c| c.id == id))
            .or_else(|| crate::review::action_index(r))
            .unwrap_or(0);
        let Some(c) = r.cases.get(n) else {
            return Self {
                status: r.status,
                number: None,
                lines: [false, true].map(|en| {
                    [
                        show(en, "无样本", "No samples").into(),
                        crate::codes(&r.errors),
                        String::new(),
                    ]
                }),
            };
        };
        let d = &c.stages.model_input;
        let bounds = interval(r.policy.input().value_range);
        Self {
            status: r.status,
            number: Some(n + 1),
            lines: [false, true].map(|en| {
                let mut notes = vec![];
                typed_input(d, en, &mut notes);
                jpeg_notes(r, n, en, &mut notes);
                if !r.errors.is_empty() {
                    notes.push(format!(
                        "{} {}",
                        show(en, "批次错误", "Batch errors"),
                        crate::codes(&r.errors)
                    ));
                }
                for stage in STAGES {
                    let s = c.stages.get(stage);
                    if s.status == Status::Incomplete {
                        notes.push(format!(
                            "{} {} {}",
                            stage.name(),
                            show(en, "缺证", "missing evidence"),
                            crate::codes(&s.codes)
                        ));
                    }
                }
                if r.mode == Mode::Input {
                    notes.push(show(en, "未核上游阶段", "Upstream stages unchecked").into());
                } else if c.stages.resized.status == Status::Skip {
                    notes.push(show(en, "未查可选缩放阶段", "Optional resize skipped").into());
                }
                if r.scope == Kind::Synthetic {
                    notes.push(show(en, "合成样本", "Synthetic sample").into());
                }
                if d.codes.contains(&Code::Range) {
                    notes.push(
                        show(
                            en,
                            "请核对模型归一化规则和采集位置",
                            "Check normalization rules and capture points",
                        )
                        .into(),
                    );
                }
                notes.push(show(en, "模型效果未测", "Model effects untested").into());
                let mut checked = rules(d, Some(&bounds), en);
                if r.policy.schema == 2 {
                    checked = format!("{} · {}", requirement(r, &bounds), checked);
                }
                [values(d, en), checked, notes.join(" · ")]
            }),
        }
    }

    pub fn print(&self) {
        let n = self
            .number
            .map(|i| format!(" · #{} {}", i, show(english(), "模型输入", "model input")))
            .unwrap_or_default();
        eprintln!("{} / {}{n}", self.status.name(), self.status.exit());
        for text in &self.lines[usize::from(english())] {
            if !text.is_empty() {
                eprintln!("{text}");
            }
        }
    }

    pub fn fallback(&self) -> String {
        let mut html = format!(
            "<strong>{} / {}</strong>",
            self.status.name(),
            self.status.exit()
        );
        for (i, lang) in ["zh-CN", "en"].iter().enumerate() {
            let title = self
                .number
                .map(|n| format!("#{} {} · ", n, show(i == 1, "模型输入", "Model input")))
                .unwrap_or_default();
            let line = self.lines[i]
                .join(" · ")
                .replace('&', "&amp;")
                .replace('<', "&lt;")
                .replace('>', "&gt;");
            html.push_str(&format!("<p lang=\"{lang}\">{title}{line}</p>"));
        }
        html
    }
}

pub fn english_report(r: &Report, counts: &crate::analysis::Counts, path: &Path, with_html: bool) {
    eprintln!(
        "Samples {} · passed {} · confirmed violations {} · incomplete {} · both {}",
        counts.total,
        counts.passed,
        counts.confirmed_diff,
        counts.incomplete,
        counts.incomplete_with_diff
    );
    if let Some(originals) = &r.originals {
        eprintln!(
            "Original files verified {}/{} · extra {}",
            originals.cases.iter().filter(|c| c.verified()).count(),
            originals.cases.len(),
            originals.extra
        );
    } else {
        eprintln!("No separate originals directory was verified.");
    }
    for (i, c) in r.cases.iter().enumerate() {
        eprintln!(
            "#{} {} · first conflict {} · model input {}",
            i + 1,
            c.status.name(),
            c.first_diff.map(|k| k.name()).unwrap_or("—"),
            c.final_input.name()
        );
        for stage in STAGES {
            let s = c.stages.get(stage);
            if !s.codes.is_empty() {
                eprintln!(
                    "  {} {} · ref [{}] · cand [{}]",
                    stage.name(),
                    crate::codes(&s.codes),
                    crate::codes(&s.ref_codes),
                    crate::codes(&s.cand_codes)
                );
            }
        }
    }
    eprintln!("{}", path.join("report.json").display());
    if with_html {
        eprintln!("Open {}", path.join("index.html").display());
    }
}

pub fn english_error(e: &Error, is_diff: bool) {
    let side = match e.object {
        Some("ref") => "Reference · ",
        Some("cand") => "Candidate · ",
        _ => "",
    };
    let help = match e.failure {
        _ if e.cause == Some(Cause::UnsupportedVersion) => {
            "UNSUPPORTED_VERSION · Read the archive with its trusted original CLI, or recompute both runs from the original records."
        }
        _ if is_diff
            && matches!(
                e.cause,
                Some(Cause::UnsupportedFormat | Cause::UnsupportedLayout)
            ) =>
        {
            "Export a C-order NPY 1.0 copy with the actual HWC, NCHW or NHWC layout. Use uint8, int8 or little-endian float16 or float32."
        }
        Failure::OutputExists if is_diff => {
            "File already exists. Keep it and retry with -o input-new.html."
        }
        Failure::OutputExists => "Output already exists. Preserve it and retry with a new path.",
        Failure::OutputWrite => "Check permissions, available space and the output directory.",
        Failure::LayoutAmbiguous | Failure::LayoutConflict => {
            "Verify the actual channel axis before using --layout or --ref-layout and --cand-layout."
        }
        Failure::SameRunId => "Capture each side separately. Each run must have its own ID.",
        Failure::InputRead if is_diff => {
            "Check both paths, permissions and NPY 1.0 format. Quote spaces and prefix leading hyphens with ./"
        }
        Failure::InputRead if e.code == Code::Hash => {
            "Checksum mismatch. Recover a trusted, unchanged copy before retrying."
        }
        Failure::InputRead => {
            "Check input paths and permissions. Restore missing records from the same batch."
        }
        Failure::BaselineChanged => {
            "The baseline changed. Rebuild both runs with the same engine and policy."
        }
        Failure::CaptureTimeout | Failure::CaptureFailed => {
            "Check the authorized capture program and its output. Retry in a new directory."
        }
        Failure::BuildRequired => "Use ci with a verified build record.",
        Failure::Argument => "Check the command's --help for required and conflicting options.",
    };
    eprintln!(
        "ERROR / 2 · {side}{} · {}. No valid verdict.\n{help}",
        e.code,
        e.failure.name()
    );
}

// Human-only recovery tips. Parse failures requested by a protocol client
// have already been handled on their original output channel.
pub fn usage_error() {
    let verb = verb_args().next();
    match verb.as_deref().and_then(|v| v.to_str()) {
        Some("diff") => {
            if english() {
                eprintln!("Quote spaces and prefix leading hyphens with ./");
            } else {
                eprintln!("路径含空格请加引号，文件名以 - 开头用 ./。");
            }
            eprintln!(
                "  ./pixelaudit diff './ref data.npy' ./-cand.npy --explain -o input-new.html"
            );
        }
        Some("compare") => eprintln!(
            "{}\\n  ./pixelaudit compare --batch records -o audit",
            show(
                english(),
                "指定一份完整批次和新输出目录。练习时可用 demo/records。",
                "Choose a complete batch and a new output directory. Try demo/records for practice."
            )
        ),
        Some("demo") => eprintln!(
            "{}\\n  ./pixelaudit demo --preview local -o demo",
            show(
                english(),
                "请为合成演示指定新目录。",
                "Choose a new directory for the synthetic demo."
            )
        ),
        _ => {}
    }
}
