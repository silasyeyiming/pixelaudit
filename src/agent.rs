//! Shared, bounded projection for stdout and the offline handoff. Only copy
//! typed facts: IDs, producer metadata, paths and diagnostic text stay local.
use crate::{
    analysis::{Counts, Focus, Index},
    error::Code,
    format::{Mode, STAGES, Stage},
    quick::Quick,
    report::{CaseResult, Changes, Report, Status},
    storage,
};
use serde_json::{Value, json};

const FORMAT: &str = "pixelaudit.agent/1";
const MAX_CASES: usize = 3;
const INPUT_ONLY: &str = "仅核验模型输入。需要核验前序步骤时补采完整记录。";

pub(crate) fn scope_limit(r: &Report) -> &'static str {
    if r.scope == crate::format::Kind::Synthetic {
        "合成记录仅供演示。同端连续性、跨阶段传播和模型效果均未核。"
    } else {
        "同端连续性、跨阶段传播和模型效果均未核。"
    }
}

fn scope_note(base: &str, rtol: f64, incomplete: bool) -> String {
    let mut note = base.to_owned();
    if rtol > 0. {
        note.push_str(
            "相对容差下，全局最大绝对误差位置可能合格。超差位置看 first_at_xyc 和 peak_region。",
        );
    }
    if incomplete {
        note.push_str("形状来自声明。错源或无效附件不能跨端比较，另一侧可单独违反约定。");
    }
    note
}

fn command_name(command: &str) -> &str {
    match command {
        "diff" | "compare" | "recheck" => command,
        _ => "unknown",
    }
}

pub fn error(command: &str, code: &str) -> Value {
    let reason = code;
    let (code, step) = match code {
        "LAYOUT_AMBIGUOUS" => (
            "INVALID_ARGUMENT",
            "通道轴不唯一。核实实际布局后分别指定 --ref-layout 与 --cand-layout，或使用共同的 --layout。",
        ),
        "LAYOUT_CONFLICT" => (
            "INVALID_ARGUMENT",
            "声明布局与数组形状冲突。请核实实际通道轴，再用相符的布局声明。",
        ),
        "SAME_RUN_ID" => (
            "INPUT_READ",
            "两端 run_id 相同。请用不同跑次独立采集，禁止仅改名或复用同一份记录。",
        ),
        "BUILD_REQUIRED" => (
            "INPUT_READ",
            "该任务要求提供本次构建证据。请用 ci 现场采集，不能用快照代替。",
        ),
        "INPUT_READ" => (code, "核对输入文件、格式、布局声明和读取权限。"),
        "OUTPUT_EXISTS" => (code, "保留原有输出，换用不存在的新路径。"),
        "OUTPUT_WRITE" => (code, "检查输出父目录、写权限和剩余空间，改用新路径重试。"),
        "BASELINE_CHANGED" => (
            code,
            "核实旧报告与基线。现场记录用 ci --previous，基线已变则重新 compare。跨版本用可信旧版只读验包或从原始记录同版重建两轮。",
        ),
        _ => (
            "INVALID_ARGUMENT",
            "查看该命令的 --help，核对参数和互斥选项。",
        ),
    };
    let mut value = json!({
        "format": FORMAT, "command": command_name(command), "scope": "unknown",
        "status": "ERROR", "exit_code": 2, "error": {"code": code},
        "next_step": step, "redacted": true,
    });
    if matches!(
        reason,
        "LAYOUT_AMBIGUOUS" | "LAYOUT_CONFLICT" | "SAME_RUN_ID" | "BUILD_REQUIRED"
    ) {
        value["error"]["reason"] = json!(reason);
    }
    value
}

