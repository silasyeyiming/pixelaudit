//! A bounded view of this comparison. Never reopen inputs, infer a verdict
//! from the trials, or copy IDs, user paths or free-text metadata to stdout.
use crate::{
    agent,
    analysis::{Counts, Index},
    error::{Code, Result},
    format::{Kind, STAGES, Stage},
    report::{Changes, Report, Status},
    review, storage,
};
use serde_json::{Value, json};

const FORMAT: &str = "pixelaudit.answer/1";
const EXCEPTIONS: usize = 8;
const PER_CHANGE: usize = 32;

pub struct Context<'a> {
    pub command: &'static str,
    pub report: &'a Report,
    pub report_bytes: &'a [u8],
    pub review_bytes: &'a [u8],
    pub changes: Option<&'a Changes>,
    pub changes_bytes: Option<&'a [u8]>,
    pub analysis: &'a Index<'a>,
    pub previous_run: bool,
    pub evidence_sha256: &'a str,
}

/// The caller supplies protocol codes only. Never surface the underlying
/// filesystem message, child process output, or unparsed command line.
pub fn failure(command: &str, code: &str, reason: &str, side: Option<&str>) -> Value {
    let command = match command {
        "compare" | "recheck" | "pair" => command,
        _ => "unknown",
    };
    let next = match reason {
        "CAPTURE_TIMEOUT" => json!("核实超时侧的程序、资源和时限，再从可信入口重新采集。"),
        "CAPTURE_FAILED" => json!("检查失败侧的可信采集入口及其输出格式，再重新采集。"),
        "BASELINE_CHANGED" => {
            json!("核实旧报告与同版基线。跨版本请用对应的可信旧版只读验包，或从两轮原始材料重建。")
        }
        _ => agent::error(command, reason)["next_step"].clone(),
    };
    let mut error = json!({"code":code,"reason":reason});
    if let Some(side @ ("ref" | "cand")) = side {
        error["side"] = json!(side);
    }
    json!({"format":FORMAT,"command":command,"redacted":true,"status":"ERROR","exit_code":2,
        "error":error,"next_step":next})
}

fn changes_page(changes: &Changes) -> Value {
    let mut groups = json!({});
    // changes_from checks IDs against the report and emits in report order.
    // The sample number is never a position in an input manifest.
    for kind in review::KINDS {
        let mut samples = vec![];
        let mut total = 0;
        for (i, row) in changes.cases.iter().enumerate() {
            if row.change == kind {
                total += 1;
                if samples.len() < PER_CHANGE {
                    samples.push(i + 1);
                }
            }
        }
        groups[kind] = json!({"total":total,"returned":samples.len(),
            "remaining":total-samples.len(),"samples":samples});
    }
    groups
}

fn exception(c: &Context<'_>, i: usize) -> Value {
    let case = &c.report.cases[i];
    let checks = c.analysis.audit.checks(i, case);
    let mut entry = json!({
        "sample":i+1,"status":case.status,"first_diff":case.first_diff,
        "final_input":case.final_input,"issues":{},
    });
    for stage in STAGES {
        let d = case.stages.get(stage);
        if d.codes.is_empty() {
            continue;
        }
        let check = &checks[stage.name()];
        let mut issue = json!({"numeric":check["numeric"]});
        // The audit retains failed attachments even if the formal report
        // quarantined that side for a source mismatch before comparing it.
        for (key, label) in [("evidence", "evidence"), ("contract", "violations")] {
            for side in ["ref", "cand", "pair"] {
                let codes = &check[key][side];
                if codes.as_array().is_some_and(|v| !v.is_empty()) {
                    issue[label][side] = codes.clone();
                }
            }
        }
        // VALUE belongs to the pair. The attachment audit intentionally
        // keeps this numeric fact separate from the contract groups.
        if d.codes.contains(&Code::Value) {
            let pair = &mut issue["violations"]["pair"];
            if let Some(codes) = pair.as_array_mut() {
                codes.push(json!(Code::Value));
            } else {
                *pair = json!([Code::Value]);
            }
        }
        if let Some(metrics) = &d.metrics {
            issue["different_elements"] = json!(metrics.different_elements);
            issue["different_pixels"] = json!(metrics.different_pixels);
            issue["max_abs"] = json!(metrics.max_abs);
            issue["max_at_xyc"] = json!(metrics.max_at_xyc);
        }
        if let Some(declared) = check.get("declared") {
            for side in ["ref", "cand"] {
                if declared[side].is_object() {
                    issue["declared"][side] = declared[side].clone();
                }
            }
            issue["required"] = json!(
                crate::facts::expected(&c.report.policy, stage)
                    .map(|v| v.as_str().unwrap_or_default().to_owned())
                    .join(" ")
            );
        }
        entry["issues"][stage.name()] = issue;
        if let Some(doc) = &c.analysis.trials.doc {
            let trials = &doc["cases"][i];
            match stage {
                Stage::Letterbox => entry["padding_trial"] = trials["padding"]["status"].clone(),
                Stage::ModelInput => entry["fp16_trial"] = trials["fp16"]["status"].clone(),
                _ => (),
            }
        }
    }
    entry
}

