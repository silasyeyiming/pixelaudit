//! Opt-in, bounded batch projection after comparison or archive validation.
//! No file I/O, no producer execution and no changes to the formal verdict.
mod detail;
mod groups;
mod references;

use crate::{answer2::Input, answer3, recovery, storage};
use serde_json::{Value, json};
use std::fmt::Write;

pub const FORMAT: &str = "pixelaudit.summary/1";
const FIRST_BYTES: usize = 8192;
const PAGE_BYTES: usize = 256 * 1024;
const DETAIL_BYTES: usize = 48 * 1024;
type Result<T> = std::result::Result<T, &'static str>;

#[derive(Default)]
pub struct Query<'a> {
    pub sample: Option<usize>,
    pub cursor: Option<&'a str>,
    pub pinned: bool,
}

pub fn failure(command: &str, error: &crate::error::Error) -> Value {
    let mut out = recovery::failure(command, error);
    out["format"] = json!(FORMAT);
    if error.cause == Some(crate::error::Cause::UnsupportedVersion) {
        out["error"]["object"] = json!("--summary");
        out["next_step"] =
            json!("比较、复验、双端采集或只读验包请使用 --summary，不要附加版本号。");
    }
    out
}

pub fn read_failure(reason: &str) -> Value {
    let mut out = recovery::read_failure(reason);
    out["format"] = json!(FORMAT);
    let (object, text) = match reason {
        "CURSOR_MISMATCH" => (
            "--cursor",
            "用上页 next_argv 续查，保持相同的目录、--expect 和历史核验方式。",
        ),
        "CURSOR_PIN_REQUIRED" | "SAMPLE_PIN_REQUIRED" => (
            "--expect",
            "先对正确目录运行 ./pixelaudit inspect audit --summary，定点和续页用 --expect 绑定该轮 review_sha256。复验须保留 --previous after/previous.json。",
        ),
        "HISTORY_REQUIRED" => (
            "--previous",
            "复验定点须用 --previous 指定同一旧报告，另用 --expect 绑定 review 摘要。",
        ),
        "INVALID_ARGUMENT" => (
            "arguments",
            "使用 inspect DIR --summary。定点或续页用 --expect 指定完整的 review 摘要，--sample 与 --cursor 互斥。",
        ),
        _ => return out,
    };
    out["error"] = json!({"code":reason,"reason":reason,"object":object,"can_continue":false});
    out["next_step"] = json!(text);
    out
}

fn header(input: &Input<'_>, pinned: bool) -> Value {
    let mut out = input.header(&crate::answer2::Query {
        pinned,
        ..Default::default()
    });
    out.as_object_mut().unwrap().retain(|k, _| {
        matches!(
            k.as_str(),
            "command"
                | "redacted"
                | "status"
                | "exit_code"
                | "decision"
                | "engine_version"
                | "scope"
                | "mode"
                | "target_wh"
                | "atol"
                | "rtol"
                | "summary"
                | "errors"
                | "error_counts"
                | "comparable"
                | "skipped"
                | "checks"
                | "directory"
                | "review_sha256"
                | "next_step"
                | "read_status"
                | "expectation"
                | "captures_rechecked"
                | "changes"
                | "environment_change_count"
        )
    });
    out["format"] = json!(FORMAT);
    out["operation_status"] = json!("OK");
    out["checks"]["model_effect"] = json!("NOT_CHECKED");
    out["checks"]["propagation"] = json!("NOT_CHECKED");
    out["coordinates"] = json!("zero-based [x,y,c]");
    let mut scope = String::from(
        "同组仅代表分组观测一致。未核 analysis.json 的空间明细、传播、根因或模型效果。旧项未再观察到不证明修复。试算不改判定。",
    );
    if input.history() == "REPORT_ONLY" {
        scope.push_str("仅旧报告，未记录的旧声明、非零数和首超差位置未知。");
    }
    out["scope_note"] = json!(scope);
    out
}

fn size(v: &Value) -> Result<usize> {
    serde_json::to_vec(v)
        .map(|v| v.len() + 1)
        .map_err(|_| "OUTPUT_WRITE")
}

fn argv(input: &Input<'_>, n: usize, deep: bool) -> Value {
    let mut args = input.lookup("--sample", n);
    args[3] = json!(if deep { "--answer=3" } else { "--summary" });
    args
}

// A cursor binds the complete view, including a deliberately unverified
// historical view. It is a consistency check and does not authenticate a sender.
fn cursor(input: &Input<'_>, before: usize) -> String {
    let view = json!([
        FORMAT,
        input.report.engine_version,
        input.review_sha256,
        input.history(),
        input.review["previous_sha256"],
        before
    ]);
    format!("1.{before}.{}", storage::sha(view.to_string().as_bytes()))
}

fn start(input: &Input<'_>, token: &str) -> Result<usize> {
    let n = token
        .split('.')
        .nth(1)
        .and_then(|p| p.parse().ok())
        .ok_or("CURSOR_MISMATCH")?;
    if token != cursor(input, n) {
        return Err("CURSOR_MISMATCH");
    }
    Ok(n)
}

