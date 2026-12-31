mod parallel;
pub(crate) mod preflight;
use crate::{
    audit::Mark,
    error::{Cause, Code, Failure, Result, require},
    format::*,
    metrics,
    npy::{self, Array},
    report::{CaseResult, Details, Report, StageResult, Status},
    storage::{self, Root},
};
pub use parallel::Parallel;
use std::{collections::BTreeMap, path::Path};

pub enum Observation<'a> {
    Finished(crate::diagnostics::Finished<'a>),
    Audit {
        stage: Stage,
        marks: [Mark; 2],
    },
    Extra {
        side: usize,
        position: usize,
        stage: Stage,
        mark: Mark,
    },
    Begin {
        index: usize,
        total: usize,
        sample: &'a Sample,
        records: [Option<&'a Trace>; 2],
    },
    Values {
        id: &'a str,
        stage: Stage,
        left: &'a Array,
        right: &'a Array,
        channels: [Channels; 2],
        first: Option<[usize; 3]>,
        nonzero: usize,
        peak: Option<[usize; 3]>,
        anomaly: bool,
        spatial: &'a crate::spatial::Spatial,
    },
}
// Verify exactly the bytes consumed by the comparison. No path re-open
// between identity check and interpretation of these four documents.
fn approved(confirmed: Option<&[String; 4]>, index: usize, digest: &str) -> Result<()> {
    require(
        confirmed.is_none_or(|ids| ids[index] == digest),
        Code::Hash,
        "确认后文件已改变，已停止。请重新选择并确认套件、策略和两端清单",
    )
}

struct Side {
    root: Root,
    id: String,
    hash: String,
    producer: Producer,
    cases: BTreeMap<String, Trace>,
    positions: BTreeMap<String, usize>,
}
impl Side {
    fn load(
        dir: &Path,
        suite: &Suite,
        digest: &str,
        confirmed: Option<&[String; 4]>,
        position: usize,
        checking_originals: bool,
    ) -> Result<Self> {
        let root = Root::open(dir)?;
        let (run, hash) = root.manifest::<Run>()?;
        approved(confirmed, position, &hash)?;
        require(
            run.schema == 1 && token(&run.run_id, 64),
            Code::Schema,
            "run.schema / run_id",
        )?;
        require(
            run.suite_sha256 == digest,
            Code::Hash,
            "采集所用套件摘要与当前文件不符",
        )?;
        run.producer.validate(suite.kind)?;
        check_count(run.cases.len())?;
        let mut cases = BTreeMap::new();
        let mut budget = 0_u64;
        let mut positions = BTreeMap::new();
        for (index, trace) in run.cases.into_iter().enumerate() {
            require(
                token(&trace.id, 64) && (checking_originals || valid_hash(&trace.source_sha256)),
                Code::Schema,
                "run.cases 的 ID 或摘要无效",
            )?;
            if let Some(g) = trace.geometry {
                require(
                    g.valid()
                        && (suite.kind == Kind::Synthetic || g.evidence != Evidence::Synthetic),
                    Code::Schema,
                    "几何值或来源无效",
                )?;
            }
            for (stage, m) in STAGES
                .iter()
                .filter_map(|&s| trace.stages.get(s).map(|m| (s, m)))
            {
                require(
                    m.valid_quantization(stage),
                    Code::Schema,
                    "量化元数据仅可用于 INT8 模型输入，scale 须为正有限值",
                )?;
                require(valid_hash(&m.sha256), Code::Schema, "数组摘要格式不正确")?;
                let size = npy::byte_count(&m.shape, m.dtype)? as u64;
                let actual = root
                    .array(&m.file)
                    .and_then(|file| Ok(file.metadata()?.len()))
                    .unwrap_or(0);
                budget += actual.max(size);
                require(
                    budget <= MAX_TOTAL,
                    Code::Limit,
                    "单侧数组超过 16 GiB，请拆分套件",
                )?;
            }
            positions.insert(trace.id.clone(), index);
            require(
                cases.insert(trace.id.clone(), trace).is_none(),
                Code::CaseSet,
                "重复样本 ID",
            )?;
        }
        Ok(Self {
            root,
            id: run.run_id,
            hash,
            producer: run.producer,
            cases,
            positions,
        })
    }
}
fn read_attachment(root: &Root, m: &Meta) -> Result<Array> {
    Array::read(root.array(&m.file)?, Some(m), None)
}
struct Record<'a> {
    root: &'a Root,
    trace: Option<&'a Trace>,
    error: Option<Code>,
    redact_logs: bool,
}
impl<'a> Record<'a> {
    fn new(side: &'a Side, s: &Sample, redact_logs: bool) -> Self {
        let trace = side.cases.get(&s.id);
        let error = match trace {
            None => Some(Code::CaseSet),
            Some(t) if t.source_sha256 != s.source_sha256 => Some(Code::SourceMismatch),
            _ => None,
        };
        Self {
            root: &side.root,
            trace,
            error,
            redact_logs,
        }
    }
    fn meta(&self, key: Stage) -> Option<&Meta> {
        self.trace?.stages.get(key)
    }
    fn geometry(&self, mode: Mode) -> Option<Geometry> {
        if self.error.is_some() || mode == Mode::Input {
            return None;
        }
        self.trace?.geometry
    }
    fn read(
        &self,
        key: Stage,
        skip: bool,
        sample: &Sample,
        policy: &Policy,
        codes: &mut Vec<Code>,
        log: &mut String,
    ) -> (Option<Array>, Mark) {
        if let Some(code) = self.error {
            codes.push(code);
        }
        let Some(m) = self.meta(key) else {
            if !skip && self.error.is_none() {
                codes.push(Code::Missing);
            }
            return (
                None,
                if self.trace.is_none() {
                    Mark::NoRecord
                } else {
                    Mark::Absent
                },
            );
        };
        // Always validate each declared file, even for unpaired, skipped
        // and wrong-source stages. Nothing from a quarantined source ever
        // participates in metrics, dimensional comparisons or hypothesis tests.
        let array = match read_attachment(self.root, m) {
            Ok(_) if self.error.is_some() => return (None, Mark::Verified),
            Ok(a) => a,
            Err(e) => {
                if !self.redact_logs {
                    use std::fmt::Write;
                    let _ = writeln!(
                        log,
                        "{} / {} / {}: {}",
                        sample.id,
                        key.name(),
                        m.file
                            .chars()
                            .filter(|c| c.is_ascii_alphanumeric() || "._-/".contains(*c))
                            .take(140)
                            .collect::<String>(),
                        e
                    );
                }
                if self.error.is_none() {
                    codes.push(e.code);
                }
                return (None, Mark::Failed(e.code));
            }
        };
        if !skip {
            codes.extend(m.quantization_issue(key, policy));
            if !m.abi(key, policy) {
                codes.push(Code::Abi);
            }
            let target = match key {
                Stage::Decoded => Some(sample.wh),
                Stage::Letterbox | Stage::ModelInput => Some(policy.target_wh),
                Stage::Resized => None,
            };
            if target.is_some_and(|wh| array.wh != wh) {
                codes.push(Code::Shape);
            }
        }
        (Some(array), Mark::Verified)
    }
    fn check_geometry(&self, codes: &mut Vec<Code>) -> Option<Geometry> {
        if self.error.is_some() {
            return None;
        }
        let Some(g) = self
            .geometry(Mode::Full)
            .filter(|g| g.evidence != Evidence::Derived)
        else {
            codes.push(Code::Missing);
            return None;
        };
        if !g.agrees_with(
            self.meta(Stage::Resized).and_then(Meta::wh),
            self.meta(Stage::Letterbox).and_then(Meta::wh),
        ) {
            codes.push(Code::GeometryInvalid);
            return None;
        }
        Some(g)
    }
}

