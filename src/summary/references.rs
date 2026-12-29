//! Paths are relative to a digest-bound file. SAMPLE selects the unique
//! cases[].sample, REPORT_ID joins the report ordinal by id without exposing
//! the id, and DOCUMENT is an absolute pointer from the file root.
use super::{Input, Value, json};

fn entry(hash: &Value, selector: &str, fields: &[&str]) -> Value {
    json!({"sha256": hash, "selector":selector, "fields":fields})
}

pub(super) fn batch(input: &Input<'_>) -> Value {
    let v = input.review;
    let mut refs = json!({
        "review.json":entry(&json!(input.review_sha256),"DOCUMENT",&["/summary","/errors","/status"]),
        "report.json":entry(&v["report_sha256"],"DOCUMENT",&["/cases","/errors"]),
        "evidence.json":entry(&v["evidence_sha256"],"SAMPLE",&["/current","/current/model_input/first_over_xyc"]),
        "attachments.json":entry(&v["attachments_sha256"],"SAMPLE",&["/stages"])
    });
    if input.previous.is_some() {
        refs["previous.json"] = entry(&v["previous_sha256"], "DOCUMENT", &["/cases"]);
        refs["changes.json"] = entry(&v["changes_sha256"], "REPORT_ID", &["/change"]);
    }
    if input.history() == "RECOMPUTED" {
        add(&mut refs, "evidence.json", "/prior".into());
    }
    refs
}

pub(super) fn representatives(input: &Input<'_>, samples: impl Iterator<Item = usize>) -> Value {
    let mut refs = batch(input);
    for n in samples.take(2) {
        let metrics = &input.report.cases[n - 1].stages.model_input.metrics;
        let suffix = if metrics.is_some() {
            "/different_pixels"
        } else {
            ""
        };
        add(
            &mut refs,
            "report.json",
            format!("/cases/{}/stages/model_input/metrics{suffix}", n - 1),
        );
    }
    refs
}

fn add(refs: &mut Value, file: &str, path: String) {
    let fields = refs[file]["fields"].as_array_mut().unwrap();
    if !fields.iter().any(|v| v == &path) {
        fields.push(Value::String(path));
    }
}

fn report_paths(refs: &mut Value, row: &Value, sample: usize, old: bool) {
    let file = if old { "previous.json" } else { "report.json" };
    let key = if old { "previous" } else { "current" };
    let prefix = format!("/cases/{}", sample - 1);
    let stages = &row[key]["stages"];
    refs[file]["fields"] = json!([format!("{prefix}/status"), format!("{prefix}/stages")]);
    for issue in row["issues"].as_array().into_iter().flatten() {
        let stage = issue["stage"].as_str().unwrap();
        let field = match issue["side"].as_str() {
            Some("ref") => "ref_codes",
            Some("cand") => "cand_codes",
            _ => "codes",
        };
        add(refs, file, format!("{prefix}/stages/{stage}/{field}"));
        if issue["code"] == "SHAPE" {
            for side in ["ref", "cand"] {
                add(refs, file, format!("{prefix}/stages/{stage}/{side}_shape"));
            }
        }
    }
    let metrics = format!("{prefix}/stages/model_input/metrics");
    if stages["model_input"]["numeric"]["over_tolerance_pixels"].is_number() {
        for field in [
            "different_pixels",
            "different_elements",
            "max_at_xyc",
            "max_abs",
        ] {
            add(refs, file, format!("{metrics}/{field}"));
        }
    } else {
        add(refs, file, metrics);
    }
}

fn evidence_paths(refs: &mut Value, row: &Value, old: bool) {
    let round = if old { "prior" } else { "current" };
    for field in ["first_over_xyc", "nonzero_elements", "ref", "cand"] {
        add(
            refs,
            "evidence.json",
            format!("/{round}/model_input/{field}"),
        );
    }
    for issue in row["issues"].as_array().into_iter().flatten() {
        let stage = issue["stage"].as_str().unwrap();
        let side = issue["side"].as_str().unwrap();
        if let Some(field) = issue["field"].as_str() {
            let key = if old { "previous" } else { "current" };
            let declaration = &row[key]["stages"][stage]["rules"][side]["declared"];
            let extra = if declaration.is_object() {
                format!("/{field}")
            } else {
                String::new()
            };
            add(
                refs,
                "evidence.json",
                format!("/{round}/{stage}/{side}{extra}"),
            );
        }
    }
}

pub(super) fn sample(input: &Input<'_>, row: &Value, n: usize) -> Value {
    let mut refs = batch(input);
    report_paths(&mut refs, row, n, false);
    evidence_paths(&mut refs, row, false);
    if input.previous.is_some() {
        report_paths(&mut refs, row, n, true);
    }
    if input.history() == "RECOMPUTED" {
        evidence_paths(&mut refs, row, true);
    }
    if input.report.originals.is_some() {
        add(
            &mut refs,
            "report.json",
            format!("/originals/cases/{}/reason", n - 1),
        );
    }
    for gap in row["gaps"].as_array().into_iter().flatten() {
        let k = gap["stage"].as_str().unwrap();
        let side = gap["side"].as_str().unwrap();
        if side != "pair" {
            add(
                &mut refs,
                "attachments.json",
                format!("/stages/{k}/{side}/reason"),
            );
            add(&mut refs, "evidence.json", format!("/current/{k}/{side}"));
        }
        let codes = if side == "pair" {
            "codes".into()
        } else {
            format!("{side}_codes")
        };
        add(
            &mut refs,
            "report.json",
            format!("/cases/{}/stages/{k}/{codes}", n - 1),
        );
    }
    if input.review["explain_sha256"].is_string() {
        refs["explain.json"] = entry(
            &input.review["explain_sha256"],
            "SAMPLE",
            &["/padding/status"],
        );
    }
    for (filename, location) in refs.as_object_mut().unwrap() {
        if filename != "review.json" {
            location["sample"] = json!(n);
        }
    }
    refs
}