fn page(input: &Input<'_>, total: usize, before: usize, returned: usize) -> Value {
    let end = before + returned;
    let mut out = json!({"before":before,"returned":returned,"remaining":total-end,
                         "next_cursor":null,"next_argv":null});
    if end < total {
        let token = cursor(input, end);
        let mut args = argv(input, end, false);
        args[4] = json!("--cursor");
        args[5] = json!(token);
        out["next_cursor"] = json!(token);
        out["next_argv"] = args;
    }
    out
}

fn focus_action(out: &mut Value, input: &Input<'_>, sample: usize) {
    // A mandatory batch action (e.g. extra records) or missing history
    // takes precedence over the representative's own troubleshooting step.
    let review = input.review;
    if !input.report.errors.is_empty()
        || input.history() == "UNVERIFIED"
        || review["action"]["sample"] == sample
        || input.report.cases[sample - 1].status == crate::report::Status::Pass
    {
        return;
    }
    if let Some(step) = review["cases"][sample - 1]["next_step"].as_str() {
        out["next_step"] = json!(format!("#{sample} {step}"));
    }
}

fn handoff(out: &Value, input: &Input<'_>, sample: usize) -> String {
    let decision = match out["decision"].as_str() {
        Some("SYNTHETIC_ONLY") => "仅合成通过",
        Some("PASS_IN_SCOPE") => "本范围通过",
        _ => "暂缓交付",
    };
    let s = &out["summary"];
    let scope = if out["scope"] == "synthetic" {
        "合成"
    } else {
        "采集"
    };
    let mode = if out["mode"] == "input" {
        "仅输入"
    } else {
        "全阶段模式"
    };
    let mut line = format!(
        "{decision}。{scope}记录，{mode}。{} 例，通过 {}，缺证 {}，确认差异 {}，交集 {}。",
        s["total"], s["passed"], s["incomplete"], s["confirmed_diff"], s["incomplete_with_diff"]
    );
    if out["errors"].as_array().is_some_and(|e| !e.is_empty()) {
        write!(line, "批次阻断 {}。", out["errors"]).unwrap();
    }
    if let Some(groups) = out["groups"].as_array() {
        write!(line, "共 {} 组。", out["group_count"]).unwrap();
        if groups.is_empty() {
            write!(line, "首组代表 #{sample}，").unwrap();
            let measured = &input.report.cases[sample - 1].stages.model_input.metrics;
            pixels(
                &mut line,
                &json!(measured.as_ref().map(|m| m.different_pixels)),
            );
            line.push_str("成员列表请续页。");
        }
        for group in groups.iter().take(2) {
            if group["count"] == 1 {
                write!(line, "#{} 单独一组，", group["representative"]).unwrap();
            } else {
                write!(
                    line,
                    "{} 例同组，代表 #{}，",
                    group["count"], group["representative"]
                )
                .unwrap();
            }
            pixels(
                &mut line,
                &group["stages"]["model_input"]["over_tolerance_pixels"],
            );
        }
        if out["page"]["remaining"].as_u64().is_some_and(|n| n > 0) {
            write!(line, "本页后另有 {} 组。", out["page"]["remaining"]).unwrap();
        }
    } else {
        let d = &out["detail"];
        write!(line, "#{}，", d["sample"]).unwrap();
        pixels(
            &mut line,
            &d["current"]["stages"]["model_input"]["over_tolerance_pixels"],
        );
    }
    if let Some(changes) = out["changes"].as_object() {
        write!(
            line,
            "样本新增 {}，持续 {}，不再失败 {}，未核 {}。",
            changes["new"], changes["persistent"], changes["resolved"], changes["unverified"]
        )
        .unwrap();
    } else if out["checks"]["history"] == "UNVERIFIED" {
        line.push_str("历史未核。");
    }
    if out["checks"]["history"] == "REPORT_ONLY" {
        line.push_str("旧轮仅报告。");
    }
    let (focus, stage) = if out["detail"].is_object() {
        (
            &out["detail"],
            &out["detail"]["current"]["stages"]["model_input"],
        )
    } else {
        (
            &out["groups"][0],
            &out["groups"][0]["stages"]["model_input"],
        )
    };
    if let Some(gap) = focus["gaps"].as_array().and_then(|v| v.first()) {
        write!(
            line,
            "#{sample} 缺证示例为 {} {} {}。",
            gap["side"].as_str().unwrap(),
            gap["stage"].as_str().unwrap(),
            gap["reason"].as_str().unwrap()
        )
        .unwrap();
    }
    if let Some(issues) = focus["issues"].as_array() {
        let find = |change| issues.iter().find(|i| i["change"] == change);
        if let (Some(gone), Some(new)) = (find("NO_LONGER_OBSERVED"), find("NEW")) {
            for (issue, label) in [(gone, "未再观察到"), (new, "新增")] {
                let field = issue["field"]
                    .as_str()
                    .map_or_else(String::new, |f| format!(".{f}"));
                write!(
                    line,
                    "#{sample} {} {} {}{field} {label}。",
                    issue["stage"].as_str().unwrap(),
                    issue["side"].as_str().unwrap(),
                    issue["code"].as_str().unwrap()
                )
                .unwrap();
            }
        }
    }
    if stage["first_over_xyc"].is_array() {
        write!(
            line,
            "#{sample} 输入首超差 {}，峰位 {}，均为零基 [x,y,c]。",
            stage["first_over_xyc"], stage["max_at_xyc"]
        )
        .unwrap();
    }
    let args = out["sample_argv"]
        .as_array()
        .or_else(|| out["deep_argv"].as_array());
    if args.is_some() {
        // All tokens are constants or validated ordinals and hashes. The
        // original argument vector and local paths never enter this line.
        write!(
            line,
            "输入指标见 report.json /cases/{}/stages/model_input/metrics{}，SHA-256 {}。",
            sample - 1,
            if input.report.cases[sample - 1]
                .stages
                .model_input
                .metrics
                .is_some()
            {
                "/different_pixels"
            } else {
                ""
            },
            out["references"]["report.json"]["sha256"].as_str().unwrap()
        )
        .unwrap();
    }
    write!(
        line,
        "{} 根因与模型效果未核。",
        out["next_step"].as_str().unwrap_or_default()
    )
    .unwrap();
    if let Some(args) = args {
        line.push_str("在输出根目录运行");
        for arg in args {
            write!(line, " {}", arg.as_str().unwrap()).unwrap();
        }
    }
    line
}

