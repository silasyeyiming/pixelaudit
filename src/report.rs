mod typed;
use crate::{
    error::{Code, Result, require},
    format::*,
    metrics::Metrics,
};
use serde::{Deserialize, Serialize};

#[derive(Debug, Copy, Clone, Serialize, Deserialize, PartialEq, Eq, Ord, PartialOrd)]
#[serde(rename_all = "UPPERCASE")]
pub enum Status {
    Skip,
    Pass,
    Diff,
    Incomplete,
}
impl Status {
    pub fn from_codes(codes: &[Code], skip: bool) -> Self {
        if codes.iter().any(|c| c.evidence()) {
            Self::Incomplete
        } else if !codes.is_empty() {
            Self::Diff
        } else if skip {
            Self::Skip
        } else {
            Self::Pass
        }
    }
    pub fn exit(self) -> u8 {
        match self {
            Self::Pass => 0,
            Self::Diff => 1,
            Self::Incomplete | Self::Skip => 2,
        }
    }
    pub fn name(self) -> &'static str {
        match self {
            Self::Pass => "PASS",
            Self::Diff => "DIFF",
            Self::Incomplete => "INCOMPLETE",
            Self::Skip => "SKIP",
        }
    }
}
#[derive(Debug, Serialize, Deserialize, PartialEq, Clone)]
#[serde(deny_unknown_fields)]
pub struct StageResult {
    pub status: Status,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub observed_dtypes: Option<[Option<Dtype>; 2]>,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub quantization: Option<typed::QuantizationResult>,
    pub codes: Vec<Code>,
    pub ref_codes: Vec<Code>,
    pub cand_codes: Vec<Code>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub metrics: Option<Metrics>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub ref_shape: Option<Vec<usize>>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub cand_shape: Option<Vec<usize>>,
}
pub fn sort_codes(v: &mut Vec<Code>) {
    v.sort_unstable();
    v.dedup();
}
impl StageResult {
    pub fn finish(&mut self, skip: bool) {
        sort_codes(&mut self.ref_codes);
        sort_codes(&mut self.cand_codes);
        self.codes.extend_from_slice(&self.ref_codes);
        self.codes.extend_from_slice(&self.cand_codes);
        if self
            .metrics
            .as_ref()
            .is_some_and(|m| m.different_elements > 0)
        {
            self.codes.push(Code::Value);
        }
        sort_codes(&mut self.codes);
        self.status = Status::from_codes(&self.codes, skip);
    }
}
#[derive(Debug, Serialize, Deserialize, PartialEq, Clone)]
#[serde(deny_unknown_fields)]
pub struct Details {
    pub decoded: StageResult,
    pub resized: StageResult,
    pub letterbox: StageResult,
    pub model_input: StageResult,
}
impl Details {
    pub fn get(&self, stage: Stage) -> &StageResult {
        match stage {
            Stage::Decoded => &self.decoded,
            Stage::Resized => &self.resized,
            Stage::Letterbox => &self.letterbox,
            Stage::ModelInput => &self.model_input,
        }
    }
}
#[derive(Debug, Serialize, Deserialize, PartialEq, Clone)]
#[serde(deny_unknown_fields)]
pub struct CaseResult {
    pub id: String,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub jpeg: Option<Jpeg>,
    pub status: Status,
    #[serde(deserialize_with = "Option::deserialize")]
    pub first_diff: Option<Stage>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub last_match_before: Option<Stage>,
    pub final_input: Status,
    pub stages: Details,
    pub errors: Vec<Code>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub ref_geometry: Option<Geometry>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub cand_geometry: Option<Geometry>,
}
impl CaseResult {
    pub fn summarize(
        id: String,
        jpeg: Option<Jpeg>,
        stages: Details,
        ref_geometry: Option<Geometry>,
        cand_geometry: Option<Geometry>,
    ) -> Self {
        let (mut first_diff, mut last, mut last_match_before) = (None, None, None);
        let mut status = Status::Skip;
        let mut errors = vec![];
        for key in STAGES {
            let d = stages.get(key);
            if d.status == Status::Pass {
                last = Some(key);
            }
            if first_diff.is_none() && d.codes.iter().any(|code| !code.evidence()) {
                first_diff = Some(key);
                last_match_before = last;
            }
            status = status.max(d.status);
            errors.extend(d.codes.iter().copied().filter(|code| code.evidence()));
        }
        sort_codes(&mut errors);
        Self {
            id,
            jpeg,
            status,
            first_diff,
            last_match_before,
            final_input: stages.model_input.status,
            stages,
            errors,
            ref_geometry,
            cand_geometry,
        }
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Report {
    pub schema: u8,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub originals: Option<crate::originals::Audit>,
    pub mode: Mode,
    pub scope: Kind,
    pub engine_version: String,
    pub policy: Policy,
    pub ref_producer: Producer,
    pub cand_producer: Producer,
    pub policy_sha256: String,
    pub suite_sha256: String,
    pub ref_sha256: String,
    pub cand_sha256: String,
    pub ref_id: String,
    pub cand_id: String,
    pub status: Status,
    pub exit_code: u8,
    pub errors: Vec<Code>,
    pub cases: Vec<CaseResult>,
}

#[derive(Debug, Serialize, Clone)]
pub struct Changes {
    pub schema: u8,
    pub previous_sha256: String,
    pub current_sha256: String,
    pub environment_changes: Vec<String>,
    pub cases: Vec<Change>,
}
#[derive(Debug, Serialize, Clone)]
pub struct Change {
    pub id: String,
    pub change: &'static str,
}
fn settings(p: &Producer) -> std::collections::BTreeMap<String, String> {
    let mut map = std::collections::BTreeMap::from([
        ("platform".into(), p.platform.clone()),
        ("version".into(), p.version.clone()),
        ("model_family".into(), p.model_family.clone()),
    ]);
    for s in &p.settings {
        if let Some((k, v)) = s.split_once('=') {
            map.insert(k.into(), v.into());
        }
    }
    for s in &p.libraries {
        let (k, v) = s.split_once('=').unwrap_or((s, "present"));
        map.insert(format!("libraries.{k}"), v.into());
    }
    map
}
pub fn environment(old: &Producer, new: &Producer) -> Vec<String> {
    use std::collections::BTreeSet;
    let (a, b) = (settings(old), settings(new));
    a.keys()
        .chain(b.keys())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .filter(|&key| a.get(key) != b.get(key))
        .map(|key| {
            let before = a.get(key).map_or("∅", String::as_str);
            let after = b.get(key).map_or("∅", String::as_str);
            format!("{key}={before} -> {after}")
        })
        .collect()
}
fn baseline(ok: bool) -> Result<()> {
    require(
        ok,
        Code::BaselineChanged,
        "历史报告不完整、状态矛盾或基线条件改变，请重新 compare",
    )
}
// Protocol 1 records the physical shape, but omits the declared layout.
// Even skipped and ABI-invalid snapshots must admit a supported layout.
fn physical_extents(shape: &[usize]) -> impl Iterator<Item = Wh> {
    [Layout::Hwc, Layout::Nchw, Layout::Nhwc]
        .into_iter()
        .filter_map(|layout| layout.wh(shape))
}
fn validate_observed_extents(d: &StageResult, left: Wh, right: Wh) -> Result<()> {
    // A one-sided resized snapshot skips the stage ABI but must still
    // fit its own observed geometry.
    for (shape, codes, extent) in [
        (&d.ref_shape, &d.ref_codes, left),
        (&d.cand_shape, &d.cand_codes, right),
    ] {
        if let Some(shape) = shape {
            // A failed read can leave only a manifest declaration, including
            // an invalid layout. Keep the manifest bounds, not an inferred
            // image extent. HASH is checked *after* validating the layout.
            if d.status == Status::Incomplete
                && d.metrics.is_none()
                && matches!(
                    codes.as_slice(),
                    [Code::Schema | Code::Missing | Code::UnsafePath | Code::Limit | Code::Io]
                )
            {
                baseline(crate::npy::byte_count(shape, Dtype::U8).is_ok())?;
            } else {
                baseline(physical_extents(shape).any(|wh| wh == extent))?;
            }
        }
    }
    // A raw [1,3,n,3] can be NCHW or NHWC. A measured pair requires
    // one shared interpretation for both observations and its peak.
    if let Some(m) = &d.metrics {
        baseline(
            left == right
                && m.max_at_xyc
                    .is_none_or(|[x, y, _]| x < left[0] && y < left[1]),
        )?;
    }
    Ok(())
}
// If both producers violate the declared dtype the raw values still have
// their own physical limits. Keep the requested range and the ABI failure.
fn measured_input(d: &StageResult, p: &Policy) -> ModelInput {
    let mut input = p.input();
    if let Some([Some(dtype), _]) = d.observed_dtypes {
        input.dtype = dtype;
    }
    input
}
pub(crate) fn input_error_bound(d: &StageResult, m: &Metrics, p: &Policy) -> f64 {
    input_tolerance_bound(d, m.max_abs, p)
}
pub(crate) fn input_tolerance_bound(d: &StageResult, peak: f64, p: &Policy) -> f64 {
    // Tolerance uses the reference only. Even with RANGE on the candidate
    // the reference stays in the declared range. Conversely |R| <= |C| + max_abs
    // when only R is out of range. Allow rounding of the f64 difference.
    let rule = measured_input(d, p);
    let bound = rule.max_magnitude();
    let physical = rule.dtype.max_magnitude();
    let ref_bound = if !d.ref_codes.contains(&Code::Range) {
        bound
    } else if !d.cand_codes.contains(&Code::Range) {
        ((bound + peak) * (1. + 4. * f64::EPSILON)).min(physical)
    } else {
        physical
    };
    p.atol + p.rtol * ref_bound
}

fn validate_input_error(d: &StageResult, m: &Metrics, p: &Policy, elements: usize) -> Result<()> {
    let limit = input_error_bound(d, m, p);
    baseline(m.different_elements > 0 || m.max_abs <= limit)?;

    // At most k values can exceed limit. At least k-1 values other than
    // the peak exceed atol, even when the peak itself is within tolerance.
    let n = elements as f64;
    let k = m.different_elements as f64;
    let upper = k * m.max_abs + (n - k) * limit.min(m.max_abs);
    let lower = m.max_abs + m.different_elements.saturating_sub(1) as f64 * p.atol;
    // The producer adds nonnegative f64 values serially, then divides by n.
    let slack = (n + 8.) * f64::EPSILON;
    let total = m.mean_abs * n;
    baseline(total >= lower * (1. - slack) && total <= upper * (1. + slack))
}
pub(crate) fn valid_byte_metrics(m: &Metrics, [w, h]: Wh) -> bool {
    // A byte sum over the supported extents is an exact integer.
    let count = (w * h * 3) as f64;
    let total = (m.mean_abs * count).round();
    // Anything below the peak contributes at most peak-1. At least
    // this many equal peaks must fit at or after the reported first one.
    let required = total - (m.max_abs - 1.) * m.different_elements as f64;
    m.max_abs.fract() == 0.
        && m.max_abs <= 255.
        && total / count == m.mean_abs
        && total <= m.max_abs * m.different_elements as f64
        && total >= m.max_abs + m.different_elements.saturating_sub(1) as f64
        && m.max_at_xyc.is_none_or(|[x, y, c]| {
            if x >= w || y >= h || c >= 3 {
                return false;
            }
            let tail = w * h - (y * w + x);
            // Each different pixel before the first peak must contain
            // at least one strictly smaller difference.
            let before = m.different_pixels.saturating_sub(tail);
            required + before as f64 <= m.different_elements as f64
                && required + c as f64 <= (3 * m.different_pixels.min(tail)) as f64
        })
}
// Old reports do not store layout/dtype. Require a *single* possible
// interpretation of both sides, including target, geometry and peak. ABI
// may be just a channel conflict. It never exempts a side from SHAPE.
fn validate_dimensions(
    d: &StageResult,
    input: Option<ModelInput>,
    target: Option<Wh>,
    observed: Option<[Wh; 2]>,
) -> Result<()> {
    let (Some(a), Some(b)) = (&d.ref_shape, &d.cand_shape) else {
        return baseline(false);
    };
    let required = input.map_or(Layout::Hwc, |v| v.layout);
    let possible = |layout: Layout, i: usize| {
        let (shape, codes) = if i == 0 {
            (a, &d.ref_codes)
        } else {
            (b, &d.cand_codes)
        };
        layout.wh(shape).filter(|&wh| {
            valid_wh(wh)
                && (layout == required || codes.contains(&Code::Abi))
                && target.is_none_or(|want| (wh != want) == codes.contains(&Code::Shape))
                && observed.is_none_or(|seen| wh == seen[i])
        })
    };
    let layouts = [Layout::Hwc, Layout::Nchw, Layout::Nhwc];
    let Some(m) = &d.metrics else {
        // New physical types are explicit. In legacy declarations RANGE
        // or NONFINITE implies F32 even when ABI is violated.
        let forced_type = |index: usize, codes: &[Code]| {
            if let Some(types) = d.observed_dtypes {
                types[index]
            } else if codes.contains(&Code::Range) || codes.contains(&Code::Nonfinite) {
                Some(Dtype::F32)
            } else if !codes.contains(&Code::Abi) {
                Some(input.map_or(Dtype::U8, |v| v.dtype))
            } else {
                None
            }
        };
        let must_measure = a == b
            && !d.codes.contains(&Code::Nonfinite)
            && forced_type(0, &d.ref_codes)
                .zip(forced_type(1, &d.cand_codes))
                .is_some_and(|(left, right)| left == right);
        return baseline(layouts.iter().any(|&left| {
            possible(left, 0).is_some()
                && layouts
                    .iter()
                    .any(|&right| (!must_measure || left != right) && possible(right, 1).is_some())
        }));
    };
    let pinned = !d.ref_codes.contains(&Code::Abi) || !d.cand_codes.contains(&Code::Abi);
    let byte_only = if let Some(types) = d.observed_dtypes {
        types[0].is_some_and(|t| !t.is_float())
    } else if let Some(rule) = input {
        !d.codes.contains(&Code::Range) && m.max_abs > rule.max_span()
    } else {
        pinned
    };
    baseline(
        a == b
            && layouts.iter().any(|&l| {
                let Some(wh) = possible(l, 0) else {
                    return false;
                };
                possible(l, 1) == Some(wh)
                    && m.max_at_xyc
                        .is_none_or(|[x, y, c]| x < wh[0] && y < wh[1] && c < 3)
                    && (!byte_only || valid_byte_metrics(m, wh))
            }),
    )
}

impl CaseResult {
    // Source size is external to report/1. Recheck against the bound
    // suite on creation and the checked evidence entry on archive read.
    pub(crate) fn validate_source_wh(&self, wh: Wh) -> Result<()> {
        let d = &self.stages.decoded;
        if matches!(d.status, Status::Pass | Status::Diff) {
            validate_dimensions(d, None, Some(wh), None)?;
        }
        Ok(())
    }
}

fn validate_stage(d: &StageResult, stage: Stage, p: &Policy) -> Result<()> {
    for shape in [&d.ref_shape, &d.cand_shape].into_iter().flatten() {
        baseline(physical_extents(shape).any(valid_wh))?;
    }
    let skip = !stage.active(p.mode)
        || (stage == Stage::Resized && (d.ref_shape.is_none() || d.cand_shape.is_none()));
    let mut rebuilt = d.clone();
    rebuilt.finish(skip);
    baseline(&rebuilt == d && d.status != Status::Incomplete)?;
    if skip {
        return baseline(d.status == Status::Skip && d.metrics.is_none());
    }
    let (Some(a), Some(b)) = (&d.ref_shape, &d.cand_shape) else {
        return baseline(false);
    };
    let target = matches!(stage, Stage::Letterbox | Stage::ModelInput).then_some(p.target_wh);
    let abi = d.codes.contains(&Code::Abi);
    let shape = d.codes.contains(&Code::Shape);
    // Both decoded images are checked against one suite extent. A measured
    // pair has a shared physical layout, even if a channel declaration differs.
    // An input may violate range inside tolerance, so use exact equality here.
    let same_side_fact = |code| d.ref_codes.contains(&code) == d.cand_codes.contains(&code);
    if stage == Stage::Resized {
        baseline(!d.ref_codes.contains(&Code::Shape) && !d.cand_codes.contains(&Code::Shape))?;
    } else if d.metrics.is_some() || (a == b && !abi) {
        baseline(same_side_fact(Code::Shape))?;
    } else if stage == Stage::Decoded && !abi && a != b {
        baseline(d.ref_codes.contains(&Code::Shape) || d.cand_codes.contains(&Code::Shape))?;
    }
    // ABI, range and finiteness describe one or both inputs. VALUE and
    // GEOMETRY always describe the pair. Reject contradictory attribution.
    for code in [Code::Abi, Code::Range, Code::Nonfinite] {
        baseline(
            d.codes.contains(&code)
                == (d.ref_codes.contains(&code) || d.cand_codes.contains(&code)),
        )?;
    }
    for side in [&d.ref_codes, &d.cand_codes] {
        baseline(
            !side
                .iter()
                .any(|c| matches!(c, Code::Value | Code::Geometry)),
        )?;
        baseline(
            stage == Stage::ModelInput
                || side.contains(&Code::Abi)
                || !side.contains(&Code::Nonfinite),
        )?;
    }
    baseline(!d.codes.contains(&Code::Range) || stage == Stage::ModelInput)?;
    baseline(
        shape
            == (a != b
                || d.ref_codes.contains(&Code::Shape)
                || d.cand_codes.contains(&Code::Shape)),
    )?;
    baseline(!d.codes.contains(&Code::Geometry) || stage == Stage::Letterbox)?;
    baseline(
        d.codes.contains(&Code::Value)
            == d.metrics.as_ref().is_some_and(|m| m.different_elements > 0),
    )?;
    if let Some(m) = &d.metrics {
        baseline(a == b && !d.codes.contains(&Code::Nonfinite))?;
        baseline(m.max_abs != 0. || same_side_fact(Code::Range))?;
        let pixels = a.iter().product::<usize>() / 3;
        baseline(
            m.different_pixels <= pixels
                && m.different_elements <= i32::MAX as usize
                && (m.max_abs == 0.) == (m.mean_abs == 0.)
                && m.mean_abs * (pixels * 3) as f64 >= m.max_abs * (1. - 1e-10)
                && (m.different_pixels..=3 * m.different_pixels).contains(&m.different_elements)
                && m.max_abs.is_finite()
                && m.mean_abs.is_finite()
                && (m.max_abs > 0. || m.different_elements == 0)
                && m.max_abs >= 0.
                && m.mean_abs >= 0.
                && m.mean_abs <= m.max_abs * (1. + 1e-8)
                && (m.max_abs == 0.) == m.max_at_xyc.is_none(),
        )?;
        // Comparable arrays have one shared dtype. A single compliant side
        // pins it, even if the other side declared a wrong channel order.
        let pinned = !d.ref_codes.contains(&Code::Abi) || !d.cand_codes.contains(&Code::Abi);
        baseline(
            m.max_abs <= 2. * f64::from(f32::MAX)
                && (m.max_abs == 0. || m.max_abs >= f64::from(f32::from_bits(1))),
        )?;
        let byte_pair = d
            .observed_dtypes
            .is_some_and(|v| v[0].is_some_and(|t| !t.is_float()));
        if stage == Stage::ModelInput {
            let rule = measured_input(d, p);
            if rule.dtype != Dtype::U8
                && !d.codes.contains(&Code::Range)
                && (pinned || d.observed_dtypes.is_some())
            {
                baseline(m.max_abs <= rule.max_span())?;
            }
            if !byte_pair {
                if d.codes.contains(&Code::Range) {
                    if !same_side_fact(Code::Range) {
                        baseline(m.max_abs <= rule.dtype.max_magnitude() + rule.max_magnitude())?;
                    }
                    baseline(m.different_elements == 0 || m.max_abs > p.atol)?;
                }
                validate_input_error(d, m, p, pixels * 3)?;
            }
        }
        if byte_pair || (stage != Stage::ModelInput && pinned) || (p.atol == 0. && p.rtol == 0.) {
            baseline((m.max_abs == 0.) == (m.different_elements == 0))?;
        } else {
            baseline(!pinned || m.max_abs > p.atol || m.different_elements == 0)?;
        }
    } else {
        baseline(a != b || abi || d.codes.contains(&Code::Nonfinite))?;
    }
    validate_dimensions(
        d,
        (stage == Stage::ModelInput).then(|| p.input()),
        target,
        None,
    )
}
impl Report {
    /// A report is untrusted even if it passed a structural schema validator.
    /// Rebuild all derived statuses before making a historical claim.
    pub fn changes_from(
        &self,
        old: &Self,
        previous_sha256: String,
        current_sha256: String,
    ) -> Result<Changes> {
        // Validate exported facts once. Only the relationships between
        // two individually valid reports belong in the checks below.
        baseline(
            old.validate_export().is_ok()
                && old.errors.is_empty()
                && matches!(old.status, Status::Pass | Status::Diff),
        )?;
        match (&old.originals, &self.originals) {
            (None, None) => (),
            (Some(before), Some(now)) => {
                baseline(
                    before.extra == 0
                        && before.cases.iter().all(|c| c.verified())
                        && now.validate(self.cases.len()).is_ok(),
                )?;
                for (a, b) in before.cases.iter().zip(&now.cases) {
                    // The current material may have been lost. It cannot
                    // establish recovery, but other pairs are still useful.
                    baseline(!b.file_ok() || (a.sha256 == b.sha256 && a.wh == b.wh))?;
                }
            }
            _ => {
                return Err(Code::BaselineChanged
                    .err("原件核验范围已改变，须用相同范围重新建立基线")
                    .because(crate::error::Cause::ScopeChanged));
            }
        }
        baseline(
            old.schema == self.schema
                && old.engine_version == self.engine_version
                && old.scope == self.scope
                && old.policy == self.policy
                && old.mode == self.mode
                && old.policy_sha256 == self.policy_sha256
                && old.suite_sha256 == self.suite_sha256
                && old.ref_sha256 == self.ref_sha256
                && old.ref_id == self.ref_id
                && old.ref_producer == self.ref_producer
                && old.cand_sha256 != self.cand_sha256
                && old.cand_id != self.cand_id
                && old.cand_producer.name == self.cand_producer.name
                && old.cand_producer.entry == self.cand_producer.entry
                && old.cases.len() == self.cases.len(),
        )?;
        let mut cases = vec![];
        for (a, b) in old.cases.iter().zip(&self.cases) {
            baseline(a.id == b.id && a.jpeg == b.jpeg && a.ref_geometry == b.ref_geometry)?;
            for key in STAGES {
                let before = a.stages.get(key);
                let after = b.stages.get(key);
                baseline(before.ref_shape == after.ref_shape)?;
                // The immutable reference cannot change its per-tensor
                // parameters. Extended types are always disclosed. A legacy
                // dtype can be omitted when only the candidate changed type.
                baseline(
                    before.quantization.and_then(|q| q.reference)
                        == after.quantization.and_then(|q| q.reference),
                )?;
                let [x, y] = [before, after].map(|d| d.observed_dtypes.and_then(|types| types[0]));
                baseline(
                    x == y
                        || ((x.is_none() || y.is_none()) && x.or(y).is_some_and(|t| !t.extended())),
                )?;
                // For identical reference bytes, coverage and policy, ABI,
                // dimensions, range and finiteness are independent of the
                // candidate. A new unreadable reference proves none of these
                // facts and already forces this transition to be unverified.
                if !after.ref_codes.iter().any(|code| code.evidence()) {
                    baseline(before.ref_codes == after.ref_codes)?;
                }
                // Missing mandatory evidence in a new run is unverified. Changing
                // optional coverage would compare two different contracts.
                if key == Stage::Resized && self.mode == Mode::Full {
                    let covered = |s: &StageResult| s.ref_shape.is_some() && s.cand_shape.is_some();
                    require(
                        covered(before) == covered(after),
                        Code::BaselineChanged,
                        "可选 resized 的双端覆盖范围改变。请保持两轮覆盖一致或单独 compare。",
                    )
                    .map_err(|e| e.because(crate::error::Cause::CoverageChanged))?;
                }
            }
            let change = match (a.status, b.status) {
                (Status::Diff, Status::Pass) => "resolved",
                (Status::Diff, Status::Diff) => "persistent",
                (Status::Pass, Status::Pass) => "unchanged",
                (Status::Pass, Status::Diff) => "new",
                _ => "unverified",
            };
            cases.push(Change {
                id: a.id.clone(),
                change,
            });
        }
        Ok(Changes {
            schema: 1,
            previous_sha256,
            current_sha256,
            environment_changes: environment(&old.cand_producer, &self.cand_producer),
            cases,
        })
    }
}

// Cross-check only facts that survive export. No claim about unreadable
// pixels, undeclared geometry, or the cause of an observed discrepancy.
impl Report {
    pub fn validate_export(&self) -> Result<()> {
        use crate::originals::Claim;
        check_count(self.cases.len())?;
        self.ref_producer.validate(self.scope)?;
        self.cand_producer.validate(self.scope)?;
        let p = &self.policy;
        let status = if self.errors.is_empty() {
            self.cases.iter().map(|c| c.status).max().unwrap()
        } else {
            Status::Incomplete
        };
        baseline(
            self.engine_version == ENGINE
                && self.mode == p.mode
                && p.valid_rules()
                && token(&self.ref_id, 64)
                && token(&self.cand_id, 64)
                && self.ref_id != self.cand_id
                && [
                    &self.ref_sha256,
                    &self.cand_sha256,
                    &self.suite_sha256,
                    &self.policy_sha256,
                ]
                .iter()
                .all(|h| valid_hash(h))
                && self.ref_sha256 != self.cand_sha256
                && (self.errors.is_empty() || self.errors == [Code::CaseSet])
                && status == self.status
                && status.exit() == self.exit_code
                && self.cases.windows(2).all(|rows| rows[0].id < rows[1].id),
        )?;
        if let Some(a) = &self.originals {
            a.validate(self.cases.len())?;
            baseline(self.schema == 2 && (a.extra == 0 || !self.errors.is_empty()))?;
        } else {
            baseline(self.schema == 1)?;
        }
        for (i, c) in self.cases.iter().enumerate() {
            let original = self.originals.as_ref().map(|a| &a.cases[i]);
            let invalid = original.is_some_and(|o| !o.file_ok());
            if let Some(jpeg) = c.jpeg {
                baseline(jpeg.valid())?;
                c.validate_source_wh(jpeg.encoded_wh)?;
            }
            if let Some(o) = original {
                use crate::originals::Reason;
                if o.decoded == Some(true) {
                    baseline(
                        o.jpeg.is_some() == c.jpeg.is_some()
                            && o.jpeg_match == o.jpeg.map(|actual| Some(actual) == c.jpeg),
                    )?;
                }
                if o.reason == Some(Reason::InvalidJpeg) {
                    baseline(c.jpeg.is_some())?;
                }
                if o.reason == Some(Reason::InvalidPng) {
                    baseline(c.jpeg.is_none())?;
                }
            }
            baseline(
                token(&c.id, 64)
                    && c == &CaseResult::summarize(
                        c.id.clone(),
                        c.jpeg,
                        c.stages.clone(),
                        c.ref_geometry,
                        c.cand_geometry,
                    )
                    && c.status != Status::Skip
                    && (!c.errors.contains(&Code::CaseSet) || !self.errors.is_empty())
                    && original.is_none_or(|o| o.verified() || c.status == Status::Incomplete),
            )?;
            for g in [c.ref_geometry, c.cand_geometry].into_iter().flatten() {
                baseline(
                    self.mode == Mode::Full
                        && g.valid()
                        && (self.scope == Kind::Synthetic || g.evidence != Evidence::Synthetic),
                )?;
            }
            // A bad source or a missing trace applies to the whole side,
            // including inactive stages. Its geometry cannot be consumed.
            for (left, geometry) in [(true, c.ref_geometry), (false, c.cand_geometry)] {
                for code in [Code::SourceMismatch, Code::CaseSet] {
                    let present = |stage| {
                        let d = c.stages.get(stage);
                        if left {
                            d.ref_codes.contains(&code)
                        } else {
                            d.cand_codes.contains(&code)
                        }
                    };
                    if STAGES.into_iter().any(present) {
                        baseline(geometry.is_none() && STAGES.into_iter().all(present))?;
                    }
                }
            }
            for key in STAGES {
                let d = c.stages.get(key);
                d.validate_types(p, key)?;
                let active = key.active(self.mode);
                let skip = !active
                    || (key == Stage::Resized && (d.ref_shape.is_none() || d.cand_shape.is_none()));
                let mut rebuilt = d.clone();
                rebuilt.finish(skip);
                baseline(
                    *d == rebuilt
                        && d.codes.iter().all(|k| {
                            matches!(
                                k,
                                Code::Shape | Code::Value | Code::Geometry | Code::OriginalInvalid
                            ) || d.ref_codes.contains(k)
                                || d.cand_codes.contains(k)
                        })
                        && d.codes.contains(&Code::OriginalInvalid) == (invalid && active)
                        && (!invalid || d.metrics.is_none())
                        && (!d.codes.contains(&Code::SourceMismatch) || d.metrics.is_none())
                        && d.codes.contains(&Code::Value)
                            == d.metrics.as_ref().is_some_and(|m| m.different_elements > 0),
                )?;
                for (is_ref, side) in [(true, &d.ref_codes), (false, &d.cand_codes)] {
                    baseline(!side.iter().any(|v| {
                        matches!(v, Code::Value | Code::Geometry | Code::OriginalInvalid)
                    }))?;
                    if let Some(o) = original {
                        let claim = if is_ref { o.ref_match } else { o.cand_match };
                        baseline((claim == Claim::NoRecord) == side.contains(&Code::CaseSet))?;
                        if claim == Claim::Invalid
                            || (o.suite_match == Some(false) && claim == Claim::Match)
                        {
                            baseline(side.contains(&Code::SourceMismatch))?;
                        }
                        if o.suite_match == Some(true) {
                            baseline(
                                matches!(claim, Claim::Invalid | Claim::Mismatch)
                                    == side.contains(&Code::SourceMismatch),
                            )?;
                        }
                    }
                }
                if d.status != Status::Incomplete {
                    validate_stage(d, key, p)?;
                } else if d.metrics.is_some() {
                    // Missing geometry or quantization can coexist with
                    // independently verified numerical facts.
                    let geometry = key == Stage::Letterbox
                        && d.codes
                            .iter()
                            .filter(|k| k.evidence())
                            .all(|k| matches!(k, Code::Missing | Code::GeometryInvalid));
                    let quantization = key == Stage::ModelInput
                        && (d.quantization_missing(0) || d.quantization_missing(1))
                        && d.codes
                            .iter()
                            .filter(|k| k.evidence())
                            .all(|k| *k == Code::Missing);
                    baseline(!skip && (geometry || quantization))?;
                    let mut measured = d.clone();
                    measured.codes.retain(|k| !k.evidence());
                    measured.ref_codes.retain(|k| !k.evidence());
                    measured.cand_codes.retain(|k| !k.evidence());
                    measured.finish(false);
                    validate_stage(&measured, key, p)?;
                }
            }
            if let Some(wh) = original.filter(|o| o.file_ok()).and_then(|o| o.wh) {
                c.validate_source_wh(wh)?;
            }
            let lb = &c.stages.letterbox;
            if self.mode == Mode::Full && lb.status != Status::Incomplete {
                let (Some(l), Some(r)) = (c.ref_geometry, c.cand_geometry) else {
                    return baseline(false);
                };
                baseline(
                    l.evidence != Evidence::Derived
                        && r.evidence != Evidence::Derived
                        && (l.resized_wh != r.resized_wh || l.pad_ltrb != r.pad_ltrb)
                            == lb.codes.contains(&Code::Geometry),
                )?;
                validate_dimensions(lb, None, Some(p.target_wh), Some([l.canvas(), r.canvas()]))?;
                validate_observed_extents(&c.stages.resized, l.resized_wh, r.resized_wh)?;
            }
        }
        Ok(())
    }
}
