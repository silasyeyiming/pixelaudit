//! Local attachment integrity is distinct from permission to compare a pair.
//! No file paths, case identifiers or original values cross this boundary.
use crate::{
    error::{Code, Result, require},
    format::{Channels, Dtype, Layout, MAX_JSON, STAGES, Stage, Trace},
    report::{CaseResult, StageResult, Status},
    storage,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

const SIDES: [&str; 2] = ["ref", "cand"];

#[derive(Clone, Copy, Debug)]
pub enum Mark {
    Verified,
    Failed(Code),
    Absent,
    NoRecord,
    Unchecked,
}

impl Mark {
    fn parts(self) -> (&'static str, Option<String>) {
        match self {
            Self::Verified => ("VERIFIED", None),
            Self::Failed(code) => ("FAILED", Some(code.to_string())),
            Self::Absent => ("ABSENT", Some("NOT_DECLARED".into())),
            Self::NoRecord => ("ABSENT", Some("NO_RECORD".into())),
            Self::Unchecked => ("UNCHECKED", Some("NO_AUDIT".into())),
        }
    }
    fn value(self) -> Value {
        let (state, reason) = self.parts();
        json!({"state":state,"reason":reason})
    }
}

#[derive(Default, Serialize)]
struct Counts {
    declared: usize,
    verified: usize,
    failed: usize,
    unchecked: usize,
    absent: usize,
    reasons: BTreeMap<String, usize>,
}
impl Counts {
    fn increment(&mut self, mark: Mark) {
        match mark {
            Mark::Verified => self.verified += 1,
            Mark::Failed(_) => self.failed += 1,
            Mark::Absent | Mark::NoRecord => self.absent += 1,
            Mark::Unchecked => self.unchecked += 1,
        }
        self.declared = self.verified + self.failed + self.unchecked;
        if let Some(code) = mark.parts().1 {
            *self.reasons.entry(code).or_default() += 1;
        }
    }
}
// Preserve the typed, bounded declaration actually consumed by the engine.
// No file name, user metadata or raw array value is retained here.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Declaration {
    pub dtype: Dtype,
    pub layout: Layout,
    pub channels: Channels,
    pub shape: Vec<usize>,
    #[serde(
        default,
        deserialize_with = "crate::format::present",
        skip_serializing_if = "Option::is_none"
    )]
    pub quantization: Option<crate::format::Quantization>,
}

#[derive(Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StageFacts {
    #[serde(rename = "ref")]
    pub reference: Option<Declaration>,
    pub cand: Option<Declaration>,
    pub nonzero_elements: Option<usize>,
    pub first_over_xyc: Option<[usize; 3]>,
}

