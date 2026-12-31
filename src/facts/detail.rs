//! Project the same verified, de-identified row for direct and archive answers.
use super::{Code, Input, STAGES, Status, Value, json};
use crate::{
    format::{Evidence, Mode, Stage, Wh},
    report::{CaseResult, StageResult},
};

fn side_codes<'a>(d: &'a StageResult, side: &str) -> &'a [Code] {
    if side == "ref" {
        &d.ref_codes
    } else {
        &d.cand_codes
    }
}

pub(crate) fn gaps(c: &CaseResult, row: &Value, mode: Mode) -> Vec<Value> {
    let mut gaps = vec![];
    for stage in STAGES {
        let k = stage.name();
        let d = c.stages.get(stage);
        for side in ["ref", "cand"] {
            let mark = &row["attachments"][side]["gaps"][k];
            let side_codes = side_codes(d, side);
            let mut add = |reason: Value| {
                let gap = json!({"stage":stage,"side":side,"reason":reason});
                if !gaps.contains(&gap) {
                    gaps.push(gap);
                }
            };
            if mark["state"] == "FAILED"
                || (mark["state"] == "ABSENT"
                    && (side_codes.contains(&Code::Missing) || side_codes.contains(&Code::CaseSet)))
            {
                add(mark["reason"].clone());
            }
            for &code in side_codes.iter().filter(|c| c.evidence()) {
                if code == Code::Missing {
                    if stage == Stage::Letterbox
                        && stage.active(mode)
                        && (if side == "ref" {
                            c.ref_geometry
                        } else {
                            c.cand_geometry
                        })
                        .is_none_or(|g| g.evidence == Evidence::Derived)
                        && !side_codes.contains(&Code::SourceMismatch)
                    {
                        add(json!("GEOMETRY_MISSING"));
                    }
                    if mark.is_object() || stage == Stage::Letterbox {
                        continue;
                    }
                }
                if code == Code::CaseSet && mark["reason"] == "NO_RECORD" {
                    continue;
                }
                add(json!(code));
            }
        }
        for code in d.codes.iter().filter(|code| {
            code.evidence() && !d.ref_codes.contains(code) && !d.cand_codes.contains(code)
        }) {
            gaps.push(json!({"stage":stage,"side":"pair","reason":code}));
        }
    }
    gaps
}

fn metrics(d: &StageResult, f: &Value, recorded: bool) -> Value {
    let reason = if d.codes.contains(&Code::Nonfinite) {
        Some("NONFINITE")
    } else if d.codes.contains(&Code::Range) {
        Some("RANGE")
    } else if d.status == Status::Skip {
        Some("SKIPPED")
    } else if d.metrics.is_none() {
        Some("NOT_COMPARABLE")
    } else if !recorded {
        Some("NOT_RECORDED")
    } else {
        None
    };
    let m = d
        .metrics
        .as_ref()
        .filter(|_| reason.is_none() || reason == Some("NOT_RECORDED"));
    // Maintain answer/2's original masking even when this engine stored a
    // complete finite scan for the opt-in stage view.
    let f = if m.is_some() { f } else { &Value::Null };
    let mut values = json!({
        "nonzero_elements":f["nonzero_elements"],
        "over_tolerance_elements":m.map(|m|m.different_elements),
        "over_tolerance_pixels":m.map(|m|m.different_pixels),
        "first_over_xyc":f["first_over_xyc"],
        "max_abs":m.map(|m|m.max_abs),"max_at_xyc":m.and_then(|m|m.max_at_xyc)
    });
    if let Some(why) = reason {
        values["nonzero_reason"] = json!(why);
    }
    if !d.codes.is_empty() {
        values["codes"] = json!(d.codes);
        for (key, list) in [("ref_codes", &d.ref_codes), ("cand_codes", &d.cand_codes)] {
            if !list.is_empty() {
                values[key] = json!(list);
            }
        }
    }
    values
}

fn round(c: &CaseResult, f: &Value, trial: &Value) -> Value {
    let mut state = json!({"status":c.status,"first_diff":c.first_diff,"final_input":c.final_input,
        "model_input":metrics(&c.stages.model_input,&f["model_input"],f.is_object())});
    let mut skipped = vec![];
    for stage in [Stage::Decoded, Stage::Resized, Stage::Letterbox] {
        let key = stage.name();
        let d = c.stages.get(stage);
        if d.status == Status::Skip {
            skipped.push(stage);
        }
        if d.codes.is_empty() && d.metrics.as_ref().is_none_or(|m| m.max_abs == 0.) {
            continue;
        }
        let mut detail = metrics(d, &f[key], f.is_object());
        detail["status"] = json!(d.status);
        state["stages"][key] = detail;
        if stage == Stage::Letterbox {
            state["geometry"] = json!({"ref":c.ref_geometry,"cand":c.cand_geometry});
            let padding = &trial["padding"];
            if !padding.is_object() {
                continue;
            }
            state["padding_trial"] = json!({"status":padding["status"],"reason":padding["reason"]});
            if let Some(parts) = padding["regions"].as_object() {
                for (name, zone) in parts {
                    if zone["different_elements"].as_u64().unwrap_or(0) > 0 {
                        state["padding_trial"]["affected"][name] = json!({
                            "pixels":zone["different_pixels"],"elements":zone["different_elements"]});
                    }
                }
            }
        }
    }
    if !skipped.is_empty() {
        state["skipped"] = json!(skipped);
    }
    let fp = &trial["fp16"];
    if fp.is_object()
        && c.stages
            .model_input
            .metrics
            .as_ref()
            .is_some_and(|m| m.max_abs > 0.)
    {
        state["fp16_trial"] = json!({"status":fp["status"],"informative":fp["informative"],
            "residual_nonzero":fp["unequal_elements"],
            "residual_max_abs":fp["max_abs"],"residual_max_at_xyc":fp["max_at_xyc"],
            "residual_over":fp["different_elements"]});
    }
    state
}

