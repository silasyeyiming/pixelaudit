//! Capability discovery. No Output, subprocess, gate or cross-side scan.
use crate::{
    AnswerVersion, capture, compare,
    error::{Cause, Code, Failure, Result, require},
    format::{Capacity, ENGINE, Kind, Layout, MAX_ARRAY, Mode, Suite},
    images, npy, storage,
};
use clap::{Args, Subcommand};
use serde_json::{Value, json};
use std::{
    io::Write,
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
};

#[derive(Args)]
#[command(
    after_help = "pixelaudit preflight diff ref.npy cand.npy\npixelaudit preflight compare --batch records --answer=3\npixelaudit preflight pair --images images --width 640 --height 640 --full\npixelaudit preflight capture --suite suite.json --images images"
)]
pub struct Options {
    /// --json=2 只读预检，不作正式判定
    #[arg(long, global=true, require_equals=true, conflicts_with="answer", value_parser=clap::value_parser!(u8).range(2..=2))]
    pub json: Option<u8>,
    /// --answer=3 输出脱敏能力检查，不作业务判定
    #[arg(long, global=true, require_equals=true, value_parser=crate::only_three)]
    pub answer: Option<AnswerVersion>,
    #[command(subcommand)]
    target: Option<Target>,
}

#[derive(Subcommand)]
enum Target {
    /// 核两份 NPY 头、长度、摘要和物理布局，不改值或比较数值
    Diff {
        reference: PathBuf,
        candidate: PathBuf,
        #[arg(long,value_enum,conflicts_with_all=["ref_layout","cand_layout"])]
        layout: Option<Layout>,
        #[arg(long, value_enum)]
        ref_layout: Option<Layout>,
        #[arg(long, value_enum)]
        cand_layout: Option<Layout>,
    },
    /// 检查声明、附件、来源与逐端规范，不比较两端像素
    Compare {
        #[arg(long,conflicts_with_all=["suite","policy","reference","candidate","originals"])]
        batch: Option<PathBuf>,
        #[arg(long, required_unless_present = "batch")]
        suite: Option<PathBuf>,
        #[arg(long, required_unless_present = "batch")]
        policy: Option<PathBuf>,
        #[arg(long = "ref", required_unless_present = "batch")]
        reference: Option<PathBuf>,
        #[arg(long = "cand", required_unless_present = "batch")]
        candidate: Option<PathBuf>,
        #[arg(long)]
        originals: Option<PathBuf>,
    },
    /// 解码全部原件并预算容量。可选程序只读指纹，绝不启动
    Pair {
        #[arg(long)]
        images: PathBuf,
        #[arg(long, default_value_t = 640)]
        width: usize,
        #[arg(long, default_value_t = 640)]
        height: usize,
        #[arg(long)]
        full: bool,
        /// 请求只导出输入。实际用量按已核回执另计
        #[arg(long, value_enum, conflicts_with = "full")]
        capture_scope: Option<capture::CaptureScope>,
        /// 只读检查拟用的新输出路径，省略时输出盘空间未知
        #[arg(short, long)]
        out: Option<PathBuf>,
        #[arg(long)]
        ref_program: Option<PathBuf>,
        #[arg(long)]
        cand_program: Option<PathBuf>,
    },
    /// 按 captured 套件核对原件字节与编码尺寸。可选程序只读指纹
    Capture {
        #[arg(long)]
        images: PathBuf,
        #[arg(long)]
        suite: PathBuf,
        #[arg(long)]
        program: Option<PathBuf>,
    },
}

const DIFF: &str =
    "NPY 1.0，C 顺序，|u1、|i1 或小端 <f4、<f2，单图三通道 HWC、NHWC 或 NCHW。原值比较，允许负值。";
const RECORDS: &str = "套件、策略、独立双端记录。旧策略为 RGB NCHW <f4 且在 [0,1]。策略 2 还可声明 NHWC、FP16、INT8 与自定义值域，INT8 原码精确比较。完整模式另需 BGR HWC |u1 解码与画布及实测几何，resized 可选。";
const LIVE: &str = "静态 RGB8 PNG，无 EXIF、动画或透明。8 位三通道 JPEG (.jpg/.jpeg)，基线或渐进，按编码方向读取，不自动转向。仅用已获授权、可读取 CPU 数组并遵守采集协议的程序。";
const BACKUP: &str = "保留原件和 dtype。用 diff 原值核对或显式声明输入策略，禁止裁剪。Fortran 顺序请按原类型重采连续的 CPU 快照。转为 PNG 只建立新来源。";