pub type Round = BTreeMap<&'static str, StageFacts>;
type Record = BTreeMap<&'static str, [Mark; 2]>;
#[derive(Default)]
pub struct Audit {
    rows: Vec<Record>,
    pub facts: Vec<Round>,
    pub source_wh: Vec<crate::format::Wh>,
    extra: Vec<Value>,
    total: Counts,
    by_side: BTreeMap<&'static str, BTreeMap<&'static str, Counts>>,
    pub digest: Option<String>,
}
impl Audit {
    pub fn begin(&mut self, records: [Option<&Trace>; 2]) {
        self.rows.push(Record::new());
        self.facts.push(
            STAGES
                .into_iter()
                .map(|s| {
                    let [reference, cand] = records.map(|r| {
                        r?.stages.get(s).map(|m| Declaration {
                            dtype: m.dtype,
                            layout: m.layout,
                            channels: m.channels,
                            shape: m.shape.clone(),
                            quantization: m.quantization,
                        })
                    });
                    (
                        s.name(),
                        StageFacts {
                            reference,
                            cand,
                            ..Default::default()
                        },
                    )
                })
                .collect(),
        );
    }
    pub fn measured(&mut self, stage: Stage, count: usize, first: Option<[usize; 3]>) {
        let fact = self
            .facts
            .last_mut()
            .and_then(|row| row.get_mut(stage.name()))
            .expect("measurement follows begin");
        fact.nonzero_elements = Some(count);
        fact.first_over_xyc = first;
    }
    fn count(&mut self, side: usize, key: Stage, mark: Mark) {
        self.total.increment(mark);
        self.by_side
            .entry(SIDES[side])
            .or_default()
            .entry(key.name())
            .or_default()
            .increment(mark);
    }
    pub fn record(&mut self, key: Stage, pair: [Mark; 2]) {
        self.rows
            .last_mut()
            .expect("begin before stages")
            .insert(key.name(), pair);
        for (side, mark) in pair.into_iter().enumerate() {
            self.count(side, key, mark);
        }
    }
    pub fn extra(&mut self, side: usize, position: usize, key: Stage, mark: Mark) {
        self.count(side, key, mark);
        self.extra.push(json!({"side":SIDES[side],"sorted_record":position,"stage":key,"attachment":mark.value()}));
    }
    pub fn summary(&self) -> Value {
        let mut out = json!(self.total);
        out["by_side"] = json!(self.by_side);
        out
    }
    pub(crate) fn pair(&self, index: usize, key: Stage) -> [Mark; 2] {
        self.rows
            .get(index)
            .and_then(|r| r.get(key.name()))
            .copied()
            .unwrap_or([Mark::Unchecked; 2])
    }
    pub fn errors(&self, cases: &[CaseResult]) -> BTreeMap<Code, usize> {
        let mut counts = BTreeMap::new();
        for (i, c) in cases.iter().enumerate() {
            let mut codes = BTreeSet::new();
            for k in STAGES {
                codes.extend(c.stages.get(k).codes.iter().copied());
                for mark in self.pair(i, k) {
                    if let Mark::Failed(code) = mark {
                        codes.insert(code);
                    }
                }
            }
            for code in codes {
                *counts.entry(code).or_insert(0) += 1;
            }
        }
        counts
    }
    pub fn checks(&self, index: usize, c: &CaseResult) -> Value {
        let mut checks = json!({});
        for key in STAGES {
            let d = c.stages.get(key);
            let [a, b] = self.pair(index, key);
            let mut evidence = groups(d, true);
            for (name, mark) in [("ref", a), ("cand", b)] {
                if let Mark::Failed(code) = mark {
                    let reasons = evidence[name].as_array_mut().unwrap();
                    let value = json!(code);
                    if !reasons.contains(&value) {
                        reasons.push(value);
                    }
                }
            }
            checks[key.name()] = json!({"ref":a.value(),"cand":b.value(),
                "numeric":numeric(d),"contract":groups(d,false),"evidence":evidence});
            if d.codes.contains(&Code::Abi)
                && let Some(facts) = self.facts.get(index).and_then(|row| row.get(key.name()))
            {
                let sides = [facts.reference.as_ref(), facts.cand.as_ref()];
                let [ref_meta, cand_meta] = std::array::from_fn(|i| {
                    let codes = if i == 0 { &d.ref_codes } else { &d.cand_codes };
                    sides[i].filter(|_| codes.contains(&Code::Abi)).map(|m| {
                        json!({
                            "dtype":m.dtype,"layout":m.layout,"channels":m.channels
                        })
                    })
                });
                checks[key.name()]["declared"] = json!({"ref":ref_meta,"cand":cand_meta});
            }
        }
        checks
    }
    pub fn encode(&mut self, report: &[u8]) -> Result<Vec<u8>> {
        let mut cases = Vec::with_capacity(self.rows.len());
        for (i, row) in self.rows.iter().enumerate() {
            require(row.len() == STAGES.len(), Code::Schema, "附件核验未完成")?;
            let mut stages = json!({});
            for key in STAGES {
                let [a, b] = self.pair(i, key);
                stages[key.name()] = json!({"ref":a.value(),"cand":b.value()});
            }
            cases.push(json!({"sample":i+1,"stages":stages}));
        }
        let doc = json!({"format":"pixelaudit.attachments/1","report_sha256":storage::sha(report),
            "summary":self.summary(),"cases":cases,"outside_suite":self.extra});
        let mut bytes =
            serde_json::to_vec(&doc).map_err(|_| Code::Schema.err("无法编码附件核验"))?;
        bytes.push(b'\n');
        require(
            bytes.len() <= MAX_JSON,
            Code::Limit,
            "附件核验记录超过 8 MiB",
        )?;
        self.digest = Some(storage::sha(&bytes));
        Ok(bytes)
    }
}
fn groups(d: &StageResult, evidence: bool) -> Value {
    let keep = |code: &&Code| code.evidence() == evidence && **code != Code::Value;
    let side = |codes: &[Code]| codes.iter().filter(keep).copied().collect::<Vec<_>>();
    let pair: Vec<_> = d
        .codes
        .iter()
        .filter(keep)
        .filter(|k| !d.ref_codes.contains(k) && !d.cand_codes.contains(k))
        .collect();
    json!({"ref":side(&d.ref_codes),"cand":side(&d.cand_codes),"pair":pair})
}
pub fn numeric(d: &StageResult) -> &'static str {
    match &d.metrics {
        Some(m) if m.different_elements > 0 => "DIFF",
        Some(m) if m.max_abs == 0. => "EQUAL",
        Some(_) => "WITHIN_TOLERANCE",
        None if d.status == Status::Skip => "SKIP",
        None => "UNAVAILABLE",
    }
}

// A per-side ledger for handover. Absent evidence stays distinct from
// a failed attachment and from an intentionally unmeasured stage.
impl Audit {
    pub fn ledger(&self, index: usize) -> Value {
        let mut result = json!({});
        for (side, name) in SIDES.iter().enumerate() {
            let mut counts = Counts::default();
            let mut gaps = json!({});
            for stage in STAGES {
                let mark = self.pair(index, stage)[side];
                counts.increment(mark);
                if !matches!(mark, Mark::Verified) {
                    gaps[stage.name()] = mark.value();
                }
            }
            let mut entry = json!(counts);
            entry["gaps"] = gaps;
            result[*name] = entry;
        }
        result
    }
}