pub fn quick(q: &Quick) -> Value {
    let d = &q.result;
    let step = if d.codes.contains(&Code::Shape) || d.codes.contains(&Code::Abi) {
        "核对两端实际形状、类型和布局。不要重排或拉伸数组来消除差异。"
    } else if d.codes.contains(&Code::Nonfinite) {
        "按两侧错误码核对非有限值及其产生位置，重新采集原始数组。"
    } else if !q.compatible_candidate_orders.is_empty() {
        "相容排列仅是假设。用同源色卡核对两端实际通道顺序，保留原判定。"
    } else if q.status == Status::Pass {
        "仅数组在约定容差内。需要核验处理过程时，补充同源分阶段记录。"
    } else {
        "核实原件与采集位置，再用同源分阶段记录追踪差异。"
    };
    let (atol, rtol) = q.effective_tolerances();
    json!({
        "format": FORMAT, "command": "diff", "scope": "arrays",
        "status": q.status, "exit_code": q.exit_code, "redacted": true,
        "scope_note": scope_note("仅比较数组，不能证明同源、色序含义、根因或哪端正确。", rtol, false),
        "next_step": step,
        "ref_layout": q.ref_layout, "cand_layout": q.cand_layout,
        "ref_dtype": q.ref_dtype, "cand_dtype": q.cand_dtype,
        "ref_shape": d.ref_shape, "cand_shape": d.cand_shape,
        "atol": atol, "rtol": rtol, "comparable": d.metrics.is_some(),
        "numeric":crate::audit::numeric(d),
        "codes": d.codes, "ref_codes": d.ref_codes, "cand_codes": d.cand_codes,
        "metrics": d.metrics, "first_at_xyc": q.first_at_xyc,
        "focus": q.analysis.as_ref().map(|s| Focus::new(q.first_at_xyc, s)),
        "compatible_candidate_orders": q.compatible_candidate_orders,
    })
}

/// Offer the next observation, never an automatic attribution or a fix.
pub fn case_step(c: &CaseResult, mode: Mode) -> &'static str {
    if c.errors.contains(&Code::OriginalInvalid) {
        if c.jpeg.is_some() {
            return "按套件 ID 找回未改动的 JPEG，核对编码尺寸、EXIF 方向和两端实际解码记录。";
        }
        return "原件保管人按套件 ID 找回唯一、未改动且可解码的 PNG，核对尺寸与两端来源后再比较。";
    }
    if c.errors.contains(&Code::SourceMismatch) {
        return "隔离错源记录，核对两端实际读取的原件与套件绑定。确认同源前不得作差。";
    }
    if c.errors.contains(&Code::CaseSet) {
        return "核对套件和两端样本集合，找回缺侧记录。不要用另一端的记录代替。";
    }
    if c.errors.contains(&Code::GeometryInvalid) {
        return "核对实测缩放尺寸和四边补齐量是否与画布、快照一致，保留其余实测证据。";
    }
    if c.status == Status::Incomplete {
        if c.errors.contains(&Code::Hash) || c.errors.contains(&Code::UnsafePath) {
            return "隔离存疑附件，向原采集端核实文件与摘要。不要改写清单。";
        }
        if c.stages.model_input.codes.contains(&Code::Missing) {
            let input = &c.stages.model_input;
            if input.ref_shape.is_some()
                && input.cand_shape.is_some()
                && (input.quantization_missing(0) || input.quantization_missing(1))
            {
                return "补采缺侧实际使用的每张量 scale 和 zero_point。保留原码比较，禁止按另一端推填。";
            }
            return "找回缺侧实际送模张量，保留其他阶段的有效证据。";
        }
        if c.stages.decoded.codes.contains(&Code::Missing) {
            return "核对缺侧解码快照及其附件摘要，保留其余实测证据。";
        }
        if c.stages.letterbox.codes.contains(&Code::Missing) {
            if mode == Mode::Input {
                return "按侧找回清单中已声明的补边附件。当前策略只检查模型输入。";
            }
            // A missing metric can also mean a shape mismatch. A geometry
            // gap alone never implies that a declared file went unread.
            let missing_geometry = [c.ref_geometry, c.cand_geometry]
                .into_iter()
                .any(|v| v.is_none_or(|g| g.evidence == crate::format::Evidence::Derived));
            return if missing_geometry {
                "补齐缺侧实测几何，核对缩放尺寸和四边距。另按附件核验状态处理文件缺口。"
            } else {
                "按侧找回缺失的补边画布附件，保留已核实的记录。"
            };
        }
        return "按阶段和两侧错误码补齐有效证据，再用原策略核验。";
    }
    if let Some(stage) = c.first_diff {
        let codes = &c.stages.get(stage).codes;
        if codes.contains(&Code::Abi) {
            if stage == Stage::ModelInput
                && c.stages
                    .model_input
                    .quantization
                    .is_some_and(|q| q.reference != q.expected || q.cand != q.expected)
            {
                return "核对两端实际类型及每张量 scale 和 zero_point 与策略的差别，按原码保留数值判定。";
            }
            return "核实该阶段两端的实际类型、布局和通道声明。";
        }
        if codes.contains(&Code::Nonfinite) || codes.contains(&Code::Range) {
            return "按两侧错误码检查非有限值或值域违规，追溯其产生位置。";
        }
        return match stage {
            Stage::Decoded => "用同一原件核对解码器、图像方向和通道设置。",
            Stage::Resized => "核对实际缩放尺寸、取整和插值规则，再检查四边补齐量。",
            Stage::Letterbox if c.stages.resized.status == Status::Skip => {
                "核对有效宽高和四边补齐量。需要核验缩放时补采缺侧快照。"
            }
            Stage::Letterbox => "核对四边补齐量、内容放置位置和画布填充值。",
            Stage::ModelInput if codes.contains(&Code::Shape) => {
                "核对送模张量的实际形状和策略指定的目标尺寸。"
            }
            Stage::ModelInput if mode == Mode::Input => {
                "核对两端实际送模张量。需定位时补采同源中间阶段。"
            }
            Stage::ModelInput if c.stages.resized.status == Status::Skip => {
                "核对送模前的通道与归一化。若需验证缩放，补采缺侧缩放快照。"
            }
            Stage::ModelInput => "对照画布与实际送模张量，检查布局、通道和归一化。",
        };
    }
    if mode == Mode::Input {
        INPUT_ONLY
    } else if c.stages.resized.status == Status::Skip {
        "缩放快照未成对比较。需要核验该阶段时补齐缺侧快照。"
    } else {
        "保存原件、策略和参考记录，供同条件复验。"
    }
}

