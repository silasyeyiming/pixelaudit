//! A failure is never an approval. Describe only fixed protocol members and
//! flags. Error messages, producer output and command arguments stay private.
use crate::error::{Cause, Code, Error, Failure};
use serde_json::{Value, json};

const LIVE: &str = "保留原构建目录。用 pixelaudit ci --previous 指向同批 report.json，保留同目录 build.json，提供新任务及本次可信程序的独立摘要，重新现场采集。归档不能放行新构建。";
const BUILD_REQUIRED: &str = "任务要求现场构建。用 pixelaudit ci 提供本次提交、任务、可信程序及其独立摘要。快照和只读验包不能放行。";
const OLD: &str =
    "找回原始旧件并核对独立摘要。旧轮缺证先补采，或在新目录仅 compare 当前批次，不作历史结论。";
const MISSING: &str =
    "核对指定输入是否存在、可读。路径含空格或中文时将整个路径作为一个参数，前导短横线用 ./ 前缀。";
const VERSION: &str =
    "用对应的可信旧版只读验包，或用本版从原始记录重建两轮。保留原报告和引擎版本。";

// Explicitly distinguish recovery by the failed boundary, including while
// CI is required. A separate snapshot comparison cannot clear that gate.
fn diagnostic(command: &str, e: &Error) -> (&'static str, &'static str, &'static str) {
    let ci = command == "ci";
    let program = match (command, e.side) {
        ("pair", Some("ref")) => "--ref-program",
        ("pair", Some("cand")) => "--cand-program",
        _ => "--program",
    };
    let previous = if ci {
        "找回同次归档的完整报告和构建凭据。旧轮缺证须重新采集，按审批流程建立新基线，再以新任务复验。"
    } else {
        OLD
    };
    if let Some(cause) = e.cause {
        return match cause {
            Cause::CapturedSuiteRequired => (
                "CAPTURED_SUITE_REQUIRED",
                "--suite",
                "现场采集需要 captured 套件。用 init 从真实原件另建套件，保留原记录。已有 synthetic 合成记录可用 preflight compare 预检。",
            ),
            Cause::SuiteChanged => (
                "SUITE_CHANGED",
                "--suite",
                "复用与旧轮相同的套件原文和样本范围。确需换套件时先审批，再从原始证据重建基线。",
            ),
            Cause::PolicyChanged => (
                "POLICY_CHANGED",
                "--policy",
                "复用旧轮策略原文。确需换策略时先审批并重建两轮，保留原有容差和判定记录。",
            ),
            Cause::ReferenceChanged => (
                "REFERENCE_CHANGED",
                "--ref",
                "找回固定参考的完整原目录并核对 run.json 和附件摘要。重采须经审批另建基线，再以新任务复验，不跨参考比较。",
            ),
            Cause::CandidateReused => (
                "CANDIDATE_REUSED",
                "--cand",
                "重新独立采集本轮候选，使用新的跑次。仅更改 run_id 不能证明重新采集。",
            ),
            Cause::ProducerChanged => (
                "PRODUCER_CHANGED",
                if ci { "--producer" } else { "--cand" },
                "核对候选程序的名称和采集入口。更换入口后重新建立可比基线。",
            ),
            Cause::ScopeChanged => (
                "SCOPE_CHANGED",
                "--previous",
                "核对原件、样本和比较模式。请从原始证据按相同核验范围重新建立两轮。",
            ),
            Cause::CoverageChanged => (
                "COVERAGE_CHANGED",
                "--previous",
                "恢复同一阶段的采集覆盖，再用同版引擎重建两轮。",
            ),
            Cause::EngineChanged => (
                "ENGINE_CHANGED",
                "--previous",
                if ci {
                    "保留原构建及版本。用受信的统一版本重新现场采集并建立经批准的新基线，再用新任务复验。"
                } else {
                    VERSION
                },
            ),
            Cause::PreviousMissing => ("PREVIOUS_MISSING", "--previous", previous),
            Cause::PreviousIncomplete => ("PREVIOUS_INCOMPLETE", "--previous", previous),
            Cause::PreviousInvalid => (
                "PREVIOUS_INVALID",
                "--previous",
                if ci {
                    previous
                } else {
                    "找回未修改的旧件，核对格式、读取权限与独立摘要。无法核实则从可信原始记录重建旧报告。"
                },
            ),
            Cause::PreviousIndexMismatch => (
                "PREVIOUS_INDEX_MISMATCH",
                "review.json",
                "找回同一批次的旧 report.json 和 review.json，核对独立摘要。",
            ),
            Cause::PreviousBuildMissing => (
                "PREVIOUS_BUILD_MISSING",
                "build.json",
                "找回旧 report.json 同次归档的 build.json，核对独立摘要，再用新任务重试。",
            ),
            Cause::PreviousBuildMismatch => (
                "PREVIOUS_BUILD_MISMATCH",
                "build.json",
                "暂停复验。核对同次归档的构建、采集与报告摘要，找回未混用的原件。",
            ),
            Cause::PreviousChangesMismatch => (
                "PREVIOUS_CHANGES_MISMATCH",
                "changes.json",
                "恢复同次归档的原始变化记录，按旧 build.json 核对摘要，勿拼接不同任务的文件。",
            ),
            Cause::JobReused => (
                "JOB_REUSED",
                "--job-id",
                "启动独立的新任务，使用新的任务标识并重新采集候选。",
            ),
            Cause::JobMismatch => (
                "JOB_MISMATCH",
                "--job-id",
                "核对任务标识。Actions 中使用本次 GITHUB_RUN_ID.GITHUB_RUN_ATTEMPT.步骤名，检查运行上下文。",
            ),
            Cause::RevisionMismatch => (
                "REVISION_MISMATCH",
                "--revision",
                "核对实际构建的完整小写提交哈希。在 Actions 中还须匹配本次 GITHUB_SHA。",
            ),
            Cause::ProgramMismatch => (
                "PROGRAM_MISMATCH",
                if ci { "--program-sha256" } else { program },
                "停止使用该程序。向可信构建步骤独立核对本次产物和 SHA-256，再从固定的程序路径重新采集。",
            ),
            Cause::BuildMismatch => (
                "BUILD_MISMATCH",
                "build.json",
                "暂停放行。核对套件、策略、参考、程序与运行上下文，用新任务重新现场采集。",
            ),
            Cause::BuildBound => ("BUILD_BOUND", "--previous", LIVE),
            Cause::ChallengeReused => (
                "CHALLENGE_REUSED",
                "build.json",
                "暂停放行。核对任务隔离和采集环境，用新的任务重新现场采集。",
            ),
            Cause::OutputFull => (
                "OUTPUT_FULL",
                "--out",
                "核对输出盘和临时目录的剩余空间、配额。保留输入与现有结果，在空间充足的新目录重试。",
            ),
            Cause::UnsupportedFormat if e.object == Some("--images") => (
                "UNSUPPORTED_FORMAT",
                "--images",
                "请使用静态 RGB8 PNG（无透明、动画或 EXIF）或 8 位三通道基线或渐进 JPEG。避免转码，保留原件及其摘要。",
            ),
            Cause::UnsupportedFormat => (
                "UNSUPPORTED_FORMAT",
                "array",
                "检查 NPY 1.0、C 顺序、|u1、|i1 或小端 <f4、<f2。保留原始数组及其摘要，使用受支持的采集格式。",
            ),
            Cause::UnsupportedLayout => (
                "UNSUPPORTED_LAYOUT",
                "array",
                "只接受单图三通道 HWC、NCHW 或 NHWC。核实实际形状和通道轴，按原始布局重新采集。",
            ),
            Cause::UnsupportedVersion => (
                "UNSUPPORTED_VERSION",
                "--answer",
                "该入口请显式使用 --answer=3。",
            ),
        };
    }
    let (object, next) = match e.failure {
        Failure::Argument if e.code == Code::UnsafePath => (
            "--out",
            "选择输入目录之外的新输出路径。保留已有输入和输出。",
        ),
        Failure::Argument => (
            "arguments",
            "查看此命令的 --help，检查必需参数和互斥选项。路径以短横线开头时使用 ./ 前缀。",
        ),
        Failure::LayoutAmbiguous => (
            "--layout",
            "通道轴不唯一。核实物理布局，指定 --layout 或分别指定 --ref-layout 和 --cand-layout。",
        ),
        Failure::LayoutConflict => (
            "--layout",
            "布局与形状冲突。核对单图三通道 HWC、NCHW 或 NHWC，不要通过重排使结果通过。",
        ),
        Failure::SameRunId => ("--cand", "用不同跑次独立采集两端，保留原始标识。"),
        Failure::BuildRequired => ("build", BUILD_REQUIRED),
        Failure::CaptureFailed | Failure::InputRead if e.code == Code::SourceMismatch => {
            return (
                "SOURCE_MISMATCH",
                "--images",
                "找回与套件摘要、编码尺寸和方向声明一致的 PNG 或 JPEG 原件后重新采集。",
            );
        }
        Failure::CaptureFailed if e.code == Code::Missing && e.object.is_some() => {
            return ("INPUT_MISSING", program, MISSING);
        }
        Failure::InputRead | Failure::CaptureFailed
            if e.code == Code::Io
                && matches!(
                    e.object,
                    Some("--program" | "--ref-program" | "--cand-program")
                ) =>
        {
            (
                program,
                "核对受信程序路径、读取和执行权限。不要从材料中运行未知文件。",
            )
        }
        Failure::CaptureFailed => (
            program,
            "核对本次受信程序、原图与采集协议，检查权限和采集输出，再从受信入口重新采集。",
        ),
        Failure::CaptureTimeout => (
            program,
            "核对采集程序、资源与超时限制。使用新的输出路径重新采集。",
        ),
        Failure::OutputExists => ("--out", "保留已有结果，改用不存在的新输出路径。"),
        Failure::OutputWrite => (
            "--out",
            "检查父目录、写权限和剩余空间，保留现有结果，改用新路径重试。",
        ),
        Failure::BaselineChanged => return ("BASELINE_INCOMPATIBLE", "--previous", previous),
        Failure::InputRead => match e.code {
            Code::Missing => return ("INPUT_MISSING", "input", MISSING),
            Code::Hash => {
                return (
                    "INPUT_HASH_MISMATCH",
                    "input",
                    "停止使用该输入。核对受信来源保存的摘要，找回未修改的原件。",
                );
            }
            Code::UnsafePath => {
                return (
                    "UNSAFE_PATH",
                    "input",
                    "检查输入目录与常规文件，拒绝符号链接和越界路径。",
                );
            }
            Code::Limit => {
                return (
                    "INPUT_LIMIT",
                    "input",
                    "核对文件、样本和尺寸限制，按约定拆分批次后重试。",
                );
            }
            _ => ("input", "核对指定输入的格式、布局、内容和读取权限。"),
        },
    };
    (e.failure.name(), object, next)
}

