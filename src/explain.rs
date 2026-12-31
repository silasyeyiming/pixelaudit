//! Optional, read-only observations. These functions neither choose a formal
//! status nor replace the measurements taken on the original arrays.
use crate::{
    format::{Dtype, Evidence, Geometry, Layout},
    metrics::Metrics,
    npy::Array,
};
use serde::Serialize;
use serde_json::{Value, json};

type Xyc = [usize; 3];
type Bgr = [u8; 3];

pub fn no_padding(reason: &str) -> Value {
    json!({"status":"UNAVAILABLE","reason":reason,"regions":null,
        "ref_fill_bgr":null,"cand_fill_bgr":null})
}

#[derive(Default, Serialize)]
struct Region {
    area_pixels: usize,
    different_pixels: usize,
    different_elements: usize,
    max_abs: u8,
    first_at_xyc: Option<Xyc>,
    max_at_xyc: Option<Xyc>,
}

#[derive(Default, Serialize)]
struct Band {
    #[serde(flatten)]
    stats: Region,
    ref_fill_bgr: Option<Bgr>,
    cand_fill_bgr: Option<Bgr>,
}

impl Band {
    fn observe(&mut self, x: usize, y: usize, a: Bgr, b: Bgr, border: bool) {
        let stats = &mut self.stats;
        if border {
            if stats.area_pixels == 0 {
                self.ref_fill_bgr = Some(a);
                self.cand_fill_bgr = Some(b);
            } else {
                if self.ref_fill_bgr != Some(a) {
                    self.ref_fill_bgr = None;
                }
                if self.cand_fill_bgr != Some(b) {
                    self.cand_fill_bgr = None;
                }
            }
        }
        stats.area_pixels += 1;
        if a == b {
            return;
        }
        stats.different_pixels += 1;
        for c in 0..3 {
            let d = a[c].abs_diff(b[c]);
            if d != 0 {
                stats.different_elements += 1;
                stats.first_at_xyc.get_or_insert([x, y, c]);
                if d > stats.max_abs {
                    stats.max_abs = d;
                    stats.max_at_xyc = Some([x, y, c]);
                }
            }
        }
    }
}

fn common(bands: &[Band], color: fn(&Band) -> Option<Bgr>) -> Option<Bgr> {
    let mut nonempty = bands.iter().filter(|b| b.stats.area_pixels != 0);
    let first = color(nonempty.next()?)?;
    nonempty.all(|b| color(b) == Some(first)).then_some(first)
}

fn partition(a: &[Bgr], b: &[Bgr], g: Geometry) -> Value {
    if g.pad_ltrb == [0; 4] {
        return json!({"status":"NOT_APPLICABLE","reason":null,
            "regions":null,"ref_fill_bgr":null,"cand_fill_bgr":null});
    }
    let [left, top, _, _] = g.pad_ltrb;
    let [w, h] = g.resized_wh;
    let [width, height] = g.canvas();
    let mut content = Band::default();
    let mut bands: [Band; 4] = Default::default();
    for y in 0..height {
        for x in 0..width {
            let p = y * width + x;
            // Top and bottom own all four corners. The vertical strips span
            // only the content rows. No inferred boundaries or overlapping masks.
            let band = if y < top {
                &mut bands[0]
            } else if y >= top + h {
                &mut bands[1]
            } else if x < left {
                &mut bands[2]
            } else if x >= left + w {
                &mut bands[3]
            } else {
                content.observe(x, y, a[p], b[p], false);
                continue;
            };
            band.observe(x, y, a[p], b[p], true);
        }
    }
    let left_fill = common(&bands, |b| b.ref_fill_bgr);
    let right_fill = common(&bands, |b| b.cand_fill_bgr);
    let status = if content.stats.different_pixels != 0 {
        "CONTENT_DIFF"
    } else if bands.iter().all(|b| b.stats.different_pixels == 0) {
        "UNCHANGED"
    } else if matches!((left_fill, right_fill), (Some(a), Some(b)) if a != b) {
        "FILL_ONLY"
    } else {
        "BORDER_DIFF"
    };
    let [top, bottom, left, right] = bands;
    json!({"status":status,"reason":null,
        "regions":{"content":content.stats,"top":top,"bottom":bottom,"left":left,"right":right},
        "ref_fill_bgr":left_fill,"cand_fill_bgr":right_fill})
}