fn expected_shape(policy: &crate::format::Policy, stage: Stage, wh: Wh) -> Value {
    let [w, h] = wh;
    if stage == Stage::ModelInput {
        if policy.input().layout == crate::format::Layout::Nhwc {
            json!([1, h, w, 3])
        } else {
            json!([1, 3, h, w])
        }
    } else {
        json!([h, w, 3])
    }
}

fn declaration(meta: &Value, field: &str) -> Value {
    if meta.is_null() {
        json!("NOT_DECLARED")
    } else {
        meta[field].clone()
    }
}

impl Input<'_> {
    fn contracts(&self, i: usize) -> Vec<Value> {
        let case = &self.report.cases[i];
        let previous = self.previous.map(|r| &r.cases[i]);
        let rec = &self.evidence["cases"][i];
        let mut rows = vec![];
        for stage in STAGES {
            let key = stage.name();
            let d = case.stages.get(stage);
            let old = previous.map(|c| c.stages.get(stage));
            for side in ["ref", "cand"] {
                let now = &rec["current"][key][side];
                let prior = &rec["prior"][key][side];
                let current_codes = side_codes(d, side);
                let old_codes = old.map(|d| side_codes(d, side)).unwrap_or_default();
                let measured =
                    !self.review["cases"][i]["attachments"][side]["gaps"][key].is_object();
                let expected = crate::facts::expected(&self.report.policy, stage);
                let ambiguous = self.prior.is_none() && old_codes.contains(&Code::Abi);
                for (field, expected) in ["dtype", "layout", "channels"].into_iter().zip(expected) {
                    if !ambiguous
                        && !(current_codes.contains(&Code::Abi) && now[field] != expected)
                        && !(old_codes.contains(&Code::Abi) && prior[field] != expected)
                    {
                        continue;
                    }
                    let mut row = json!({"stage":stage,"side":side,"field":field,
                        "expected":expected,"current":declaration(now,field)});
                    if previous.is_some() {
                        row["previous"] = if self.prior.is_some() {
                            declaration(prior, field)
                        } else {
                            json!("UNKNOWN")
                        };
                        if old_codes.contains(&Code::Abi) {
                            row["previous_stage_code"] = json!("ABI");
                        }
                    }
                    rows.push(row);
                }
                let shape_error = |res: &StageResult| {
                    side_codes(res, side).contains(&Code::Shape)
                        || (res.codes.contains(&Code::Shape)
                            && res.ref_shape != res.cand_shape
                            && !res.ref_codes.contains(&Code::Shape)
                            && !res.cand_codes.contains(&Code::Shape))
                };
                if shape_error(d) || old.is_some_and(shape_error) {
                    let extent = match stage {
                        Stage::Decoded => serde_json::from_value(rec["source_wh"].clone()).ok(),
                        Stage::Resized => (if side == "ref" {
                            case.ref_geometry
                        } else {
                            case.cand_geometry
                        })
                        .filter(|g| g.evidence != Evidence::Derived)
                        .map(|g| g.resized_wh),
                        _ => Some(self.report.policy.target_wh),
                    };
                    let mut row = json!({"stage":stage,"side":side,"field":"shape",
                        "expected":extent.map_or(json!("UNKNOWN"), |wh| expected_shape(&self.report.policy,stage,wh)),
                        "current":declaration(now,"shape"),
                        "measured_current":measured.then(||&now["shape"])});
                    if let Some(old) = old {
                        let shape = if side == "ref" {
                            &old.ref_shape
                        } else {
                            &old.cand_shape
                        };
                        row["previous"] = json!(shape);
                        row["measured_previous"] = json!(self.prior.is_some().then_some(shape));
                    }
                    rows.push(row);
                }
            }
        }
        rows
    }

    pub(crate) fn row(&self, i: usize) -> Value {
        let c = &self.report.cases[i];
        let rec = &self.evidence["cases"][i];
        let review = &self.review["cases"][i];
        let mut row = json!({"sample":i+1,"current":round(c,&rec["current"],&review["explain"]),
            "contracts":self.contracts(i),"gaps":gaps(c,review,self.report.mode)});
        if let Some(old) = self.previous {
            let trial = self
                .prior
                .map(|p| &p.trials["cases"][i])
                .unwrap_or(&Value::Null);
            row["previous"] = round(&old.cases[i], &rec["prior"], trial);
            row["change"] = review["change"].clone();
        }
        if review["original"]["verified"] == false {
            row["original"] = review["original"].clone();
        }
        row
    }
}