fn program(path: Option<&Path>, name: &'static str) -> Result<Option<String>> {
    let Some(p) = path else { return Ok(None) };
    let file = storage::open_file(p).map_err(|e| e.object(name))?;
    let meta = file.metadata()?;
    require(
        capture::executable(p, meta.mode()),
        Code::Io,
        "采集程序不可执行",
    )
    .map_err(|e| e.object(name))?;
    require(
        meta.len() <= MAX_ARRAY as u64,
        Code::Limit,
        "预检程序超过 256 MiB",
    )
    .map_err(|e| e.object(name))?;
    // Hash this one opened file. A subsequent live capture rechecks its own entry.
    let bytes = storage::bounded(file, MAX_ARRAY).map_err(|e| e.object(name))?;
    Ok(Some(storage::sha(&bytes)))
}

fn array(path: &Path, hint: Option<Layout>, side: &'static str) -> Result<Value> {
    let bytes = storage::open_file(path)
        .and_then(|f| storage::bounded(f, MAX_ARRAY))
        .map_err(|e| e.object(side))?;
    let mut out = json!({"sha256":storage::sha(&bytes),"bytes":bytes.len(),"dtype":npy::descriptor(&bytes),
        "layout":null,"shape":null,"choices":[],"reason":null});
    match npy::checked_header(&bytes) {
        Ok((dtype, shape)) => {
            let choices: Vec<_> = npy::candidates(&shape).collect();
            out["dtype"] = json!(dtype);
            out["shape"] = json!(shape);
            out["choices"] = json!(choices);
            match hint {
                _ if choices.is_empty() => out["reason"] = json!("UNSUPPORTED_LAYOUT"),
                Some(l) if !choices.contains(&l) => out["reason"] = json!("LAYOUT_CONFLICT"),
                Some(l) => out["layout"] = json!(l),
                None if choices.len() == 1 => out["layout"] = json!(choices[0]),
                None => out["reason"] = json!("LAYOUT_AMBIGUOUS"),
            }
        }
        Err(e) => {
            out["reason"] = json!(match e.cause {
                Some(Cause::UnsupportedFormat) => "UNSUPPORTED_FORMAT",
                Some(Cause::UnsupportedLayout) => "UNSUPPORTED_LAYOUT",
                _ if e.code == Code::Limit => "INPUT_LIMIT",
                _ => "INVALID_NPY",
            })
        }
    }
    Ok(out)
}

fn evaluate(t: Option<Target>) -> Result<(&'static str, Value, &'static str)> {
    // A valid file set still cannot take a disabled snapshot route.
    if matches!(t, Some(Target::Pair { .. } | Target::Compare { .. })) {
        crate::require_snapshot_allowed()?;
    }
    match t {
        None => Ok((
            "capabilities",
            json!({"ready":true}),
            "按材料选择 preflight diff、compare、pair 或 capture。",
        )),
        Some(Target::Diff {
            reference,
            candidate,
            layout,
            ref_layout,
            cand_layout,
        }) => {
            let a = array(&reference, layout.or(ref_layout), "ref")?;
            let b = array(&candidate, layout.or(cand_layout), "cand")?;
            let ready = a["reason"].is_null()
                && b["reason"].is_null()
                && ["shape", "layout", "dtype"].iter().all(|k| a[k] == b[k]);
            let next = if ready {
                "可用 diff 核数值。尚未检查有限性、来源或通道语义。"
            } else {
                "核对头、原始 dtype、形状和物理布局。有歧义时逐端指定 --ref-layout 与 --cand-layout。不同布局不要直接对齐。"
            };
            Ok(("diff", json!({"ready":ready,"ref":a,"cand":b}), next))
        }
        Some(Target::Compare {
            batch,
            suite,
            policy,
            reference,
            candidate,
            originals,
        }) => {
            let doc = if let Some(dir) = batch {
                let [s, p, r, c, o] = crate::batch_paths(&dir).map_err(|e| e.object("--batch"))?;
                compare::preflight::records([&s, &p, &r, &c], Some(&o))?
            } else if let (Some(s), Some(p), Some(r), Some(c)) =
                (suite, policy, reference, candidate)
            {
                compare::preflight::records([&s, &p, &r, &c], originals.as_deref())?
            } else {
                return Err(Code::Schema
                    .err("请提供 --batch 或四项输入")
                    .at(Failure::Argument));
            };
            let next = if doc["ready"] == true {
                "可运行 compare 获取正式判定。尚未计算双端差异。"
            } else {
                "按样本序号与阶段核对原记录并补齐证据。使用 compare 保存正式结论，预检不能放行。"
            };
            Ok(("compare", doc, next))
        }
        Some(Target::Pair {
            images,
            width,
            height,
            full,
            capture_scope,
            out,
            ref_program,
            cand_program,
        }) => {
            let target = [width, height];
            let bytes = Capacity::input_file(target).map_err(|e| e.object("target_wh"))?;
            let (suite, budget, largest_png) =
                images::plan(&images, target, !full, bytes).map_err(|e| e.object("--images"))?;
            if let Some(path) = &out {
                storage::check_destination(path, &[&images])?;
            }
            let mode = if full { Mode::Full } else { Mode::Input };
            let space = capture::space::Space::plan(
                &images,
                largest_png,
                out.as_deref(),
                &suite,
                &budget,
                mode,
            )?;
            let a = program(ref_program.as_deref(), "--ref-program")?;
            let b = program(cand_program.as_deref(), "--cand-program")?;
            let next = if space.ready() {
                "配额、回执、报告和程序自用量另计。旧端可能忽略采集请求，完整用量按 resized 等于画布估算。程序摘要只供比对，核实授权后才运行 pair。"
            } else {
                "必需快照与临时文件的估计空间不足。保留检查范围，核对输出盘、临时盘和配额后重试。"
            };
            Ok((
                "pair",
                with_originals(
                    json!({"ready":space.ready(),"mode":mode,"capture_scope":capture_scope,"space":space,
                "suite_sha256":storage::sha(&storage::json(&suite)?),"capacity":budget,
                "ref_program_sha256":a,"cand_program_sha256":b}),
                    &suite,
                ),
                next,
            ))
        }
        Some(Target::Capture {
            images,
            suite,
            program: exe,
        }) => {
            let (suite, digest) =
                storage::read_json::<Suite>(&suite).map_err(|e| e.object("--suite"))?;
            suite.validate().map_err(|e| e.object("--suite"))?;
            require(
                suite.kind == Kind::Captured,
                Code::Schema,
                "现场采集需要 captured 套件。用 init 从真实原件另建套件，已有 synthetic 合成记录可用 preflight compare 预检。",
            )
            .map_err(|e| e.because(Cause::CapturedSuiteRequired).object("--suite"))?;
            let paths = capture::inputs(&images, &suite).map_err(|e| e.object("--images"))?;
            for sample in &suite.cases {
                let bytes = storage::open_file(&paths[&sample.id])
                    .and_then(|file| storage::bounded(file, MAX_ARRAY))
                    .map_err(|e| e.object("--images"))?;
                require(
                    storage::sha(&bytes) == sample.source_sha256
                        && images::matches(sample, &bytes).map_err(|e| e.object("--images"))?,
                    Code::SourceMismatch,
                    "原件或尺寸与套件不同",
                )
                .map_err(|e| e.object("--images"))?;
            }
            Ok((
                "capture",
                with_originals(
                    json!({"ready":true,"samples":suite.cases.len(),"suite_sha256":digest,
                "program_sha256":program(exe.as_deref(),"--program")?}),
                    &suite,
                ),
                "原件与套件一致。核实授权、程序及 CPU 读取边界后才运行 capture。",
            ))
        }
    }
}

