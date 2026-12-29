use super::{Input, Value, groups, json};
use crate::{format::STAGES, report::CaseResult};

fn round(source: &Value, case: &CaseResult, previous: bool) -> Value {
    let mut out = groups::overview(source);
    for stage in STAGES {
        let key = stage.name();
        let d = &source["stages"][key];
        let m = &d["numeric"];
        // Prior declarations may be unavailable. Do not invent a zero or a
        // coordinate from the report. Keep earlier old exceptions and input.
        if previous && key != "model_input" && d["status"] == "PASS" && m["relation"] == "EQUAL" {
            continue;
        }
        let mut s = groups::stage_summary(d);
        s["max_abs"] = m["max_abs"].clone();
        for k in ["first_over_reason", "nonzero_reason"] {
            if !m[k].is_null() {
                s[k] = m[k].clone();
            }
        }
        let raw = case.stages.get(stage);
        if key == "model_input"
            || !raw.ref_codes.is_empty()
            || !raw.cand_codes.is_empty()
            || raw.ref_shape != raw.cand_shape
        {
            s["ref_shape"] = json!(raw.ref_shape);
            s["cand_shape"] = json!(raw.cand_shape);
            for side in ["ref", "cand"] {
                s["declared"][side] = d["rules"][side]["declared"].clone();
            }
        }
        out["stages"][key] = s;
    }
    out
}

pub(super) fn project(input: &Input<'_>, row: &Value, n: usize) -> Value {
    let i = n - 1;
    let mut out = json!({
        "sample":n, "issues":row["issues"], "gaps":row["gaps"],
        "current":round(&row["current"], &input.report.cases[i], false)
    });
    if let Some(before) = input.previous {
        out["previous"] = round(&row["previous"], &before.cases[i], true);
        out["change"] = row["change"].clone();
    }
    let review = &input.review["cases"][i];
    if input.report.originals.is_some() {
        out["original_reason"] = review["original"]["reason"].clone();
    }
    if input.review["explain_sha256"].is_string() {
        out["padding_trial"] = review["explain"]["padding"]["status"].clone();
    }
    out
}
