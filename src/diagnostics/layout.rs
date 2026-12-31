//! A coordinate-space experiment on already authenticated buffers. The
//! physical array comparison above it remains unavailable and keeps ABI.
use crate::{
    audit::StageFacts,
    error::Code,
    format::{Channels, Dtype, Layout, Policy, Wh},
    npy::Array,
    report::{StageResult, Status},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

fn crossed(a: Layout, b: Layout) -> bool {
    matches!(
        (a, b),
        (Layout::Nchw, Layout::Nhwc) | (Layout::Nhwc, Layout::Nchw)
    )
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Trial {
    diagnostic_only: bool,
    status: String,
    ref_layout: Layout,
    cand_layout: Layout,
    wh: Wh,
    nonzero_elements: usize,
    different_elements: usize,
    different_pixels: usize,
    max_abs: f64,
    #[serde(deserialize_with = "Option::deserialize")]
    max_at_xyc: Option<[usize; 3]>,
    #[serde(deserialize_with = "Option::deserialize")]
    first_over_xyc: Option<[usize; 3]>,
}

impl Trial {
    fn relation(&self) -> &'static str {
        if self.different_elements > 0 {
            "RESIDUAL"
        } else if self.nonzero_elements > 0 {
            "WITHIN_TOLERANCE"
        } else {
            "EXACT"
        }
    }

    fn consistent(&self, d: &StageResult, p: &Policy) -> bool {
        let [w, h] = p.target_wh;
        let n = w * h * 3;
        let within = |[x, y, c]: [usize; 3]| x < w && y < h && c < 3;
        let excess = self.different_elements;
        let pixels = self.different_pixels;
        let peak = self.max_abs;
        let changed = self.nonzero_elements;
        if !self.diagnostic_only
            || self.status != self.relation()
            || self.wh != p.target_wh
            || !crossed(self.ref_layout, self.cand_layout)
            || !possible(d, p)
            || self
                .ref_layout
                .wh(d.ref_shape.as_deref().unwrap_or_default())
                != Some(self.wh)
            || self
                .cand_layout
                .wh(d.cand_shape.as_deref().unwrap_or_default())
                != Some(self.wh)
            || d.ref_codes.contains(&Code::Abi) != (self.ref_layout != p.input().layout)
            || d.cand_codes.contains(&Code::Abi) != (self.cand_layout != p.input().layout)
            || pixels > w * h
            || excess < pixels
            || excess > 3 * pixels
            || changed < excess
            || changed > n
            || (peak == 0.) != (changed == 0)
            || (peak == 0.) != self.max_at_xyc.is_none()
            || (excess == 0) != self.first_over_xyc.is_none()
            || self.max_at_xyc.is_some_and(|at| !within(at))
            || self.first_over_xyc.is_some_and(|at| !within(at))
            || !(0. ..=2. * f64::from(f32::MAX)).contains(&peak)
            || peak > 0. && peak < f64::from(f32::from_bits(1))
            || !d.codes.contains(&Code::Range) && peak > p.input().max_span()
            || d.ref_codes.contains(&Code::Range) != d.cand_codes.contains(&Code::Range)
                && (peak == 0. || peak > f64::from(f32::MAX) + p.input().max_magnitude())
            || p.atol == 0. && p.rtol == 0. && excess != changed
            || excess > 0 && peak <= p.atol
        {
            return false;
        }
        let peak_over =
            excess == changed || peak > crate::report::input_tolerance_bound(d, peak, p);
        let Some([x, y, c]) = self.first_over_xyc else {
            return !peak_over || peak == 0.;
        };
        let Some([px, py, pc]) = self.max_at_xyc else {
            return false;
        };
        let first = (y * w + x) * 3 + c;
        let maximum = (py * w + px) * 3 + pc;
        first <= n - excess
            && first / 3 <= w * h - pixels
            && excess + c <= pixels * 3
            && (!peak_over
                || (first <= maximum
                    && (excess != 1 || first == maximum)
                    && (pixels != 1 || first / 3 == maximum / 3)))
    }
}

pub(super) fn possible(d: &StageResult, p: &Policy) -> bool {
    p.schema == 2
        && p.input().dtype == Dtype::F32
        && d.status == Status::Diff
        && d.metrics.is_none()
        && d.codes.contains(&Code::Abi)
        && d.codes
            .iter()
            .all(|code| matches!(code, Code::Abi | Code::Shape | Code::Range))
}

pub(crate) fn valid(value: &Value, d: &StageResult, p: &Policy) -> bool {
    serde_json::from_value::<Trial>(value.clone()).is_ok_and(|v| v.consistent(d, p))
}

// The archive supplement records the actual dtype, layout and color declarations.
// This also detects deleting the entire optional result from an eligible trial.
pub(crate) fn bound(row: &Value, f: &StageFacts, d: &StageResult, p: &Policy) -> bool {
    let expected = possible(d, p)
        && f.reference
            .as_ref()
            .zip(f.cand.as_ref())
            .is_some_and(|(a, b)| {
                crossed(a.layout, b.layout)
                    && [a, b].iter().all(|v| {
                        v.dtype == Dtype::F32
                            && v.channels == Channels::Rgb
                            && v.layout.wh(&v.shape) == Some(p.target_wh)
                    })
            });
    expected == row.get("layout_trial").is_some()
}

/// Iterate in y, x, channel order. Array::value uses each physical layout.
/// No temporary tensor, transposed view, or write to either input is needed.
pub fn layout_trial(a: &Array, b: &Array, atol: f64, rtol: f64) -> Option<Value> {
    if a.dtype != Dtype::F32
        || b.dtype != Dtype::F32
        || !crossed(a.layout, b.layout)
        || a.wh != b.wh
    {
        return None;
    }
    let [w, h] = a.wh;
    let mut trial = Trial {
        diagnostic_only: true,
        status: String::new(),
        ref_layout: a.layout,
        cand_layout: b.layout,
        wh: a.wh,
        nonzero_elements: 0,
        different_elements: 0,
        different_pixels: 0,
        max_abs: 0.,
        max_at_xyc: None,
        first_over_xyc: None,
    };
    for i in 0..w * h {
        let mut differs = false;
        for c in 0..3 {
            let reference = a.value(i, c);
            let delta = (reference - b.value(i, c)).abs();
            if !delta.is_finite() {
                return None;
            }
            trial.nonzero_elements += usize::from(delta != 0.);
            if delta > trial.max_abs {
                trial.max_abs = delta;
                trial.max_at_xyc = Some([i % w, i / w, c]);
            }
            if delta > atol + rtol * reference.abs() {
                trial.first_over_xyc.get_or_insert([i % w, i / w, c]);
                trial.different_elements += 1;
                differs = true;
            }
        }
        trial.different_pixels += usize::from(differs);
    }
    trial.status = trial.relation().into();
    Some(json!(trial))
}
