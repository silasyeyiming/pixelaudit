//! Optional read-only hypotheses. Each observation borrows the exact validated
//! arrays only after the official stage result is final. Never reopen evidence,
//! retain image data, infer geometry from pixels or feed a trial into a verdict.
pub(crate) mod layout;
use crate::{
    error::{Code, Result, require},
    explain,
    format::{Channels, Dtype, Evidence, Geometry, MAX_JSON, Policy, Stage, Trace},
    npy::Array,
    quick::Quick,
    report::{Report, StageResult},
    storage,
};
pub use layout::layout_trial;
use serde_json::{Value, json};

pub const FORMAT: &str = "pixelaudit.explain/1";
pub const NOTE: &str = "本地试算可能含敏感的实测边带色值。只验证所见区域或数值关系，不改变判定。不能证明实际经过 FP16，不能裁定正确配置或责任端。可试算时，残差按原容差及原参考值统计。";
const ARRAY_NOTE: &str = "仅验证数值关系，不能证明实际经过 FP16、定位上游步骤或裁定责任端。可试算时，残差按原容差及原参考值统计。";

pub struct Finished<'a> {
    pub stage: Stage,
    pub resize_gap: bool,
    pub result: &'a StageResult,
    pub arrays: [Option<&'a Array>; 2],
    pub geometry: [Option<Geometry>; 2],
    pub policy: &'a Policy,
}

fn precision(d: &StageResult, arrays: [Option<&Array>; 2], atol: f64, rtol: f64) -> Value {
    let [Some(a), Some(b)] = arrays else {
        return explain::no_fp16("MISSING");
    };
    if d.codes.contains(&Code::Abi)
        || d.codes.contains(&Code::Shape)
        || a.dtype != Dtype::F32
        || b.dtype != a.dtype
        || a.layout != b.layout
        || a.shape != b.shape
    {
        return explain::no_fp16("INCOMPATIBLE");
    }
    if d.codes.contains(&Code::Nonfinite) {
        return explain::no_fp16("NONFINITE");
    }
    let Some(m) = &d.metrics else {
        return explain::no_fp16("INCOMPATIBLE");
    };
    explain::fp16(a, b, atol, rtol, m)
}

impl Finished<'_> {
    fn evaluate(&self) -> Value {
        let d = self.result;
        let unavailable = |reason| {
            if self.stage == Stage::Letterbox {
                explain::no_padding(reason)
            } else {
                explain::no_fp16(reason)
            }
        };
        if d.codes.contains(&Code::OriginalInvalid) {
            return unavailable("ORIGINAL_INVALID");
        }
        if d.codes.contains(&Code::SourceMismatch) {
            return unavailable("SOURCE_MISMATCH");
        }
        // A skipped stage may itself have a bad attachment. Its audit remains
        // visible even though the policy did not authorize a comparison.
        if !self.stage.active(self.policy.mode) {
            return unavailable("SKIP");
        }
        let [Some(a), Some(b)] = self.arrays else {
            return unavailable("MISSING");
        };
        if self.stage == Stage::ModelInput {
            return precision(d, self.arrays, self.policy.atol, self.policy.rtol);
        }
        if d.codes.contains(&Code::GeometryInvalid) {
            return unavailable("GEOMETRY_INVALID");
        }
        let [Some(ga), Some(gb)] = self.geometry else {
            return unavailable("GEOMETRY_MISSING");
        };
        if [ga, gb].iter().any(|g| g.evidence == Evidence::Derived) {
            return unavailable("GEOMETRY_MISSING");
        }
        if ga.canvas() != a.wh || gb.canvas() != b.wh {
            return unavailable("GEOMETRY_INVALID");
        }
        if self.resize_gap {
            return unavailable("MISSING");
        }
        if ga.resized_wh != gb.resized_wh || ga.pad_ltrb != gb.pad_ltrb {
            return unavailable("GEOMETRY_MISMATCH");
        }
        if d.codes.contains(&Code::Abi) || d.codes.contains(&Code::Shape) || d.metrics.is_none() {
            return unavailable("INCOMPATIBLE");
        }
        explain::padding(a, b, ga, gb)
    }
}