struct Pair<'a> {
    left: Record<'a>,
    right: Record<'a>,
    policy: &'a Policy,
    sample: &'a Sample,
    prove_capacity: bool,
    original_invalid: bool,
}

const UNPROVEN_CAPACITY: &str = "按标准 NPY 头估算超限，无法用两端完整实测文件核验容量";

impl Pair<'_> {
    fn stage(
        &self,
        key: Stage,
        resize_gap: bool,
        log: &mut String,
        observe: &mut impl FnMut(Observation<'_>) -> Result<()>,
    ) -> Result<StageResult> {
        let (l, r) = (&self.left, &self.right);
        let (lm, rm) = (l.meta(key), r.meta(key));
        let active = key.active(self.policy.mode);
        let skip = !active || (key == Stage::Resized && (lm.is_none() || rm.is_none()));
        let mut d = StageResult {
            status: Status::Skip,
            observed_dtypes: StageResult::typed_claims(
                self.policy.abi(key).0,
                [lm, rm].map(|v| v.map(|m| m.dtype)),
            ),
            quantization: None,
            codes: vec![],
            ref_codes: vec![],
            cand_codes: vec![],
            metrics: None,
            ref_shape: lm.map(|m| m.shape.clone()),
            cand_shape: rm.map(|m| m.shape.clone()),
        };
        let (a, left_mark) = l.read(key, skip, self.sample, self.policy, &mut d.ref_codes, log);
        let (b, right_mark) = r.read(key, skip, self.sample, self.policy, &mut d.cand_codes, log);
        observe(Observation::Audit {
            stage: key,
            marks: [left_mark, right_mark],
        })?;
        if self.prove_capacity && !skip && key != Stage::Resized {
            // Side::load has already charged the actual file lengths. Reuse
            // this read to verify the header, payload, digest and dimensions.
            // A channel-order mismatch remains an independently reportable ABI issue.
            let dtype = self.policy.abi(key).0;
            require(
                a.as_ref().is_some_and(|x| x.dtype == dtype)
                    && b.as_ref().is_some_and(|x| x.dtype == dtype)
                    && !d.ref_codes.contains(&Code::Shape)
                    && !d.cand_codes.contains(&Code::Shape),
                Code::Limit,
                UNPROVEN_CAPACITY,
            )?;
        }
        if active && self.original_invalid {
            d.codes.push(Code::OriginalInvalid);
        }
        if active && key == Stage::Letterbox {
            let ga = l.check_geometry(&mut d.ref_codes);
            let gb = r.check_geometry(&mut d.cand_codes);
            if !self.original_invalid
                && let (Some(x), Some(y)) = (ga, gb)
                && (x.resized_wh != y.resized_wh || x.pad_ltrb != y.pad_ltrb)
            {
                d.codes.push(Code::Geometry);
            }
        }
        // read() never yields an array for a missing or mismatched source.
        // A valid peer still provides independent range and finiteness facts.
        if !skip {
            if !self.original_invalid
                && let (Some(a), Some(b)) = (&a, &b)
            {
                if a.shape != b.shape {
                    d.codes.push(Code::Shape);
                }
                let scan = metrics::compare(a, b, key, self.policy);
                d.ref_codes.extend(scan.ref_codes);
                d.cand_codes.extend(scan.cand_codes);
                d.metrics = scan.metrics;
                if let (Some(m), Some(spatial)) = (&d.metrics, &scan.spatial) {
                    observe(Observation::Values {
                        id: &self.sample.id,
                        stage: key,
                        left: a,
                        right: b,
                        channels: [lm.unwrap().channels, rm.unwrap().channels],
                        first: scan.first_at_xyc,
                        // RANGE changes the rule verdict, not finiteness.
                        nonzero: scan.nonzero_elements,
                        peak: m.max_at_xyc,
                        anomaly: scan.first_at_xyc.is_some()
                            || !d.ref_codes.is_empty()
                            || !d.cand_codes.is_empty()
                            || !d.codes.is_empty(),
                        spatial,
                    })?;
                }
            } else {
                if let Some(a) = &a {
                    d.ref_codes
                        .extend(metrics::facts(a, self.policy.range(key)));
                }
                if let Some(b) = &b {
                    d.cand_codes
                        .extend(metrics::facts(b, self.policy.range(key)));
                }
            }
        }
        if key == Stage::ModelInput {
            d.set_quantization(
                self.policy.input().quantization,
                [lm, rm].map(|v| v.and_then(|m| m.quantization)),
            );
        }
        d.finish(skip);
        if matches!(key, Stage::Letterbox | Stage::ModelInput) {
            observe(Observation::Finished(crate::diagnostics::Finished {
                stage: key,
                resize_gap,
                result: &d,
                arrays: if self.original_invalid {
                    [None, None]
                } else {
                    [a.as_ref(), b.as_ref()]
                },
                geometry: [l.geometry(self.policy.mode), r.geometry(self.policy.mode)],
                policy: self.policy,
            }))?;
        }
        Ok(d)
    }
    fn run(
        &self,
        log: &mut String,
        observe: &mut impl FnMut(Observation<'_>) -> Result<()>,
    ) -> Result<CaseResult> {
        let decoded = self.stage(Stage::Decoded, false, log, observe)?;
        let resized = self.stage(Stage::Resized, false, log, observe)?;
        let letterbox = self.stage(
            Stage::Letterbox,
            resized.status == Status::Incomplete,
            log,
            observe,
        )?;
        Ok(CaseResult::summarize(
            self.sample.id.clone(),
            self.sample.jpeg,
            Details {
                decoded,
                resized,
                letterbox,
                model_input: self.stage(Stage::ModelInput, false, log, observe)?,
            },
            self.left.geometry(self.policy.mode),
            self.right.geometry(self.policy.mode),
        ))
    }
}
#[derive(Default)]
pub struct Options<'a> {
    pub parallel: Parallel,
    pub redact_logs: bool,
    pub confirmed: Option<&'a [String; 4]>,
    pub originals: Option<&'a Path>,
    pub sample: Option<usize>,
    pub preview_case: Option<&'a str>,
    pub baseline: Option<&'a Report>,
    pub locations: Option<&'a mut crate::evidence::Locations>,
    pub confirmed_run: Option<&'a str>,
}

