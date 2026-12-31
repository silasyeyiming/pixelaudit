//! Opt-in stage facts shared by live comparison, HTML and read-only verification.
//! The input must already have passed comparison or authenticated archive checks.
//! This module does not open, transform or execute an input.
mod facts;
mod issues;

use crate::{
    facts::{Input, Query},
    format::{MAX_JSON, STAGES},
    npy::Array,
    quick::Quick,
};
use serde_json::{Value, json};

pub const FORMAT: &str = "pixelaudit.answer/3";
const PAGE_BYTES: usize = 48 * 1024;
// One output may cover two rounds and all four stages. Each individual
// trusted input remains capped at MAX_JSON. Never use this as a read bound.
const ALL_BYTES: usize = 4 * MAX_JSON;
const MAX_ROWS: usize = 8;
type Result<T> = std::result::Result<T, &'static str>;

fn observations(
    report: &crate::report::Report,
    previous: Option<&crate::report::Report>,
    evidence: &Value,
    ledger: &Value,
    i: usize,
) -> Value {
    let rec = &evidence["cases"][i];
    let mut out = json!({"sample":i+1,"current":facts::round(report,i,rec,false,ledger)});
    if let Some(old) = previous {
        out["previous"] = facts::round(old, i, rec, true, &Value::Null);
    }
    out["issues"] = json!(issues::for_sample(
        &report.cases[i],
        previous.map(|p| &p.cases[i]),
        &out,
        previous.is_some() && rec["prior"].is_object()
    ));
    out
}

pub(crate) fn row(input: &Input<'_>, i: usize) -> Value {
    let review = &input.review["cases"][i];
    let mut out = observations(
        input.report,
        input.previous,
        input.evidence,
        &review["attachments"],
        i,
    );
    out["gaps"] = json!(crate::facts::detail::gaps(
        &input.report.cases[i],
        review,
        input.report.mode
    ));
    if input.previous.is_some() {
        out["change"] = review["change"].clone();
    }
    out
}

/// Render only claims derivable from this specific packet. A legacy handoff
/// may contain a report and no declarations or additional element counts.
pub(crate) fn note(
    report: &crate::report::Report,
    previous: Option<&crate::report::Report>,
    evidence: &Value,
    ledger: &Value,
    i: usize,
) -> String {
    use std::fmt::Write;
    let item = observations(report, previous, evidence, ledger, i);
    let c = &item["current"];
    let label = |v: &Value| v.as_str().unwrap_or("未观察到").to_owned();
    let mut out = format!(
        "首次原位超差 {} · 首次规范冲突 {} · 最终输入 {}",
        label(&c["first_numeric"]),
        label(&c["first_contract"]),
        label(&c["final_input"])
    );
    for stage in STAGES {
        let key = stage.name();
        let d = &c["stages"][key];
        let m = &d["numeric"];
        if d["coverage"] == "OUT_OF_SCOPE" {
            continue;
        }
        if d["status"] == "PASS" && m["relation"] == "EQUAL" && key != "model_input" {
            continue;
        }
        write!(out, "。{key} {}", label(&d["coverage"])).unwrap();
        if m["relation"] == "UNAVAILABLE" {
            write!(out, "，数值未核（{}）", label(&m["reason"])).unwrap();
        } else {
            let relation = match m["relation"].as_str() {
                Some("EQUAL") => "原位相等",
                Some("WITHIN_TOLERANCE") => "非零差异在容差内",
                _ => "数值超差",
            };
            write!(
                out,
                "，{relation}，最大差 {}，超差 {} 像素",
                m["max_abs"], m["over_tolerance_pixels"]
            )
            .unwrap();
            if !m["max_at_xyc"].is_null() {
                write!(out, "，峰位 {}", m["max_at_xyc"]).unwrap();
            }
            if d["semantics"] == "NOT_COMPARABLE" {
                out.push_str("，声明语义不可比");
            }
        }
    }
    if previous.is_some() {
        for issue in item["issues"].as_array().into_iter().flatten() {
            write!(
                out,
                "。{} {} {}",
                label(&issue["stage"]),
                label(&issue["side"]),
                label(&issue["code"])
            )
            .unwrap();
            if let Some(field) = issue["field"].as_str() {
                write!(out, ".{field}").unwrap();
            }
            write!(out, " {}", label(&issue["change"])).unwrap();
        }
    }
    out
}