fn pixels(line: &mut String, v: &Value) {
    if v.is_number() {
        write!(line, "输入超差 {v} 像素。").unwrap();
    } else {
        line.push_str("输入数值未核。");
    }
}

fn paginate(input: &Input<'_>, mut out: Value, q: Query<'_>) -> Result<Value> {
    let before = match q.cursor {
        Some(_) if !q.pinned => return Err("CURSOR_PIN_REQUIRED"),
        Some(c) => start(input, c)?,
        None => 0,
    };
    let groups = groups::collect(input);
    let total = groups.len();
    if before >= total {
        return Err("CURSOR_MISMATCH");
    }
    out["group_count"] = json!(total);
    out["groups"] = json!([]);
    focus_action(&mut out, input, groups[before].first());
    out["references"] = references::batch(input);
    out["sample_argv"] = if input.history() == "UNVERIFIED" {
        Value::Null
    } else {
        argv(input, groups[before].first(), false)
    };
    let limit = if q.cursor.is_some() {
        PAGE_BYTES
    } else {
        FIRST_BYTES
    };
    let mut used = size(&out)?;
    for g in &groups[before..] {
        let item = g.render(input);
        used += size(&item)?;
        if used > limit {
            break;
        }
        out["groups"].as_array_mut().unwrap().push(item);
    }
    // Measure the actual UTF-8 metadata, including the cursor and newline.
    // An unusually dense group can roll onto the larger continuation page.
    loop {
        let count = out["groups"].as_array().unwrap().len();
        if q.cursor.is_some() && count == 0 {
            return Err("OUTPUT_LIMIT");
        }
        out["references"] = references::representatives(
            input,
            groups[before..]
                .iter()
                .take(count.max(1))
                .map(groups::Group::first),
        );
        out["page"] = page(input, total, before, count);
        out["handoff"] = json!(handoff(&out, input, groups[before].first()));
        if size(&out)? <= limit {
            return Ok(out);
        }
        out["groups"]
            .as_array_mut()
            .unwrap()
            .pop()
            .ok_or("OUTPUT_LIMIT")?;
    }
}

pub fn project(input: &Input<'_>, q: Query<'_>) -> Result<Value> {
    let mut out = header(input, q.pinned);
    if let Some(n) = q.sample {
        if q.cursor.is_some() {
            return Err("INVALID_ARGUMENT");
        }
        if !q.pinned {
            return Err("SAMPLE_PIN_REQUIRED");
        }
        if !(1..=input.report.cases.len()).contains(&n) {
            return Err("SAMPLE_RANGE");
        }
        if input.history() == "UNVERIFIED" {
            return Err("HISTORY_REQUIRED");
        }
        let row = answer3::row(input, n - 1);
        focus_action(&mut out, input, n);
        out["detail"] = detail::project(input, &row, n);
        out["references"] = references::sample(input, &row, n);
        out["deep_argv"] = argv(input, n, true);
        out["handoff"] = json!(handoff(&out, input, n));
        if size(&out)? > DETAIL_BYTES {
            return Err("OUTPUT_LIMIT");
        }
        Ok(out)
    } else {
        paginate(input, out, q)
    }
}

pub fn web(input: &Input<'_>) -> Value {
    Value::Array(
        groups::collect(input)
            .iter()
            .map(|g| g.render(input))
            .collect(),
    )
}