fn next_step(r: &Report, counts: &Counts, live: bool) -> String {
    if !r.errors.is_empty() {
        return "核对套件、原件及两端样本集合，处理缺项和多项，保留已确认的问题。".into();
    }
    if let Some((i, case)) = r
        .cases
        .iter()
        .enumerate()
        .find(|(_, c)| c.status == r.status)
        && case.status != Status::Pass
    {
        let mut next = format!("#{} {}", i + 1, agent::case_step(case, r.mode));
        if counts.incomplete > 0 && counts.confirmed_diff > 0 {
            if let Some(abi) = r.cases.iter().position(|row| {
                STAGES
                    .iter()
                    .any(|&s| row.stages.get(s).codes.contains(&Code::Abi))
            }) {
                next.push_str(&format!("核对 #{} 的接口声明。", abi + 1));
            }
            next.push_str("同时处理已确认违规，再按原策略复验。");
        }
        return next;
    }
    if r.scope == Kind::Synthetic {
        return "合成样本仅供练习。请用真实原件和同源记录另行核验。".into();
    }
    if live {
        return "保留两端现场采集凭据，部署前另核本次构建。".into();
    }
    if r.originals.is_none() {
        return "补充 --originals 核验原件，另行验证实际部署构建。".into();
    }
    "保留策略、原件和记录，部署前另核本次构建。".into()
}

// emit_agent writes the same compact UTF-8 encoding followed by one LF.
const LINE_BYTES: usize = 4096;

fn fits(doc: &Value) -> bool {
    doc.to_string().len() < LINE_BYTES
}

// Keep the active first page a prefix of whole observations. Never truncate
// JSON or split one exception across pages. Counts and digests stay intact.
fn prefix(group: &mut Value, key: &str, size: usize) {
    let values = group[key].as_array_mut().expect("constructed page");
    values.truncate(size);
    let returned = values.len();
    group["returned"] = json!(returned);
    group["remaining"] = json!(group["total"].as_u64().unwrap() - returned as u64);
}

fn compact_page(out: &Value) -> Option<Value> {
    let mut page = out.clone();
    page["where"] = json!("report.json, attachments.json, evidence.json");
    page["scope_note"] = json!("首差不证明根因。未核同端连续性、模型效果与部署。");
    if fits(&page) {
        return Some(page);
    }
    // Shorten human guidance before shortening the list. 'inspect' is a
    // complete, digest-bound continuation at the root of every success.
    page["next_step"] = json!("inspect");
    page["scope_note"] = json!("不判根因");
    page["where"] = json!("report.json");
    if fits(&page) {
        return Some(page);
    }
    // A whole-valued JSON number can use integer notation without rounding.
    // No transformation of the input, tolerances or stored reports.
    for item in page["exceptions"]["items"].as_array_mut().unwrap() {
        for stage in item["issues"].as_object_mut().unwrap().values_mut() {
            if let Some(n) = stage.get("max_abs").and_then(Value::as_f64)
                && (0.0..=9_007_199_254_740_991.0).contains(&n)
                && n.fract() == 0.0
            {
                stage["max_abs"] = json!(n as u64);
            }
        }
    }
    if fits(&page) {
        return Some(page);
    }
    // These optional trial labels duplicate explain.json, which the
    // archive pins. Retain every formal issue and all measurements.
    let mut has_trials = false;
    for item in page["exceptions"]["items"].as_array_mut().unwrap() {
        let row = item.as_object_mut().unwrap();
        for key in ["padding_trial", "fp16_trial"] {
            has_trials |= row.remove(key).is_some();
        }
    }
    if !has_trials {
        return None;
    }
    page["where"] = json!("explain.json");
    fits(&page).then_some(page)
}

fn bounded(mut out: Value) -> Result<Value> {
    loop {
        if fits(&out) {
            return Ok(out);
        }
        if let Some(short) = compact_page(&out) {
            return Ok(short);
        }
        let count = out["exceptions"]["items"].as_array().unwrap().len();
        if count > 1 {
            prefix(&mut out["exceptions"], "items", count - 1);
            continue;
        }
        // Protect the first exception. Prefer fair category prefixes to
        // dropping a category or its counter when ordinal lists are large.
        let Some(groups) = out.get_mut("changes").and_then(Value::as_object_mut) else {
            break;
        };
        let max = groups
            .values()
            .map(|g| g["samples"].as_array().unwrap().len())
            .max()
            .unwrap_or(0);
        if max == 0 {
            break;
        }
        for group in groups.values_mut() {
            prefix(group, "samples", max - 1);
        }
    }
    // Fail closed on a future schema whose mandatory fields no longer fit.
    Err(Code::Limit.err("短答超出字节预算。请在新目录用普通比较或分阶段短答。"))
}