pub fn padding(a: &Array, b: &Array, ga: Geometry, gb: Geometry) -> Value {
    if !ga.valid() || !gb.valid() || ga.canvas() != a.wh || gb.canvas() != b.wh {
        return no_padding("GEOMETRY_INVALID");
    }
    if ga.evidence == Evidence::Derived || gb.evidence == Evidence::Derived {
        return no_padding("GEOMETRY_MISSING");
    }
    if ga.resized_wh != gb.resized_wh || ga.pad_ltrb != gb.pad_ltrb {
        return no_padding("GEOMETRY_MISMATCH");
    }
    if [a, b]
        .iter()
        .any(|t| t.dtype != Dtype::U8 || t.layout != Layout::Hwc)
    {
        return no_padding("INCOMPATIBLE");
    }
    partition(a.raw().as_chunks::<3>().0, b.raw().as_chunks::<3>().0, ga)
}

pub fn no_fp16(reason: &str) -> Value {
    json!({"status":"UNAVAILABLE","reason":reason,"informative":false,
        "total_elements":null,"original_different_elements":null,"converted_elements":null,
        "unequal_elements":null,"different_elements":null,"max_abs":null,
        "max_at_xyc":null,"first_unequal_at_xyc":null,"first_at_xyc":null})
}

/// IEEE binary32 → binary16 → binary32, nearest with ties to even.
/// All finite halves are exactly representable as binary32. 65520 is the
/// tie between 65504 and the next power of two, which overflows binary16.
pub(crate) fn binary16(x: f32) -> Option<f32> {
    if !x.is_finite() || x.abs() >= 65_520. {
        return None;
    }
    if x.abs() < 1. / 16_384. {
        // The subnormal grid is uniformly spaced by 2^-24. Scaling by an
        // exact power of two preserves the tie, including the signed-zero tie.
        const SCALE: f32 = 16_777_216.;
        return Some((x * SCALE).round_ties_even() / SCALE);
    }
    // Retain ten fraction bits. A halfway remainder (0x1000) carries
    // precisely when the retained low bit is odd, including exponent carries.
    let bits = x.to_bits();
    let odd = (bits >> 13) & 1;
    Some(f32::from_bits((bits + 0xfff + odd) & !0x1fff))
}

