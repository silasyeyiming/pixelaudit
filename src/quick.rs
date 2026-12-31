use crate::{
    error::{Code, Result, require},
    format::{Dtype, ENGINE, Layout},
    metrics,
    npy::Array,
    probe,
    report::{StageResult, Status},
};
use serde::Serialize;
use std::path::Path;

#[derive(Serialize)]
pub struct Quick {
    pub format: &'static str,
    pub engine_version: &'static str,
    pub status: Status,
    pub exit_code: u8,
    pub ref_sha256: String,
    pub cand_sha256: String,
    pub ref_dtype: Dtype,
    pub cand_dtype: Dtype,
    pub ref_layout: Layout,
    pub cand_layout: Layout,
    pub atol: f64,
    pub rtol: f64,
    pub result: StageResult,
    pub analysis: Option<crate::spatial::Spatial>,
    #[serde(skip)]
    pub nonzero_elements: usize,
    pub first_at_xyc: Option<[usize; 3]>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub compatible_candidate_orders: Vec<[usize; 3]>,
}
impl Quick {
    /// Protocol 1 records the flags as supplied. Only floating point arrays use them.
    pub fn effective_tolerances(&self) -> (f64, f64) {
        if !self.ref_dtype.is_float() && !self.cand_dtype.is_float() {
            (0., 0.)
        } else {
            (self.atol, self.rtol)
        }
    }
}

pub fn validate_tolerances(atol: f64, rtol: f64) -> Result<()> {
    require(
        atol.is_finite()
            && atol >= 0.0
            && rtol.is_finite()
            && rtol >= 0.0
            && (atol + rtol * f32::MAX as f64).is_finite(),
        Code::Schema,
        "容差必须为有限的非负数",
    )
    .map_err(|e| e.at(crate::error::Failure::Argument))
}
pub fn diff(
    left: &Path,
    right: &Path,
    layouts: [Option<Layout>; 2],
    atol: f64,
    rtol: f64,
    confirmed: Option<&[String; 2]>,
) -> Result<(Quick, Array, Array)> {
    validate_tolerances(atol, rtol)?;
    let a = Array::open(left, layouts[0]).map_err(|e| e.object("ref"))?;
    let b = Array::open(right, layouts[1]).map_err(|e| e.object("cand"))?;
    let hashes = [a.hash(), b.hash()];
    require(
        confirmed.is_none_or(|ids| ids == &hashes),
        Code::Hash,
        "预览后数组已改变，已停止。请重新选择并确认两份数组",
    )?;
    let [ref_sha256, cand_sha256] = hashes;
    let scan = metrics::measure(&a, &b, None, atol, rtol);
    let mut result = StageResult {
        observed_dtypes: None,
        quantization: None,
        status: Status::Skip,
        ref_shape: Some(a.shape.clone()),
        cand_shape: Some(b.shape.clone()),
        ref_codes: scan.ref_codes,
        cand_codes: scan.cand_codes,
        codes: vec![],
        metrics: scan.metrics,
    };
    if a.shape != b.shape {
        result.codes.push(Code::Shape);
    }
    if a.dtype != b.dtype || a.layout != b.layout {
        result.codes.push(Code::Abi);
    }
    result.finish(false);
    // This trial has no write access to the verdict or the underlying arrays.
    let compatible_candidate_orders = if result.codes == [Code::Value] {
        probe::matching_orders(&a, &b, atol, rtol)
    } else {
        vec![]
    };
    let q = Quick {
        format: "pixelaudit.diff/1",
        engine_version: ENGINE,
        status: result.status,
        exit_code: result.status.exit(),
        ref_sha256,
        cand_sha256,
        ref_dtype: a.dtype,
        cand_dtype: b.dtype,
        ref_layout: a.layout,
        cand_layout: b.layout,
        atol,
        rtol,
        result,
        analysis: scan.spatial,
        nonzero_elements: scan.nonzero_elements,
        first_at_xyc: scan.first_at_xyc,
        compatible_candidate_orders,
    };
    Ok((q, a, b))
}
