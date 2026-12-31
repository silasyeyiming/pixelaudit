//! Validate the two inventories independently. This path never calls the
//! pairwise measurement engine and never writes, launches or repairs anything.
use super::{Record, Side, read_attachment};
use crate::{
    error::{Code, Failure, Result, require},
    format::{Mode, Policy, STAGES, Stage, Suite},
    metrics, originals, storage,
};
use serde_json::{Value, json};
use std::path::Path;

#[derive(Default)]
struct Findings {
    total: usize,
    shown: Vec<Value>,
}

impl Findings {
    fn add(
        &mut self,
        sample: Option<usize>,
        stage: Option<Stage>,
        code: Code,
        meta: Option<&crate::format::Meta>,
    ) {
        self.total += 1;
        if self.shown.len() < 8 {
            self.shown
                .push(json!({"sample":sample,"stage":stage,"code":code,
                "declared_dtype":meta.map(|m|m.dtype),"declared_sha256":meta.map(|m|&m.sha256)}));
        }
    }
}

fn inspect(side: &Side, other: &Side, suite: &Suite, policy: &Policy) -> Value {
    let mut problems = Findings::default();
    let mut verified = 0;
    let mut declared = 0;
    let mut u8_count = 0;
    let mut f32_count = 0;
    let mut i8_count = 0;
    let mut f16_count = 0;
    if side.cases.len() != suite.cases.len() {
        problems.add(None, None, Code::CaseSet, None);
    }
    for (i, sample) in suite.cases.iter().enumerate() {
        let n = Some(i + 1);
        let record = Record::new(side, sample, true);
        if let Some(code) = record.error {
            problems.add(n, None, code, None);
        }
        let peer = Record::new(other, sample, true);
        for stage in STAGES {
            let required = stage.active(policy.mode) && stage != Stage::Resized;
            let Some(meta) = record.meta(stage) else {
                if required {
                    problems.add(n, Some(stage), Code::Missing, None);
                }
                continue;
            };
            declared += 1;
            let array = match read_attachment(&side.root, meta) {
                Ok(a) => a,
                Err(e) => {
                    problems.add(n, Some(stage), e.code, Some(meta));
                    continue;
                }
            };
            verified += 1;
            match array.dtype {
                crate::format::Dtype::U8 => u8_count += 1,
                crate::format::Dtype::I8 => i8_count += 1,
                crate::format::Dtype::F16 => f16_count += 1,
                crate::format::Dtype::F32 => f32_count += 1,
            }
            if record.error.is_some()
                || !stage.active(policy.mode)
                || (stage == Stage::Resized && peer.meta(stage).is_none())
            {
                continue;
            }
            let q = meta.quantization_issue(stage, policy);
            if !meta.abi(stage, policy) || q == Some(Code::Abi) {
                problems.add(n, Some(stage), Code::Abi, Some(meta));
            }
            if q == Some(Code::Missing) {
                problems.add(n, Some(stage), Code::Missing, Some(meta));
            }
            let extent = match stage {
                Stage::Decoded => Some(sample.wh),
                Stage::Letterbox | Stage::ModelInput => Some(policy.target_wh),
                Stage::Resized => None,
            };
            if extent.is_some_and(|wh| wh != array.wh) {
                problems.add(n, Some(stage), Code::Shape, Some(meta));
            }
            for code in metrics::facts(&array, policy.range(stage)) {
                problems.add(n, Some(stage), code, Some(meta));
            }
        }
        if policy.mode == Mode::Full && record.error.is_none() {
            let mut codes = vec![];
            record.check_geometry(&mut codes);
            for code in codes {
                problems.add(n, Some(Stage::Letterbox), code, None);
            }
        }
    }
    let mut dtypes = json!({"|u1":u8_count,"<f4":f32_count});
    if i8_count > 0 {
        dtypes["|i1"] = json!(i8_count);
    }
    if f16_count > 0 {
        dtypes["<f2"] = json!(f16_count);
    }
    json!({"run_sha256":side.hash,"declared":declared,"verified":verified,
        "dtypes":dtypes,"finding_count":problems.total,
        "findings":problems.shown})
}

pub(crate) fn records(paths: [&Path; 4], originals: Option<&Path>) -> Result<Value> {
    let [suite_path, policy_path, reference, candidate] = paths;
    let (mut suite, suite_hash) =
        storage::read_json::<Suite>(suite_path).map_err(|e| e.object("--suite"))?;
    suite.validate().map_err(|e| e.object("--suite"))?;
    suite.cases.sort_by(|a, b| a.id.cmp(&b.id));
    let (policy, policy_hash) =
        storage::read_json::<Policy>(policy_path).map_err(|e| e.object("--policy"))?;
    let proof = policy
        .needs_capacity_proof(&suite)
        .map_err(|e| e.object("--policy"))?;
    let load = |dir, pos| Side::load(dir, &suite, &suite_hash, None, pos, originals.is_some());
    let a = load(reference, 2).map_err(|e| e.object("--ref"))?;
    let b = load(candidate, 3).map_err(|e| e.object("--cand"))?;
    require(a.id != b.id, Code::CaseSet, "两端需要独立采集")
        .map_err(|e| e.at(Failure::SameRunId))?;
    let audit = originals
        .map(|path| originals::verify(path, &suite, &a.cases, &b.cases))
        .transpose()
        .map_err(|e| e.object("--originals"))?;
    let invalid = audit
        .as_ref()
        .map(|v| v.cases.iter().filter(|c| !c.verified()).count() + v.extra);
    let left = inspect(&a, &b, &suite, &policy);
    let right = inspect(&b, &a, &suite, &policy);
    let ready = invalid.unwrap_or_default() == 0
        && left["finding_count"] == 0
        && right["finding_count"] == 0;
    let mut doc = json!({"suite_sha256":suite_hash,"policy_sha256":policy_hash,"samples":suite.cases.len(),
        "mode":policy.mode,"target_wh":policy.target_wh,"original_issues":invalid,
        "capacity_requires_actual_sizes":proof,"ref":left,"cand":right,"ready":ready});
    if policy.schema > 1 {
        doc["policy_schema"] = json!(policy.schema);
        doc["model_input"] = json!(policy.input());
    }
    Ok(crate::preflight::with_originals(doc, &suite))
}