#[derive(Default)]
pub struct Trials {
    rows: Option<Vec<Value>>,
    pub doc: Option<Value>,
    pub digest: Option<String>,
    pub guided: bool,
    paired_rgb: bool,
}

fn encode(doc: &Value) -> Result<Vec<u8>> {
    let mut data = serde_json::to_vec(doc).map_err(|_| Code::Schema.err("无法编码试算详情"))?;
    data.push(b'\n');
    require(data.len() <= MAX_JSON, Code::Limit, "试算详情超过 8 MiB")?;
    Ok(data)
}

impl Trials {
    pub fn configure(&mut self, enabled: bool, guided: bool) {
        self.rows = enabled.then(Vec::new);
        self.guided = guided;
    }
    pub fn begin(&mut self, records: [Option<&Trace>; 2]) {
        if let Some(rows) = &mut self.rows {
            self.paired_rgb = records.into_iter().all(|r| {
                r.and_then(|v| v.stages.model_input.as_ref())
                    .is_some_and(|m| m.channels == Channels::Rgb)
            });
            rows.push(json!({"sample":rows.len()+1}));
        }
    }
    pub fn record(&mut self, stage: &Finished<'_>) {
        if let Some(row) = self.rows.as_mut().and_then(|v| v.last_mut()) {
            let field = match stage.stage {
                Stage::Letterbox => "padding",
                Stage::ModelInput => "fp16",
                _ => return,
            };
            row[field] = stage.evaluate();
            let p = stage.policy;
            if self.paired_rgb
                && stage.stage == Stage::ModelInput
                && layout::possible(stage.result, p)
                && let [Some(a), Some(b)] = stage.arrays
                && a.wh == p.target_wh
                && let Some(trial) = layout_trial(a, b, p.atol, p.rtol)
            {
                row["layout_trial"] = trial;
            }
        }
    }
    pub fn finish(&mut self, r: &Report, report: &[u8]) -> Result<Option<Vec<u8>>> {
        let Some(rows) = self.rows.take() else {
            return Ok(None);
        };
        require(
            rows.len() == r.cases.len()
                && rows
                    .iter()
                    .all(|row| row["padding"].is_object() && row["fp16"].is_object()),
            Code::Schema,
            "试算结果不完整",
        )?;
        let mut doc = json!({"format":FORMAT, "scope":r.scope, "report_sha256":storage::sha(report),
            "atol":r.policy.atol, "rtol":r.policy.rtol, "note":NOTE});
        doc["cases"] = Value::Array(rows);
        let bytes = encode(&doc)?;
        self.digest = Some(storage::sha(&bytes));
        self.doc = Some(doc);
        Ok(Some(bytes))
    }
    pub fn bind(&self, result: &mut Value) {
        if let Some(sha) = &self.digest {
            result["explain_sha256"] = json!(sha);
            result["explain_note"] = json!(NOTE);
        }
    }
    pub fn attach(&self, i: usize, item: &mut Value) {
        if let Some(doc) = &self.doc {
            let example = &doc["cases"][i];
            item["explain"] = json!({"padding":example["padding"],"fp16":example["fp16"]});
        }
    }
}

pub struct QuickTrial {
    pub document: Value,
    pub raw: String,
    pub patch: Value,
}

pub fn quick(q: &Quick, report: &[u8], a: &Array, b: &Array) -> Result<QuickTrial> {
    let (atol, rtol) = q.effective_tolerances();
    let trial = precision(&q.result, [Some(a), Some(b)], atol, rtol);
    let hash = storage::sha(report);
    let mut document = json!({"format":FORMAT, "scope":"arrays", "report_sha256":hash,
        "ref_sha256":q.ref_sha256,"cand_sha256":q.cand_sha256,
        "atol":atol, "rtol":rtol, "fp16":trial, "note":ARRAY_NOTE});
    if let Some(aligned) = layout_trial(a, b, atol, rtol) {
        document["layout_trial"] = aligned;
    }
    let data = encode(&document)?;
    let patch = json!({"explain_sha256":storage::sha(&data),"report_sha256":hash,
        "explain_note":ARRAY_NOTE,"explain":{"fp16":trial}});
    let raw = String::from_utf8(data).map_err(|_| Code::Schema.err("无法编码试算详情"))?;
    Ok(QuickTrial {
        document,
        raw,
        patch,
    })
}
