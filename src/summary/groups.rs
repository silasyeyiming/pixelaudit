//! Each ordinal joins one group. Keep the complete, collision-free equality
//! key only while scanning. A page reprojects just its representatives.
use super::{Input, Value, json};
use crate::{
    answer3,
    format::STAGES,
    report::{CaseResult, Status},
};
use serde::Serialize;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Serialize)]
struct Peak {
    min: f64,
    max: f64,
    min_sample: usize,
    max_sample: usize,
}

type Peaks = [Option<Peak>; STAGES.len()];

fn update(peaks: &mut Peaks, sample: usize, case: &CaseResult) {
    for (stage, slot) in STAGES.into_iter().zip(peaks) {
        let Some(m) = &case.stages.get(stage).metrics else {
            continue;
        };
        let v = m.max_abs;
        let p = slot.get_or_insert(Peak {
            min: v,
            max: v,
            min_sample: sample,
            max_sample: sample,
        });
        // Traversal is in original order. Ties retain the earliest ordinal.
        if v < p.min {
            p.min = v;
            p.min_sample = sample;
        }
        if v > p.max {
            p.max = v;
            p.max_sample = sample;
        }
    }
}

#[derive(Default)]
pub(super) struct Group {
    priority: u8,
    count: usize,
    members: Vec<[usize; 2]>,
    peaks: Peaks,
    previous: Peaks,
}

fn priority(case: &CaseResult, row: &Value) -> u8 {
    if case.status == Status::Incomplete {
        return u8::from(case.first_diff.is_none());
    }
    if row["issues"]
        .as_array()
        .is_some_and(|v| v.iter().any(|issue| issue["change"] == "NEW"))
    {
        return 2;
    }
    if case.status == Status::Diff {
        3
    } else if row["change"] == "resolved" {
        4
    } else {
        5
    }
}

fn key(input: &Input<'_>, i: usize, mut row: Value) -> Vec<u8> {
    // Preserve the /3 axes and issue identity, including field-level ABI,
    // geometry, declared layout/shape, unknowns and both SHAPE meanings.
    // Physical extents may differ from declarations or survive without them.
    row.as_object_mut().unwrap().remove("sample");
    row["original"] = input.review["cases"][i]["original"].clone();
    row["attachments"] = input.review["cases"][i]["attachments"].clone();
    for (name, report) in [
        ("current", Some(input.report)),
        ("previous", input.previous),
    ] {
        let Some(report) = report else { continue };
        let case = &report.cases[i];
        for stage in STAGES {
            let measured = case.stages.get(stage);
            let d = &mut row[name]["stages"][stage.name()];
            d["physical"] = json!([measured.ref_shape, measured.cand_shape]);
            let numeric = d["numeric"].as_object_mut().unwrap();
            // Values vary inside a pattern. Counts, coordinates, relation and
            // reasons for missing facts stay in the key, including null.
            numeric.remove("max_abs");
            numeric.remove("mean_abs");
        }
    }
    // A single bounded JSON value with string keys and only finite numbers.
    serde_json::to_vec(&row).expect("serializable summary key")
}

pub(super) fn collect(input: &Input<'_>) -> Vec<Group> {
    let mut groups = BTreeMap::new();
    for (i, case) in input.report.cases.iter().enumerate() {
        let sample = i + 1;
        let row = answer3::row(input, i);
        let priority = priority(case, &row);
        let g = groups.entry(key(input, i, row)).or_insert_with(|| Group {
            priority,
            ..Group::default()
        });
        g.count += 1;
        if let Some([_, end]) = g.members.last_mut()
            && *end + 1 == sample
        {
            *end = sample;
        } else {
            g.members.push([sample, sample]);
        }
        update(&mut g.peaks, sample, case);
        if let Some(old) = input.previous {
            update(&mut g.previous, sample, &old.cases[i]);
        }
    }
    let mut groups: Vec<_> = groups.into_values().collect();
    groups.sort_unstable_by_key(|g| (g.priority, g.count, g.first()));
    groups
}

pub(super) fn overview(round: &Value) -> Value {
    json!({
        "status":round["status"], "first_diff":round["first_diff"],
        "first_numeric":round["first_numeric"], "first_contract":round["first_contract"],
        "final_input":round["final_input"]
    })
}

pub(super) fn stage_summary(stage: &Value) -> Value {
    let n = &stage["numeric"];
    json!({
        "status":stage["status"], "coverage":stage["coverage"],
        "semantics":stage["semantics"], "relation":n["relation"], "reason":n["reason"],
        "over_tolerance_pixels":n["over_tolerance_pixels"],
        "over_tolerance_elements":n["over_tolerance_elements"],
        "nonzero_elements":n["nonzero_elements"],
        "first_over_xyc":n["first_over_xyc"], "max_at_xyc":n["max_at_xyc"]
    })
}

impl Group {
    pub(super) fn first(&self) -> usize {
        self.members[0][0]
    }

    pub(super) fn render(&self, input: &Input<'_>) -> Value {
        let item = answer3::row(input, self.first() - 1);
        let case = &input.report.cases[self.first() - 1];
        let current = &item["current"];
        let mut out = overview(current);
        out["count"] = json!(self.count);
        out["representative"] = json!(self.first());
        out["members"] = json!(self.members);
        out["issues"] = item["issues"].clone();
        out["gaps"] = item["gaps"].clone();
        out["change"] = item["change"].clone();
        for (i, stage) in STAGES.into_iter().enumerate() {
            let k = stage.name();
            let mut d = stage_summary(&current["stages"][k]);
            d["max_abs"] = json!(self.peaks[i]);
            let result = case.stages.get(stage);
            if result.codes.contains(&crate::error::Code::Shape) {
                d["ref_shape"] = json!(result.ref_shape);
                d["cand_shape"] = json!(result.cand_shape);
            }
            out["stages"][k] = d;
            if input.previous.is_some() {
                out["previous_max_abs"][k] = json!(self.previous[i]);
            }
        }
        out
    }
}