// Optional trials must not change the core per-stage facts. The same
// records can be compared with or without --explain. Redact border values
// before projecting prior trials, which were read from the full local file.
fn trials(input: &Input<'_>, i: usize) -> Option<Value> {
    let current = &input.review["cases"][i]["explain"]["padding"];
    let prior = input
        .prior
        .map(|p| crate::review::trial(&p.trials["cases"][i]));
    let previous = &prior.as_ref().unwrap_or(&Value::Null)["padding"];
    if current["status"].is_null() && previous["status"].is_null() {
        return None;
    }
    Some(json!({"sample":i+1,"current":current,"previous":previous}))
}

fn size(v: &Value) -> Result<usize> {
    serde_json::to_vec(v)
        .map(|b| b.len() + 1)
        .map_err(|_| "OUTPUT_WRITE")
}

pub fn project(input: &Input<'_>, q: Query) -> Result<Value> {
    let n = input.report.cases.len();
    let mut out = input.header(&q);
    out["format"] = json!(FORMAT);
    out["operation_status"] = json!("OK");
    out["checks"]["model_effect"] = json!("NOT_CHECKED");
    out["checks"]["propagation"] = json!("NOT_CHECKED");
    out["where"] = json!({
        "sample":"report.json cases[n-1].stages, previous.json cases[n-1].stages",
        "supplement":"evidence.json cases[sample=n].current or .prior",
        "gaps":"attachments.json cases[sample=n] + report.json originals.cases[sample=n].reason when present",
        "spatial":"analysis.json cases[id][stage] row_mae, column_mae, p999_abs, regions. Local full report only. Omitted from --handoff. Not rechecked by inspect.",
        "rules":"evidence.json cases[sample=n].source_wh from suite.json cases[i].wh (i = evidence row.suite), policy.json target_wh, declared layout and side-reported geometry",
        "coordinates":"[x,y,c] zero-based. valid_xyxy_exclusive ends before x2,y2",
        "tolerance":"uint8 exact. float32 over iff abs(cand-ref) > atol + rtol * abs(ref)"
    });
    if crate::machine::extended(input.report) {
        out["where"]["tolerance"] = json!(
            "uint8 and signed int8 raw codes exact. float16 and float32 over iff abs(cand-ref) > atol + rtol * abs(ref). Dequantized values are diagnostic only."
        );
    }
    out["scope_note"] = json!(
        "仅核所列阶段。合成通过仅限演示。同端连续性、跨阶段传播、模型效果均未核。相同问题码不证明同源，旧项未再观察到不证明修复有效。"
    );
    if let Some(old) = input.previous {
        out["baseline"]["engine_version"] = json!(old.engine_version);
    }
    let (start, end, total, before, selection) = if let Some(sample) = q.sample {
        if !(1..=n).contains(&sample) {
            return Err("SAMPLE_RANGE");
        }
        (sample - 1, sample, 1, 0, "sample")
    } else if q.all {
        (0, n, n, 0, "all")
    } else {
        if q.after.is_some() {
            if !q.pinned {
                return Err("INVALID_ARGUMENT");
            }
            if input.history() == "UNVERIFIED" {
                return Err("HISTORY_REQUIRED");
            }
        }
        let start = q.after.unwrap_or_default();
        if start >= n || q.after == Some(0) {
            return Err("CURSOR_RANGE");
        }
        (start, (start + MAX_ROWS).min(n), n, start, "page")
    };
    let limit = if q.all || q.sample.is_some() {
        ALL_BYTES
    } else {
        PAGE_BYTES
    };
    let mut used = size(&out)? + 768; // pagination metadata and an argv with two fixed pins
    let mut rows = Vec::with_capacity(end - start);
    let mut padding = Vec::new();
    for i in start..end {
        let item = row(input, i);
        let trial = trials(input, i);
        used += size(&item)? + trial.as_ref().map(size).transpose()?.unwrap_or(0);
        if used > limit {
            if rows.is_empty() || q.all {
                return Err("OUTPUT_LIMIT");
            }
            break;
        }
        rows.push(item);
        padding.extend(trial);
    }
    let returned = rows.len();
    let remaining = total - before - returned;
    let after = (remaining > 0).then_some(before + returned);
    let mut page = json!({"selection":selection,"total":total,"before":before,
        "returned":returned,"remaining":remaining,"next_after":after});
    if let Some(after) = after {
        if input.history() == "UNVERIFIED" {
            page["restart_with_previous"] = json!(true);
            page["next_after"] = Value::Null;
        } else {
            let mut args = input.lookup("--after", after);
            args[3] = json!("--answer=3");
            page["next_argv"] = args;
        }
    }
    page["items"] = Value::Array(rows);
    if !padding.is_empty() {
        out["padding_trials"] = Value::Array(padding);
    }
    out["focus"] = page;
    if size(&out)? > limit {
        return Err("OUTPUT_LIMIT");
    }
    Ok(out)
}