impl Mark {
    fn parse(v: &Value) -> Result<Self> {
        let bad = || Code::Schema.err("未知附件标记");
        let m = match (v["state"].as_str(), v["reason"].as_str()) {
            (Some("VERIFIED"), None) => Self::Verified,
            (Some("ABSENT"), Some("NO_RECORD")) => Self::NoRecord,
            (Some("ABSENT"), Some("NOT_DECLARED")) => Self::Absent,
            (Some("FAILED"), Some(_)) => {
                let code = serde_json::from_value(v["reason"].clone()).map_err(|_| bad())?;
                require(
                    matches!(
                        code,
                        Code::Schema
                            | Code::Hash
                            | Code::Missing
                            | Code::Limit
                            | Code::UnsafePath
                            | Code::Io
                    ),
                    Code::Schema,
                    "无效附件失败原因",
                )?;
                Self::Failed(code)
            }
            _ => return Err(bad()),
        };
        require(m.value() == *v, Code::Schema, "附件状态矛盾")?;
        Ok(m)
    }
}

impl Audit {
    /// Rebuild totals from the individually bound checks (including
    /// off-suite attachments). Empty slots never count as verified files.
    pub fn restore(
        doc: &Value,
        digest: String,
        report: &crate::report::Report,
        binding: &str,
    ) -> Result<Self> {
        let check = |ok| require(ok, Code::Schema, "附件与报告不一致");
        let mut audit = Self::default();
        check(
            doc.as_object().is_some_and(|m| m.len() == 5)
                && doc["format"] == "pixelaudit.attachments/1"
                && doc["report_sha256"] == binding
                && doc["cases"]
                    .as_array()
                    .is_some_and(|rows| rows.len() == report.cases.len()),
        )?;
        for (i, c) in report.cases.iter().enumerate() {
            let row = &doc["cases"][i];
            check(
                row["sample"] == i + 1
                    && row.as_object().is_some_and(|m| m.len() == 2)
                    && row["stages"]
                        .as_object()
                        .is_some_and(|m| m.len() == STAGES.len()),
            )?;
            audit.begin([None, None]);
            let mut absent = [None; 2];
            for stage in STAGES {
                let d = c.stages.get(stage);
                let v = &row["stages"][stage.name()];
                check(v.as_object().is_some_and(|m| m.len() == 2))?;
                let pair = [Mark::parse(&v["ref"])?, Mark::parse(&v["cand"])?];
                let skip = !stage.active(report.mode)
                    || (stage == Stage::Resized
                        && (d.ref_shape.is_none() || d.cand_shape.is_none()));
                for (side, mark) in pair.iter().enumerate() {
                    let (shape, codes) = if side == 0 {
                        (&d.ref_shape, &d.ref_codes)
                    } else {
                        (&d.cand_shape, &d.cand_codes)
                    };
                    let missing = matches!(mark, Mark::NoRecord);
                    check(
                        absent[side]
                            .replace(missing)
                            .is_none_or(|old| old == missing)
                            && missing == codes.contains(&Code::CaseSet)
                            && shape.is_some() == matches!(mark, Mark::Verified | Mark::Failed(_)),
                    )?;
                    if d.metrics.is_some() {
                        check(matches!(mark, Mark::Verified))?;
                    }
                    if codes.contains(&Code::SourceMismatch) || missing {
                        check(codes.len() == 1)?;
                    } else {
                        match mark {
                            Mark::Failed(code) => check(codes.contains(code))?,
                            Mark::Absent if !skip => check(codes.contains(&Code::Missing))?,
                            Mark::Verified => check(!codes.iter().any(|k| {
                                k.evidence()
                                    && !(stage == Stage::ModelInput
                                        && *k == Code::Missing
                                        && d.quantization_missing(side))
                                    && !(stage == Stage::Letterbox
                                        && matches!(k, Code::Missing | Code::GeometryInvalid))
                            }))?,
                            _ => (),
                        }
                    }
                }
                audit.record(stage, pair);
            }
        }
        let extra = doc["outside_suite"]
            .as_array()
            .ok_or_else(|| Code::Schema.err("缺少额外附件表"))?;
        let mut seen = BTreeSet::new();
        check(extra.is_empty() || !report.errors.is_empty())?;
        for row in extra {
            let side = SIDES
                .iter()
                .position(|&s| row["side"] == s)
                .ok_or_else(|| Code::Schema.err("额外附件侧无效"))?;
            let pos = row["sorted_record"].as_u64().unwrap_or(0) as usize;
            let key: Stage = serde_json::from_value(row["stage"].clone())
                .map_err(|_| Code::Schema.err("额外附件阶段无效"))?;
            let mark = Mark::parse(&row["attachment"])?;
            check(
                (1..=1000).contains(&pos)
                    && seen.insert((side, pos, key.name()))
                    && matches!(mark, Mark::Verified | Mark::Failed(_)),
            )?;
            audit.extra(side, pos, key, mark);
        }
        check(doc["summary"] == audit.summary() && extra == &audit.extra)?;
        audit.digest = Some(digest);
        Ok(audit)
    }
}