fn envelope(command: &str, code: &str, reason: &str, object: &str, next: &str) -> Value {
    let command = match command {
        "compare" | "recheck" | "ci" | "inspect" | "diff" | "pair" | "preflight" => command,
        _ => "unknown",
    };
    let mut out = json!({
        "format":"pixelaudit.answer/3","command":command,"redacted":true,
        "status":"ERROR","exit_code":2,"operation_status":"ERROR","decision":"HOLD",
        "checks":{"build":"NOT_VERIFIED","history":"UNVERIFIED"},
        "error":{"code":code,"reason":reason,"object":object,"can_continue":false},
        "next_step":next
    });
    if command == "inspect" {
        out["read_status"] = json!("ERROR");
    }
    out
}

pub fn failure(command: &str, e: &Error) -> Value {
    let (reason, target, next) = diagnostic(command, e);
    let mut out = envelope(
        command,
        &e.code.to_string(),
        reason,
        e.object.unwrap_or(target),
        next,
    );
    if let Some(side @ ("ref" | "cand")) = e.side {
        out["error"]["side"] = json!(side);
    }
    out
}

pub fn read_failure(reason: &str) -> Value {
    if let Some((code, object)) = crate::inspect::history_member(reason) {
        return envelope(
            "inspect",
            code,
            code,
            object,
            crate::inspect::recovery(reason),
        );
    }
    // Only accept the reader's public tags. Do not forward arbitrary strings,
    // even if a future read path accidentally supplies a parser error.
    let object = match reason {
        "INVALID_ARGUMENT" => "arguments",
        "DIRECTORY_READ" => "directory",
        "BRIEF_MISMATCH" => "PixelAudit.md",
        "BUILD_BOUND" => "build.json",
        "BUILD_REQUIRED" => "build",
        "INVALID_INDEX"
        | "MISSING_INDEX"
        | "UNSUPPORTED_VERSION"
        | "INDEX_MISMATCH"
        | "EXPECT_MISMATCH" => "review.json",
        "EVIDENCE_MISMATCH" | "EVIDENCE_REQUIRED" => "evidence.json",
        "CURSOR_RANGE" => "--after",
        "HISTORY_REQUIRED" | "PREVIOUS_MISMATCH" | "UNEXPECTED_PREVIOUS" => "--previous",
        "SAMPLE_RANGE" => "--sample",
        "DUPLICATE_OR_MISSING_SAMPLE" => "sample",
        "REPORT_MISMATCH" => "report.json",
        "ATTACHMENTS_MISMATCH" => "attachments.json",
        "EXPLAIN_MISMATCH" => "explain.json",
        "CHANGES_MISMATCH" => "changes.json",
        "OUTPUT_LIMIT" => "answer",
        _ => {
            return envelope(
                "inspect",
                "READ_ERROR",
                "READ_ERROR",
                "directory",
                "停止验包。请找回完整原件，核对来源和独立摘要。",
            );
        }
    };
    let next = match reason {
        "BUILD_BOUND" => LIVE,
        "BUILD_REQUIRED" => BUILD_REQUIRED,
        "OUTPUT_LIMIT" => "使用分页或 --sample 单独查询样本，并核对相同的 review 摘要。",
        "MISSING_INDEX" => {
            "找回同批 review.json。旧版归档使用对应的可信版本只读核验，或从原始记录重建。"
        }
        _ => crate::inspect::recovery(reason),
    };
    envelope("inspect", reason, reason, object, next)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classify_low_space_at_the_io_boundary_without_filling_a_disk() {
        for kind in [
            std::io::ErrorKind::StorageFull,
            std::io::ErrorKind::QuotaExceeded,
        ] {
            let e = crate::error::output(std::io::Error::new(kind, "/private/user/input"));
            assert_eq!(e.failure.name(), "OUTPUT_WRITE");
            let doc = failure("ci", &e);
            assert_eq!(doc["error"]["reason"], "OUTPUT_FULL");
            assert_eq!(doc["error"]["object"], "--out");
            assert_eq!(doc["error"]["can_continue"], false);
            assert!(!doc.to_string().contains("/private"));
        }
    }

    #[test]
    fn private_messages_do_not_change_error_categories() {
        let fake = "/private/user/REFERENCE_CHANGED";
        let e = Code::BaselineChanged
            .err(fake)
            .because(Cause::PolicyChanged);
        let doc = failure("recheck", &e);
        assert_eq!(doc["error"]["code"], "BASELINE_CHANGED");
        assert_eq!(doc["error"]["reason"], "POLICY_CHANGED");
        assert!(!doc.to_string().contains(fake));
        let doc = read_failure(fake);
        assert_eq!(doc["error"]["reason"], "READ_ERROR");
        assert!(!doc.to_string().contains(fake));
    }
}