pub fn fp16(a: &Array, b: &Array, atol: f64, rtol: f64, m: &Metrics) -> Value {
    if a.dtype != Dtype::F32 || b.dtype != Dtype::F32 || a.shape != b.shape || a.layout != b.layout
    {
        return no_fp16("INCOMPATIBLE");
    }
    let [width, height] = a.wh;
    // A separate row of rounded values bounds scratch space to 12 * width
    // bytes, regardless of physical layout. Neither original buffer is mutated.
    let mut rounded = vec![[0.0_f32; 3]; width];
    let (mut converted, mut unequal, mut different) = (0_usize, 0_usize, 0_usize);
    let (mut first_unequal, mut first, mut peak) = (None, None, None);
    let mut max_abs = 0_f64;
    let mut overflow = false;
    for y in 0..height {
        for (x, pixel) in rounded.iter_mut().enumerate() {
            for (c, value) in pixel.iter_mut().enumerate() {
                let r = a.value(y * width + x, c) as f32;
                if !r.is_finite() {
                    return no_fp16("NONFINITE");
                }
                if let Some(half) = binary16(r) {
                    *value = half;
                    converted += usize::from(half != r);
                } else {
                    // Keep checking finite input on both sides. No partial
                    // statistics are published when even one value overflows.
                    overflow = true;
                }
            }
        }
        for (x, pixel) in rounded.iter().enumerate() {
            let p = y * width + x;
            for (c, &trial) in pixel.iter().enumerate() {
                let v = b.value(p, c);
                if !v.is_finite() {
                    return no_fp16("NONFINITE");
                }
                if overflow || v == f64::from(trial) {
                    continue;
                }
                let delta = (f64::from(trial) - v).abs();
                unequal += 1;
                first_unequal.get_or_insert([x, y, c]);
                if delta > max_abs {
                    max_abs = delta;
                    peak = Some([x, y, c]);
                }
                // Preserve the exact original tolerance band, even when the
                // rounded reference would otherwise widen it.
                if delta > atol + rtol * a.value(p, c).abs() {
                    different += 1;
                    first.get_or_insert([x, y, c]);
                }
            }
        }
    }
    if overflow {
        return no_fp16("OVERFLOW");
    }
    let status = if different > 0 {
        "RESIDUAL"
    } else if unequal > 0 {
        "WITHIN_TOLERANCE"
    } else {
        "EXACT"
    };
    json!({"status":status,"reason":null,"informative":m.max_abs > 0. && converted != 0,
        "total_elements":width*height*3, "original_different_elements":m.different_elements,
        "converted_elements":converted, "unequal_elements":unequal,
        "different_elements":different, "max_abs":max_abs, "max_at_xyc":peak,
        "first_unequal_at_xyc":first_unequal, "first_at_xyc":first})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn binary16_ties_round_to_even_including_subnormals_and_signed_zero() {
        let sub = 1.0 / 16_777_216.0_f32;
        let ulp = 1.0 / 1024.0_f32;
        for (source, expected) in [
            (0., 0.),
            (f32::from_bits(1), 0.),
            (sub / 2., 0.),
            ((sub / 2.).next_up(), sub),
            (1.5 * sub, 2. * sub),
            (2.5 * sub, 2. * sub),
            (1023.5 * sub, 1024. * sub),
            (1. + ulp / 2., 1.),
            (1. + 1.5 * ulp, 1. + 2. * ulp),
            (2. - ulp / 2., 2.),
            (65_520.0_f32.next_down(), 65_504.),
        ] {
            for sign in [-1.0_f32, 1.] {
                assert_eq!(
                    binary16(source * sign).unwrap().to_bits(),
                    (expected * sign).to_bits()
                );
            }
        }
        for source in [65_520., -65_520., f32::MAX, f32::NEG_INFINITY, f32::NAN] {
            assert_eq!(binary16(source), None);
        }
    }

    #[test]
    fn regions_are_disjoint_and_global_fill_needs_all_bands() {
        let g = Geometry {
            resized_wh: [2, 1],
            pad_ltrb: [1, 1, 0, 1],
            evidence: Evidence::Observed,
        };
        let a = [[5, 4, 3]; 9];
        let mut b = [[5, 6, 0]; 9];
        b[4..6].copy_from_slice(&a[4..6]);
        let r = partition(&a, &b, g);
        assert_eq!(r["status"], "FILL_ONLY");
        assert_eq!(r["ref_fill_bgr"], json!([5, 4, 3]));
        assert_eq!(r["cand_fill_bgr"], json!([5, 6, 0]));
        let zones = &r["regions"];
        assert_eq!(zones["top"]["first_at_xyc"], json!([0, 0, 1]));
        assert_eq!(zones["bottom"]["max_at_xyc"], json!([0, 2, 2]));
        assert_eq!(zones["left"]["different_elements"], 2);
        assert_eq!(zones["right"]["area_pixels"], 0);
        assert!(zones["right"]["ref_fill_bgr"].is_null());
        assert_eq!(zones["content"]["area_pixels"], 2);
        assert_eq!(zones["content"]["different_pixels"], 0);
        b[3] = a[3]; // A constant left band is no longer consistent with the others.
        let partial = partition(&a, &b, g);
        assert_eq!(partial["status"], "BORDER_DIFF");
        assert!(partial["cand_fill_bgr"].is_null());
        b[5][2] ^= 1;
        let inside = partition(&a, &b, g);
        assert_eq!(inside["status"], "CONTENT_DIFF");
        assert_eq!(
            inside["regions"]["content"]["first_at_xyc"],
            json!([2, 1, 2])
        );
    }
}