// Reserve one place for each observed class, including a case with both
// missing evidence and a confirmed difference. Fill in report order.
fn representatives(r: &Report) -> Vec<usize> {
    let mut chosen = Vec::with_capacity(MAX_CASES);
    for (status, diff) in [
        (Status::Incomplete, true),
        (Status::Incomplete, false),
        (Status::Diff, true),
    ] {
        if let Some(i) = r
            .cases
            .iter()
            .position(|c| c.status == status && c.first_diff.is_some() == diff)
        {
            chosen.push(i);
        }
    }
    for (i, c) in r.cases.iter().enumerate() {
        if chosen.len() == MAX_CASES {
            break;
        }
        if c.status != Status::Pass && !chosen.contains(&i) {
            chosen.push(i);
        }
    }
    chosen.sort_unstable();
    chosen
}

pub fn original(o: &crate::originals::Original) -> Value {
    let mut original = json!({"verified":o.verified(),"decoded":o.decoded,"wh":o.wh,"size_match":o.size_match,
       "suite_match":o.suite_match,"ref_match":o.ref_match,"cand_match":o.cand_match,"reason":o.reason});
    if let Some(jpeg) = o.jpeg {
        original["jpeg"] = json!(jpeg);
        original["jpeg_match"] = json!(o.jpeg_match);
    }
    original
}
pub fn originals(r: &Report) -> Value {
    let (verified, failed, extra) = r
        .originals
        .as_ref()
        .map(|o| {
            let verified = o.cases.iter().filter(|c| c.verified()).count();
            (verified, o.cases.len() - verified, o.extra)
        })
        .unwrap_or_default();
    json!({"requested":r.originals.is_some(),"verified":verified,"failed":failed,"extra":extra})
}

fn item(r: &Report, i: usize, changes: Option<&Changes>, index: &Index<'_>) -> Value {
    let c = &r.cases[i];
    let mut entry = json!({
        "sample": i + 1, "status": c.status,
        "first_diff": c.first_diff, "last_match_before": c.last_match_before,
        "final_input": c.final_input, "errors": c.errors, "stages": c.stages,
        "ref_geometry": c.ref_geometry, "cand_geometry": c.cand_geometry,
        "focus": index.focus(&c.id), "next_step": case_step(c, r.mode),
        "checks":index.audit.checks(i,c),
    });
    if let Some(jpeg) = c.jpeg {
        entry["jpeg"] = json!(jpeg);
    }
    if let Some(a) = &r.originals {
        entry["original"] = original(&a.cases[i]);
    }
    if !index.trials.guided {
        index.trials.attach(i, &mut entry);
    }
    if let Some(changes) = changes {
        entry["change"] = json!(changes.cases[i].change);
    }
    entry
}