// Parse, hash and retain the exact same read. Reopening either path when
// writing the archive could attest to different inputs than those measured.
fn read_contract<T: serde::de::DeserializeOwned + serde::Serialize>(
    path: &Path,
) -> Result<(T, String, Vec<u8>)> {
    let bytes = storage::bounded(storage::open_file(path)?, MAX_JSON)?;
    Ok((storage::parse(&bytes)?, storage::sha(&bytes), bytes))
}

pub fn compare(
    suite_path: &Path,
    policy_path: &Path,
    reference: &Path,
    candidate: &Path,
    options: Options<'_>,
    mut observe: impl FnMut(Observation<'_>) -> Result<()>,
) -> Result<Report> {
    let Options {
        parallel,
        redact_logs,
        confirmed,
        originals,
        sample,
        preview_case,
        baseline,
        mut locations,
        confirmed_run,
    } = options;
    let (mut suite, suite_sha256, suite_bytes) =
        read_contract::<Suite>(suite_path).map_err(|e| e.object("--suite"))?;
    approved(confirmed, 0, &suite_sha256)?;
    suite.validate().map_err(|e| e.object("--suite"))?;
    if sample.is_some_and(|n| !(1..=suite.cases.len()).contains(&n)) {
        return Err(Code::CaseSet
            .err("--sample 需要原报告中从 1 开始的样本序号")
            .at(Failure::Argument));
    }
    if preview_case.is_some_and(|id| !suite.cases.iter().any(|s| s.id == id)) {
        return Err(Code::CaseSet
            .err("--preview-case 未匹配到样本")
            .at(Failure::Argument));
    }
    if let Some(map) = locations.as_mut() {
        map.suite = suite
            .cases
            .iter()
            .enumerate()
            .map(|(n, s)| (s.id.clone(), n))
            .collect();
    }
    suite.cases.sort_by(|a, b| a.id.cmp(&b.id));
    let (policy, policy_sha256, policy_bytes) =
        read_contract::<Policy>(policy_path).map_err(|e| e.object("--policy"))?;
    if let Some(map) = locations.as_mut() {
        map.inputs = Some([suite_bytes, policy_bytes]);
    }
    approved(confirmed, 1, &policy_sha256)?;
    let prove_capacity = policy
        .needs_capacity_proof(&suite)
        .map_err(|e| e.object("--policy"))?;
    if let Some(old) = baseline {
        require(
            old.suite_sha256 == suite_sha256
                && old
                    .cases
                    .iter()
                    .map(|s| &s.id)
                    .eq(suite.cases.iter().map(|s| &s.id)),
            Code::BaselineChanged,
            "套件或样本范围已改变。请固定套件重采两轮，或单独 compare。",
        )
        .map_err(|e| e.because(Cause::SuiteChanged))?;
        require(
            old.policy_sha256 == policy_sha256,
            Code::BaselineChanged,
            "策略与历史不符。请用固定策略从两轮原记录重建，或单独 compare。",
        )
        .map_err(|e| e.because(Cause::PolicyChanged))?;
        require(
            old.originals.is_some() == originals.is_some(),
            Code::BaselineChanged,
            "原件核验范围改变。请恢复原范围或对当前批次单独 compare。",
        )
        .map_err(|e| e.because(Cause::ScopeChanged))?;
        for (case, sample) in old.cases.iter().zip(&suite.cases) {
            require(
                case.jpeg == sample.jpeg,
                Code::BaselineChanged,
                "JPEG 原件声明与历史不一致",
            )?;
            case.validate_source_wh(sample.wh)
                .map_err(|e| e.because(Cause::PreviousInvalid).object("--previous"))?;
        }
    }
    let load = |dir: &Path, position| {
        Side::load(
            dir,
            &suite,
            &suite_sha256,
            confirmed,
            position,
            originals.is_some(),
        )
        .map_err(|e| {
            if prove_capacity {
                Code::Limit.err(UNPROVEN_CAPACITY)
            } else {
                e
            }
        })
    };
    let a = load(reference, 2).map_err(|e| e.object("--ref"))?;
    let b = load(candidate, 3).map_err(|e| e.object("--cand"))?;
    if confirmed_run.is_some_and(|expected| expected != b.hash) {
        return Err(Code::Hash.err("确认后旧候选清单发生变化，请重新选择并确认"));
    }
    require(
        a.id != b.id,
        Code::CaseSet,
        "两端需要独立采集，请使用不同的 run_id",
    )
    .map_err(|e| e.at(Failure::SameRunId))?;
    if let Some(old) = baseline {
        // Early rejection is an optimization only. changes_from will still
        // validate both reports including all coverage and geometry checks.
        require(
            old.ref_sha256 == a.hash && old.ref_id == a.id,
            Code::BaselineChanged,
            "参考已改变。请复用旧参考原件，或固定新参考并从两轮候选重建。",
        )
        .map_err(|e| e.because(Cause::ReferenceChanged))?;
        require(
            old.cand_sha256 != b.hash && old.cand_id != b.id,
            Code::BaselineChanged,
            "候选跑次复用。请从候选程序重新采集。",
        )
        .map_err(|e| e.because(Cause::CandidateReused))?;
        require(
            old.cand_producer.name == b.producer.name
                && old.cand_producer.entry == b.producer.entry,
            Code::BaselineChanged,
            "候选生产方或入口改变。请单独 compare 或固定入口重建两轮。",
        )
        .map_err(|e| e.because(Cause::ProducerChanged))?;
    }
    let originals = originals
        .map(|dir| crate::originals::verify(dir, &suite, &a.cases, &b.cases))
        .transpose()?;
    let mut errors = vec![];
    if originals.as_ref().is_some_and(|o| o.extra > 0)
        || a.cases.keys().ne(suite.cases.iter().map(|s| &s.id))
        || b.cases.keys().ne(suite.cases.iter().map(|s| &s.id))
    {
        errors.push(Code::CaseSet);
        // Off-suite entries may contain declared attachments too. Audit
        // without promoting them to report samples or pairing their data.
        for (side, run) in [&a, &b].iter().enumerate() {
            for (index, (id, trace)) in run.cases.iter().enumerate() {
                if suite.cases.binary_search_by(|s| s.id.cmp(id)).is_ok() {
                    continue;
                }
                for stage in STAGES {
                    if let Some(meta) = trace.stages.get(stage) {
                        let mark = match read_attachment(&run.root, meta) {
                            Ok(_) => Mark::Verified,
                            Err(e) => Mark::Failed(e.code),
                        };
                        observe(Observation::Extra {
                            side,
                            position: index + 1,
                            stage,
                            mark,
                        })?;
                    }
                }
            }
        }
    }
    let engine = parallel::Inputs {
        a: &a,
        b: &b,
        suite: &suite,
        policy: &policy,
        prove_capacity,
        redact_logs,
    };
    let cases = engine.run(
        parallel,
        |i| originals.as_ref().is_some_and(|o| !o.cases[i].file_ok()),
        &mut observe,
    )?;
    let status = if errors.is_empty() {
        cases
            .iter()
            .map(|c| c.status)
            .max()
            .unwrap_or(Status::Incomplete)
    } else {
        Status::Incomplete
    };
    if let Some(map) = locations {
        map.reference = a.positions;
        map.candidate = b.positions;
    }
    Ok(Report {
        schema: if originals.is_some() { 2 } else { 1 },
        originals,
        mode: policy.mode,
        scope: suite.kind,
        engine_version: ENGINE.into(),
        policy,
        ref_producer: a.producer,
        cand_producer: b.producer,
        policy_sha256,
        suite_sha256,
        ref_sha256: a.hash,
        cand_sha256: b.hash,
        ref_id: a.id,
        cand_id: b.id,
        status,
        exit_code: status.exit(),
        errors,
        cases,
    })
}
