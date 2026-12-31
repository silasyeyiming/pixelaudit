//! Join observations after changes_from has proved exact sample identity,
//! reference, engine, producer, policy and coverage. A symptom is not a cause.
use super::facts::side;
use crate::{
    error::Code,
    format::STAGES,
    report::{CaseResult, StageResult, Status},
};
use serde_json::{Value, json};
use std::collections::BTreeSet;

#[derive(Clone, Copy, Ord, PartialOrd, Eq, PartialEq)]
struct Key {
    side: &'static str,
    code: Code,
    field: Option<&'static str>,
}

// SHAPE has two independent meanings. A target violation on one side
// and different physical array shapes can both be observed. The legacy
// aggregate codes deduplicate them, so reconstruct the pair only from a
// checked pair, never from filenames or unchecked manifest declarations.
fn pair_shape(d: &StageResult, stage: &Value) -> bool {
    d.ref_shape
        .as_ref()
        .zip(d.cand_shape.as_ref())
        .is_some_and(|(a, b)| a != b)
        && !d.codes.contains(&Code::OriginalInvalid)
        && ["ref", "cand"].into_iter().all(|name| {
            matches!(
                stage["rules"][name]["shape"].as_str(),
                Some("COMPLIANT" | "CONFLICT")
            )
        })
}

fn collect(d: &StageResult, stage: &Value, fields: bool) -> BTreeSet<Key> {
    let mut keys = BTreeSet::new();
    for name in ["ref", "cand", "pair"] {
        let codes = if name == "pair" {
            d.codes.as_slice()
        } else {
            side(d, name == "ref").0
        };
        for &code in codes {
            // Integrity failures belong to gaps, and do not imply an old
            // violation is gone. Keep geometry evidence failures visible there.
            if code.evidence()
                || (name == "pair"
                    && (d.ref_codes.contains(&code) || d.cand_codes.contains(&code))
                    && !(code == Code::Shape && pair_shape(d, stage)))
            {
                continue;
            }
            let mut add = |field| {
                keys.insert(Key {
                    side: name,
                    code,
                    field,
                });
            };
            if code == Code::Abi && fields {
                let mut any = false;
                for f in ["dtype", "layout", "channels", "quantization"] {
                    if stage["rules"][name][f] == "CONFLICT" {
                        add(Some(f));
                        any = true;
                    }
                }
                if any {
                    continue;
                }
            }
            add(None);
        }
    }
    keys
}

fn testable(key: Key, d: &StageResult, stage: &Value, is_input: bool) -> bool {
    if matches!(d.status, Status::Incomplete | Status::Skip) {
        return false;
    }
    match key.code {
        Code::Value => d.metrics.is_some(),
        Code::Geometry => !d.codes.contains(&Code::GeometryInvalid),
        Code::Range | Code::Nonfinite => {
            let (codes, shape) = side(d, key.side == "ref");
            let declared = &stage["rules"][key.side]["declared"]["dtype"];
            // Report-only history may omit the physical dtype. Only rely
            // on the contract if that side had no unclassified ABI error.
            let dtype = if declared.is_null() && is_input && !codes.contains(&Code::Abi) {
                &stage["rules"]["expected"]["dtype"]
            } else {
                declared
            };
            let tested =
                dtype == "<f4" || dtype == "<f2" || (key.code == Code::Range && dtype == "|i1");
            tested
                && shape.is_some()
                && (key.code != Code::Range || !codes.contains(&Code::Nonfinite))
        }
        _ => true,
    }
}

pub(super) fn for_sample(
    current: &CaseResult,
    previous: Option<&CaseResult>,
    row: &Value,
    has_prior: bool,
) -> Vec<Value> {
    let mut out = Vec::new();
    for stage in STAGES {
        let key = stage.name();
        let now = current.stages.get(stage);
        let old = previous.map(|c| c.stages.get(stage));
        let current_stage = &row["current"]["stages"][key];
        let previous_stage = &row["previous"]["stages"][key];
        let now_keys = collect(now, current_stage, old.is_none() || has_prior);
        let old_keys = old
            .map(|d| collect(d, previous_stage, has_prior))
            .unwrap_or_default();
        for &issue in old_keys.union(&now_keys) {
            let was = old_keys.contains(&issue);
            let is = now_keys.contains(&issue);
            let change = match old {
                None => "OBSERVED",
                Some(_) if was && is => "PERSISTENT",
                Some(_)
                    if was
                        && testable(
                            issue,
                            now,
                            current_stage,
                            stage == crate::format::Stage::ModelInput,
                        ) =>
                {
                    "NO_LONGER_OBSERVED"
                }
                Some(before)
                    if is
                        && testable(
                            issue,
                            before,
                            previous_stage,
                            stage == crate::format::Stage::ModelInput,
                        ) =>
                {
                    "NEW"
                }
                Some(_) => "UNVERIFIED",
            };
            out.push(
                json!({"stage":stage,"side":issue.side,"code":issue.code,"field":issue.field,
                "change":change,"observed_current":is,"observed_previous":old.map(|_|was)}),
            );
        }
    }
    out
}