// The sample patch is bound to the original report order, never the
// browser's display order. Selecting a pass omits every anomaly.
fn patch(
    r: &Report,
    i: usize,
    changes: Option<&Changes>,
    index: &Index<'_>,
    abnormal: usize,
) -> Value {
    let mut patch = json!({"selected_sample":i+1,"cases":[item(r,i,changes,index)],
        "omitted_cases":abnormal-usize::from(r.cases[i].status!=Status::Pass)});
    // The guide displays trials automatically but the legacy batch copy
    // stays minimal. Explicitly handing off one sample opts in to its trial.
    if index.trials.guided {
        index.trials.bind(&mut patch);
        index.trials.attach(i, &mut patch["cases"][0]);
    }
    patch
}
pub fn selection(r: &Report, i: usize, changes: Option<&Changes>, index: &Index<'_>) -> Value {
    patch(
        r,
        i,
        changes,
        index,
        r.cases.len() - Counts::from_report(r).passed,
    )
}
pub fn handoffs(r: &Report, changes: Option<&Changes>, index: &Index<'_>) -> Vec<Value> {
    let n = r.cases.len() - Counts::from_report(r).passed;
    (0..r.cases.len())
        .map(|i| patch(r, i, changes, index, n))
        .collect()
}
pub fn selected(summary: &Value, patch: Value) -> Value {
    let mut selected = summary.clone();
    if let (Some(base), Value::Object(current)) = (selected.as_object_mut(), patch) {
        base.extend(current);
    }
    selected
}
pub fn project(
    command: &str,
    r: &Report,
    bytes: &[u8],
    changes: Option<&Changes>,
    build_bound: bool,
    index: &Index<'_>,
) -> Value {
    let counts = Counts::from_report(r);
    let selected = representatives(r);
    let omitted = counts.total - counts.passed - selected.len();
    let step = if r.originals.as_ref().is_some_and(|o| o.extra > 0) {
        "原件保管人核对套件和原件目录，多余项需单独隔离后再交付。"
    } else if !r.errors.is_empty() {
        "核对套件和两端样本集合，处理缺项或多项。保留已有判定。"
    } else if counts.incomplete > 0 && counts.confirmed_diff > 0 {
        "保留已确认差异，隔离不可比记录并补齐证据，再用原策略核验。"
    } else if let Some(&i) = selected.first() {
        case_step(&r.cases[i], r.mode)
    } else if changes.is_some() && !build_bound {
        "仅复验了快照。需要验证本次构建时，使用可信的现场采集与构建记录。"
    } else if r.mode == Mode::Input {
        INPUT_ONLY
    } else {
        "保存正式报告、套件、策略和参考记录，供同条件复验。"
    };
    let cases: Vec<_> = selected
        .into_iter()
        .map(|i| item(r, i, changes, index))
        .collect();
    let mut skipped = json!({});
    for stage in STAGES {
        skipped[stage.name()] = json!(
            r.cases
                .iter()
                .filter(|c| c.stages.get(stage).status == Status::Skip)
                .count()
        );
    }
    // Existing archivers verify the original build-bound agent/1 note
    // byte-for-byte. The review view carries the extra scope details.
    let prefix = if build_bound { "" } else { scope_limit(r) };
    let note = scope_note(
        &format!("{prefix}首差是最早有证据的差异，不能单独证明根因或哪端正确。跳过的阶段未判定。"),
        r.policy.rtol,
        counts.incomplete > 0,
    );
    let mut result = json!({
        "format": FORMAT, "command": command_name(command), "scope": r.scope,
        "status": r.status, "exit_code": r.exit_code, "redacted": true,
        "scope_note": note,
        "next_step": step, "mode": r.mode, "target_wh": r.policy.target_wh,
        "atol": r.policy.atol, "rtol": r.policy.rtol, "build_bound": build_bound,
        "report_sha256": storage::sha(bytes), "summary": counts, "skipped": skipped,
        "errors": r.errors, "cases": cases, "omitted_cases": omitted,
        "error_counts":index.audit.errors(&r.cases),
        "attachments":index.audit.summary(),"attachments_sha256":index.audit.digest,
    });
    if let Some(input) = r.policy.model_input {
        result["model_input"] = json!(input);
    }
    if r.originals.is_some() {
        result["originals"] = originals(r);
    }
    if !index.trials.guided {
        index.trials.bind(&mut result);
    }
    if let Some(changes) = changes {
        for kind in ["resolved", "persistent", "new", "unchanged", "unverified"] {
            result["changes"][kind] =
                json!(changes.cases.iter().filter(|c| c.change == kind).count());
        }
        // Bind only checked identities. An arbitrary display string cannot
        // be laundered through the handoff as a historical fingerprint.
        if crate::format::valid_hash(&changes.previous_sha256)
            && changes.current_sha256 == storage::sha(bytes)
            && let Some(digest) = index
                .changes_sha256
                .as_ref()
                .filter(|s| crate::format::valid_hash(s))
        {
            result["previous_sha256"] = json!(changes.previous_sha256);
            result["current_sha256"] = json!(changes.current_sha256);
            result["changes_sha256"] = json!(digest);
        }
        result["environment_change_count"] = json!(changes.environment_changes.len());
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::report::Change;
    use std::path::Path;

    fn report(fixture: &str) -> Report {
        let path = format!("tests/golden/expected/A-{fixture}.json");
        serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap()
    }

    // A saved report by itself contains no per-stage spatial profiles.
    fn empty_index() -> Index<'static> {
        Index::new(Path::new("."))
    }

    #[test]
    fn incompatible_bytes_have_no_invented_measurements() {
        let (q, ..) = crate::quick::diff(
            Path::new("tests/golden/A/data/resized.npy"),
            Path::new("tests/golden/B/data/resized.npy"),
            [None; 2],
            0.25,
            0.5,
            None,
        )
        .unwrap();
        let v = quick(&q);
        assert_eq!(v["codes"], json!(["SHAPE"]));
        assert_eq!(v["atol"], 0.);
        assert_eq!(v["rtol"], 0.);
        assert_eq!(v["comparable"], false);
        assert!(v["metrics"].is_null() && v["first_at_xyc"].is_null() && v["focus"].is_null());
        assert!(!v.to_string().contains(&q.ref_sha256));
    }

    #[test]
    fn mixed_batch_keeps_three_distinct_kinds_and_full_counts() {
        let mut r = report("D-full");
        let pass = report("C-full").cases.remove(0);
        let diff = report("B-full").cases.remove(0);
        let missing = report("E-full").cases.remove(0);
        let both = r.cases.remove(0);
        r.cases = vec![pass, diff.clone(), diff.clone(), diff, missing, both];
        for (i, c) in r.cases.iter_mut().enumerate() {
            c.id = format!("private-{i}");
        }
        let bytes = storage::json(&r).unwrap();
        let v = project("compare", &r, &bytes, None, false, &empty_index());
        assert_eq!(v["report_sha256"], storage::sha(&bytes));
        assert_eq!(v["status"], "INCOMPLETE");
        assert_eq!(
            v["summary"],
            json!({
                "total": 6, "passed": 1, "incomplete": 2, "confirmed_diff": 4,
                "input_diff": 4, "incomplete_with_diff": 1,
            })
        );
        assert_eq!(v["omitted_cases"], 2);
        let cases = v["cases"].as_array().unwrap();
        assert_eq!(
            cases.iter().map(|c| &c["sample"]).collect::<Vec<_>>(),
            [2, 5, 6]
        );
        assert_eq!(cases[0]["first_diff"], "resized");
        assert_eq!(cases[0]["last_match_before"], "decoded");
        assert_eq!(cases[0]["ref_geometry"]["resized_wh"][1], 360);
        assert_eq!(cases[0]["cand_geometry"]["resized_wh"][1], 359);
        assert_eq!(cases[1]["errors"], json!(["MISSING"]));
        assert_eq!(cases[2]["stages"]["resized"]["status"], "SKIP");
        assert_eq!(cases[2]["final_input"], "DIFF");
        assert_eq!(
            cases[2]["stages"]["model_input"]["metrics"]["different_pixels"],
            640
        );
        for secret in [
            "private-",
            "bands-719",
            "vector-maker",
            "strict-full",
            "rounding=",
        ] {
            assert!(!v.to_string().contains(secret));
        }
    }

    #[test]
    fn archive_keeps_build_bound_agent_v1_scope_note() {
        let mut r = report("C-full");
        r.policy.rtol = 0.;
        let raw = storage::json(&r).unwrap();
        let note = "首差是最早有证据的差异，不能单独证明根因或哪端正确。跳过的阶段未判定。";
        let bound = project("compare", &r, &raw, None, true, &empty_index());
        assert_eq!(bound["scope_note"], note);
        let snapshot = project("compare", &r, &raw, None, false, &empty_index());
        assert_eq!(snapshot["scope_note"], format!("{}{note}", scope_limit(&r)));
    }

    #[test]
    fn batch_error_does_not_invent_a_bad_sample() {
        let mut r = report("C-full");
        r.errors.push(Code::CaseSet);
        r.status = Status::Incomplete;
        r.exit_code = 2;
        let v = project(
            "compare",
            &r,
            &storage::json(&r).unwrap(),
            None,
            false,
            &empty_index(),
        );
        assert_eq!(v["status"], "INCOMPLETE");
        assert_eq!(v["errors"], json!(["CASE_SET"]));
        assert_eq!(v["summary"]["passed"], 1);
        assert_eq!(v["summary"]["confirmed_diff"], 0);
        assert!(!v["next_step"].as_str().unwrap().contains("已确认差异"));
        assert_eq!(v["cases"], json!([]));
        assert_eq!(v["omitted_cases"], 0);
    }

    #[test]
    fn distinguish_skipped_optional_stage_from_already_verified() {
        let mut r = report("C-full");
        let c = &mut r.cases[0];
        c.first_diff = Some(Stage::Letterbox);
        assert!(!case_step(c, r.mode).contains("补采"));
        c.stages.resized = report("D-full").cases.remove(0).stages.resized;
        assert!(case_step(c, r.mode).contains("补采"));
        let r = report("D-input");
        let v = project(
            "compare",
            &r,
            &storage::json(&r).unwrap(),
            None,
            false,
            &empty_index(),
        );
        assert_eq!(
            v["skipped"],
            json!({
                "decoded": 1, "resized": 1, "letterbox": 1, "model_input": 0,
            })
        );
        assert_eq!(v["cases"][0]["first_diff"], "model_input");
        assert!(v["cases"][0]["last_match_before"].is_null());
    }

    #[test]
    fn recheck_counts_survive_redaction_and_empty_anomaly_list() {
        let r = report("C-full");
        let bytes = storage::json(&r).unwrap();
        let changes = Changes {
            schema: 1,
            previous_sha256: "private-previous".into(),
            current_sha256: storage::sha(&bytes),
            cases: vec![Change {
                id: r.cases[0].id.clone(),
                change: "resolved",
            }],
            environment_changes: vec!["private-setting".into()],
        };
        let v = project("recheck", &r, &bytes, Some(&changes), false, &empty_index());
        assert_eq!(v["cases"], json!([]));
        assert_eq!(
            v["changes"],
            json!({
                "resolved": 1, "persistent": 0, "new": 0, "unchanged": 0, "unverified": 0,
            })
        );
        assert_eq!(v["environment_change_count"], 1);
        assert_eq!(v["build_bound"], false);
        assert!(!v.to_string().contains("private-"));
        assert!(!v.to_string().contains("bands-719"));
    }

    #[test]
    fn errors_never_echo_text_or_offer_a_verdict() {
        let v = error("private-command", "private-input.npy");
        assert_eq!(v["status"], "ERROR");
        assert_eq!(v["exit_code"], 2);
        assert_eq!(v["error"]["code"], "INVALID_ARGUMENT");
        assert!(v.get("summary").is_none());
        assert!(!v.to_string().contains("private-"));
        let v = error("compare", "BUILD_REQUIRED");
        assert_eq!(v["error"]["code"], "INPUT_READ");
        assert!(v["next_step"].as_str().unwrap().contains("本次构建"));
    }
}
