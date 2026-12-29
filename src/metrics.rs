use crate::{
    error::Code,
    format::{Dtype, Policy, Stage},
    npy::Array,
    spatial::{Accumulator, Spatial},
};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Metrics {
    pub different_elements: usize,
    pub different_pixels: usize,
    pub max_abs: f64,
    pub mean_abs: f64,
    #[serde(deserialize_with = "Option::deserialize")]
    pub max_at_xyc: Option<[usize; 3]>,
}
#[derive(Debug, Default)]
pub struct Scan {
    pub metrics: Option<Metrics>,
    // Only consumed alongside valid metrics. This supplementary counter
    // is deliberately outside the immutable report/1 metric record.
    pub nonzero_elements: usize,
    pub spatial: Option<Spatial>,
    pub first_at_xyc: Option<[usize; 3]>,
    pub ref_codes: Vec<Code>,
    pub cand_codes: Vec<Code>,
}
#[derive(Default)]
struct Facts {
    nonfinite: bool,
    invalid_range: bool,
}
impl Facts {
    #[inline]
    fn observe(&mut self, x: f64, range: bool) {
        if !x.is_finite() {
            self.nonfinite = true;
        } else if range && !(0.0..=1.0).contains(&x) {
            self.invalid_range = true;
        }
    }
    fn codes(&self) -> Vec<Code> {
        let mut v = vec![];
        if self.nonfinite {
            v.push(Code::Nonfinite);
        }
        if self.invalid_range {
            v.push(Code::Range);
        }
        v
    }
}
pub fn facts(a: &Array, stage: Option<Stage>) -> Vec<Code> {
    if a.dtype != Dtype::F32 {
        return vec![];
    }
    let mut f = Facts::default();
    for &b in a.raw().as_chunks::<4>().0 {
        f.observe(
            f32::from_le_bytes(b) as f64,
            stage == Some(Stage::ModelInput),
        );
    }
    f.codes()
}
/// Comparisons are deliberately serial. Physical memory order must never
/// decide a tie or the order of floating point additions.
pub fn measure(a: &Array, b: &Array, stage: Option<Stage>, atol: f64, rtol: f64) -> Scan {
    if a.dtype != b.dtype || a.shape != b.shape || a.layout != b.layout {
        return Scan {
            ref_codes: facts(a, stage),
            cand_codes: facts(b, stage),
            ..Default::default()
        };
    }
    let [w, h] = a.wh;
    let range = stage == Some(Stage::ModelInput) && a.dtype == Dtype::F32;
    let (atol, rtol) = if a.dtype == Dtype::U8 {
        (0., 0.)
    } else {
        (atol, rtol)
    };
    let mut m = Metrics {
        different_elements: 0,
        different_pixels: 0,
        max_abs: 0.,
        mean_abs: 0.,
        max_at_xyc: None,
    };
    let (mut left, mut right) = (Facts::default(), Facts::default());
    let mut first = None;
    let mut sum = 0.;
    // A byte-for-byte match needs no reductions, but nonfinite and range checks still apply.
    if a.raw() == b.raw() {
        let codes = facts(a, stage);
        return Scan {
            metrics: (!codes.contains(&Code::Nonfinite)).then_some(m),
            nonzero_elements: 0,
            spatial: (!codes.contains(&Code::Nonfinite)).then(|| Spatial::zero(a.wh)),
            first_at_xyc: None,
            ref_codes: codes.clone(),
            cand_codes: codes,
        };
    }
    let mut stats = Accumulator::new(a.wh);
    let mut nonzero_elements = 0;
    for p in 0..w * h {
        let (x, y) = (p % w, p / w);
        let mut different = 0;
        let mut peak = (0, 0.);
        for c in 0..3 {
            let (r, v) = (a.value(p, c), b.value(p, c));
            left.observe(r, range);
            right.observe(v, range);
            let d = (v - r).abs();
            nonzero_elements += usize::from(d > 0.);
            sum += d;
            stats.scalar(x, y, d);
            if d > m.max_abs {
                m.max_abs = d;
                m.max_at_xyc = Some([p % w, p / w, c]);
            }
            if d > atol + rtol * r.abs() {
                if first.is_none() {
                    first = Some([p % w, p / w, c]);
                }
                different += 1;
                if d > peak.1 {
                    peak = (c, d);
                }
                m.different_elements += 1;
            }
        }
        m.different_pixels += usize::from(different > 0);
        stats.pixel(x, y, different, peak);
    }
    m.mean_abs = sum / (w * h * 3) as f64;
    let finite = !left.nonfinite && !right.nonfinite;
    Scan {
        metrics: finite.then_some(m),
        nonzero_elements,
        spatial: finite.then(|| stats.finish()),
        first_at_xyc: first.filter(|_| finite),
        ref_codes: left.codes(),
        cand_codes: right.codes(),
    }
}
pub fn compare(a: &Array, b: &Array, stage: Stage, p: &Policy) -> Scan {
    measure(a, b, Some(stage), p.atol, p.rtol)
}