pub fn quick(q: &Quick, a: &Array, b: &Array) -> Value {
    let (atol, rtol) = q.effective_tolerances();
    let trial = crate::channel::trial(a, b, atol, rtol);
    // A tolerance-compatible permutation may still have a nonzero
    // residual. Only zero nonzero count proves numerical equality.
    let exact: Vec<_> = q
        .compatible_candidate_orders
        .iter()
        .filter(|&&order| {
            trial["orders"].as_array().is_some_and(|rows| {
                rows.iter()
                    .any(|row| row["order"] == json!(order) && row["nonzero_elements"] == 0)
            })
        })
        .collect();
    let f = json!({"nonzero_elements":q.result.metrics.as_ref().map(|_|q.nonzero_elements),
        "first_over_xyc":q.first_at_xyc});
    json!({
        "format":FORMAT,"redacted":true,"command":"diff","operation_status":"OK",
        "status":q.status,"exit_code":q.exit_code,"engine_version":q.engine_version,
        "codes":q.result.codes,"ref_codes":q.result.ref_codes,"cand_codes":q.result.cand_codes,
        "ref":{"sha256":q.ref_sha256,"dtype":q.ref_dtype,"shape":q.result.ref_shape,"layout":q.ref_layout},
        "cand":{"sha256":q.cand_sha256,"dtype":q.cand_dtype,"shape":q.result.cand_shape,"layout":q.cand_layout},
        "atol":atol,"rtol":rtol,"numeric":facts::numeric(&q.result,&f,"ARRAYS"),
        "compatible_candidate_orders":q.compatible_candidate_orders,"exact_channel_matches":exact,
        "channel_trial":trial,
        "scope_note":"仅比较调用者提供的数组。没有来源、通道含义、值域、同端连续性、传播或模型效果证明。试算不参与判定。坐标为从 0 开始的 [x,y,c]。"
    })
}

pub fn print(doc: &Value) {
    let measurement = |x: &Value| {
        if x.is_null() {
            "—".to_owned()
        } else {
            x.to_string()
        }
    };
    let label = |x: &Value| x.as_str().unwrap_or("未观察到").to_owned();
    eprintln!(
        "范围 {} · {} · 同端连续性、传播与模型效果均未核 · [x,y,c] 从 0 开始",
        label(&doc["scope"]),
        label(&doc["decision"])
    );
    let Some(rows) = doc["focus"]["items"].as_array() else {
        return;
    };
    for item in rows.iter().take(MAX_ROWS) {
        let c = &item["current"];
        eprintln!(
            "#{} · 首次数值超差 {} · 首次规范冲突 {} · 最终输入 {} · 缺口 {}",
            item["sample"],
            label(&c["first_numeric"]),
            label(&c["first_contract"]),
            label(&c["final_input"]),
            item["gaps"].as_array().map_or(0, Vec::len)
        );
        for stage in STAGES {
            let d = &c["stages"][stage.name()];
            if d["status"] == "PASS"
                && d["numeric"]["relation"] == "EQUAL"
                && stage != crate::format::Stage::ModelInput
            {
                continue;
            }
            let m = &d["numeric"];
            eprintln!(
                "  {} · {} · 原位 {} · 最大差 {} @ {} · 超差像素 {} · 参考 {} {} · 候选 {} {} · 语义 {}",
                stage.name(),
                label(&d["coverage"]),
                label(&m["relation"]),
                measurement(&m["max_abs"]),
                measurement(&m["max_at_xyc"]),
                measurement(&m["over_tolerance_pixels"]),
                label(&d["rules"]["ref"]["status"]),
                d["ref_codes"],
                label(&d["rules"]["cand"]["status"]),
                d["cand_codes"],
                label(&d["semantics"])
            );
        }
        if item["previous"].is_object() {
            for k in item["issues"].as_array().into_iter().flatten() {
                eprintln!(
                    "  {} {} {} {} · {}",
                    label(&k["stage"]),
                    label(&k["side"]),
                    label(&k["code"]),
                    k["field"].as_str().unwrap_or(""),
                    label(&k["change"])
                );
            }
        }
    }
    if doc["summary"]["total"]
        .as_u64()
        .is_some_and(|n| n as usize > rows.len().min(MAX_ROWS))
    {
        eprintln!(
            "仅列前 {} 项。完整批次可用 inspect DIR --answer=3 --all 核查。",
            rows.len().min(MAX_ROWS)
        );
    }
}