pub fn project(c: Context<'_>) -> Result<Value> {
    let r = c.report;
    let counts = Counts::from_report(r);
    let total = counts.total - counts.passed;
    let items: Vec<_> = r
        .cases
        .iter()
        .enumerate()
        .filter(|(_, case)| case.status != Status::Pass)
        .take(EXCEPTIONS)
        .map(|(i, _)| exception(&c, i))
        .collect();
    let mut skipped = json!({});
    let mut comparable = json!({});
    for key in STAGES {
        let stages = r.cases.iter().map(|case| case.stages.get(key));
        skipped[key.name()] = json!(stages.clone().filter(|d| d.status == Status::Skip).count());
        comparable[key.name()] = json!(stages.filter(|d| d.metrics.is_some()).count());
    }
    let mut attachments = c.analysis.audit.summary();
    attachments.as_object_mut().unwrap().remove("by_side");
    let live = c.command == "pair";
    let directory = if live { "report" } else { "." };
    let history = match (c.changes, c.previous_run) {
        (None, _) => "NONE",
        (Some(_), true) => "RECOMPUTED",
        (Some(_), false) => "REPORT_ONLY",
    };
    let decision = match (r.status, r.scope) {
        (Status::Pass, Kind::Synthetic) => "SYNTHETIC_ONLY",
        (Status::Pass, _) => "PASS_IN_SCOPE",
        _ => "HOLD",
    };
    let review_hash = storage::sha(c.review_bytes);
    let mut inspect =
        format!("pixelaudit inspect {directory} --all --agent --expect {review_hash}");
    let mut where_ = String::from(
        "report.json cases[n-1].stages.<stage>.metrics, ref_geometry, cand_geometry. attachments.json by sample n. evidence.json cases[n-1] maps each side to its run.json cases[] index by ID (0-based).",
    );
    if c.analysis.trials.doc.is_some() {
        where_.push_str(" explain.json cases[n-1].{padding,fp16}.");
    }
    let mut note = String::from(
        "首差和试算不证明根因或责任端。字节核对不证明语义，未核同端内容连续性和部署构建。inspect 只读归档，不重验实物。",
    );
    if live {
        note.push_str("现场 PNG 按内容摘要匹配，未按 ID.png 文件名复核。");
        where_.push_str(" Live receipts at output root: ref/capture.json, cand/capture.json.");
    }
    let mut out = json!({
        "format":FORMAT,"command":c.command,"redacted":true,
        "status":r.status,"exit_code":r.exit_code,"decision":decision,
        "engine_version":r.engine_version,"scope":r.scope,"mode":r.mode,
        "target_wh":r.policy.target_wh,"atol":r.policy.atol,"rtol":r.policy.rtol,
        "summary":counts,"skipped":skipped,"comparable":comparable,
        "errors":r.errors,"error_counts":c.analysis.audit.errors(&r.cases),
        "originals":agent::originals(r),"attachments":attachments,
        "checks":{
            "current":if live {"LIVE_PAIR"} else {"RECORDS_READ"},
            "history":history,"archive":"NOT_RUN","build":"NOT_VERIFIED",
            "within_side_continuity":"NOT_CHECKED",
            "trials":if c.analysis.trials.doc.is_some() {"EXECUTED"} else {"NOT_RUN"},
        },
        "scope_note":note,
        "next_step":next_step(r,&counts,live),
        "limits":{"exceptions":EXCEPTIONS,"per_change":PER_CHANGE},
        "exceptions":{"total":total,"returned":items.len(),"remaining":total-items.len(),"items":items},
        "directory":directory,"report_sha256":storage::sha(c.report_bytes),
        "review_sha256":review_hash,"evidence_sha256":c.evidence_sha256,
    });
    if live {
        out["checks"]["live_sources"] = json!("PNG_BY_CONTENT");
    }
    if let Some(changes) = c.changes {
        out["changes"] = changes_page(changes);
        out["previous_sha256"] = json!(changes.previous_sha256);
        out["changes_sha256"] = json!(c.changes_bytes.map(storage::sha));
        out["environment_change_count"] = json!(changes.environment_changes.len());
        inspect.push_str(" --previous previous.json");
        where_.push_str(" previous.json, changes.json cases[n-1].");
        if c.previous_run {
            where_.push_str(" previous-attachments.json, previous-explain.json by sample n.");
        } else {
            where_.push_str(" Previous report only. No previous candidate files rechecked.");
        }
    }
    out["where"] = json!(where_);
    out["inspect"] = json!(inspect);
    bounded(out)
}