pub(crate) fn with_originals(mut detail: Value, suite: &Suite) -> Value {
    let count = suite.cases.iter().filter(|c| c.jpeg.is_some()).count();
    if count != 0 {
        detail["jpeg_samples"] = json!(count);
    }
    detail
}

pub(crate) fn extended(detail: &Value) -> bool {
    detail.get("jpeg_samples").is_some()
        || detail.get("model_input").is_some()
        || ["ref", "cand"].iter().any(|&side| {
            let value = &detail[side];
            ["<f2", "|i1"]
                .iter()
                .any(|&t| value["dtype"] == t || value["dtypes"].get(t).is_some())
        })
}

impl Options {
    pub fn run(self) -> Result<u8> {
        let (profile, detail, next) = evaluate(self.target)?;
        let ready = detail["ready"] == true;
        let code = if ready { 0 } else { 2 };
        let doc = json!({"format":crate::answer3::FORMAT,"redacted":true,"command":"preflight",
            "engine_version":ENGINE,"operation_status":"OK","profile":profile,
            "status":if ready{"SUPPORTED"}else{"NEEDS_ATTENTION"},"exit_code":code,
            "formal_verdict":false,"programs_executed":false,"detail":detail,
            "requirements":{"diff":DIFF,"compare":RECORDS,"live":LIVE},"fallback":BACKUP,"next_step":next});
        if self.json.is_some() {
            return Ok(crate::emit_agent(&crate::machine::envelope(doc), code));
        }
        if self.answer.is_some() && extended(&detail) {
            return Err(crate::machine::unsupported());
        }
        if self.answer.is_some() {
            return Ok(crate::emit_agent(&doc, code));
        }
        let mut out = std::io::stdout().lock();
        writeln!(
            out,
            "只读预检 · {profile} · {} · 不执行采集程序，不作正式判定",
            doc["status"].as_str().unwrap()
        )?;
        writeln!(
            out,
            "diff · {DIFF}\ncompare · {RECORDS}\npair / capture · {LIVE}\n{BACKUP}"
        )?;
        if profile != "capabilities" {
            writeln!(out, "{detail}")?;
        }
        writeln!(out, "{next}")?;
        Ok(code)
    }
}
