//! Bind explanatory data to measured stages. These checks use only published
//! invariants. They never infer pixel data or recalculate array statistics.
use super::document;
use crate::{
    diagnostics,
    error::Code,
    explain,
    format::{Evidence, Mode, Stage, Wh},
    report::{CaseResult, Report, StageResult},
};
use serde_json::{Value, json};

fn closed(o: &Value, keys: &[&str]) -> bool {
    o.as_object()
        .is_some_and(|m| m.len() == keys.len() && keys.iter().all(|k| m.contains_key(*k)))
}
fn coord(v: &Value, present: bool, [x, y]: Wh, [w, h]: Wh) -> bool {
    if !present {
        return v.is_null();
    }
    let Ok([u, v, c]) = serde_json::from_value::<[usize; 3]>(v.clone()) else {
        return false;
    };
    (x..x + w).contains(&u) && (y..y + h).contains(&v) && c < 3
}
// Call only after coord has validated each component and the extent.
// A first differing scalar leaves room for the entire recorded population.
fn offset(v: &Value, [x, y]: Wh, width: usize) -> u64 {
    let [u, v, c] = std::array::from_fn(|i| v[i].as_u64().unwrap() as usize);
    (((v - y) * width + (u - x)) * 3 + c) as u64
}
fn precision_bounds(
    v: &Value,
    wh: Wh,
    r: &Report,
    original: f64,
    max: f64,
    d: &StageResult,
) -> bool {
    // A successful binary16 trial contains no overflow. For a reference
    // in range, bound the rounding by half an ULP in the largest possible
    // bin. At powers of two the upper endpoint itself rounds exactly.
    let magnitude = if d.ref_codes.contains(&Code::Range) {
        65_520.
    } else {
        r.policy.input().max_magnitude().min(65_520.)
    };
    let bits = (magnitude as f32).to_bits().saturating_sub(1);
    let exponent = ((bits >> 23) as i32 - 127).max(-14);
    let bound = 2.0_f64.powi(exponent - 11);
    let allowance = 2. * f64::EPSILON * original.max(max);
    if (max - original).abs() > bound + allowance {
        return false;
    }
    let n = (wh[0] * wh[1] * 3) as u64;
    let unequal = v["unequal_elements"].as_u64().unwrap();
    let diff = v["different_elements"].as_u64().unwrap();
    if unequal == 0 {
        return true;
    }
    let pos = |field: &str| offset(&v[field], [0, 0], wh[0]);
    let first = pos("first_unequal_at_xyc");
    let peak = pos("max_at_xyc");
    if first > peak || first > n - unequal {
        return false;
    }
    // With relative tolerance, a maximum absolute error can lie inside its
    // own band. Only force it to exceed when it exceeds every possible band.
    let peak_exceeds = max > r.policy.atol + r.policy.rtol * magnitude;
    if diff == 0 {
        return !peak_exceeds;
    }
    let over = pos("first_at_xyc");
    first <= over
        && over <= n - diff
        && (first == over || unequal - diff > 0)
        && (!peak_exceeds || over <= peak && (diff != 1 || over == peak))
}
fn block(d: &StageResult, active: bool, files: &Value) -> Option<&'static str> {
    if d.codes.contains(&Code::OriginalInvalid) {
        Some("ORIGINAL_INVALID")
    } else if d.codes.contains(&Code::SourceMismatch) {
        Some("SOURCE_MISMATCH")
    } else if !active {
        Some("SKIP")
    } else if ["ref", "cand"]
        .iter()
        .any(|&side| files[side]["state"] != "VERIFIED")
    {
        Some("MISSING")
    } else {
        None
    }
}
fn incompatible(d: &StageResult) -> bool {
    d.codes.contains(&Code::Abi) || d.codes.contains(&Code::Shape)
}
fn fp16(v: &Value, c: &CaseResult, files: &Value, r: &Report) -> bool {
    let d = &c.stages.model_input;
    if let Some(reason) = block(d, true, files) {
        return v == &explain::no_fp16(reason);
    }
    if incompatible(d) || r.policy.input().dtype != crate::format::Dtype::F32 {
        return v == &explain::no_fp16("INCOMPATIBLE");
    }
    if d.codes.contains(&Code::Nonfinite) {
        return v == &explain::no_fp16("NONFINITE");
    }
    let Some(m) = &d.metrics else {
        return false;
    };
    if v["status"] == "UNAVAILABLE" {
        return (d.ref_codes.contains(&Code::Range) || r.policy.input().max_magnitude() >= 65_520.)
            && v == &explain::no_fp16("OVERFLOW");
    }
    // Rounding can move an endpoint outside a narrow policy interval.
    // Monotonic rounding of the two endpoints bounds the possible trial
    // residual even when the original maximum was attained elsewhere.
    let [lo, hi] = r.policy.input().value_range;
    let rounded = |v: f64| {
        let last = 65_520_f32.next_down();
        f64::from(explain::binary16((v as f32).clamp(-last, last)).unwrap())
    };
    let max_residual = (hi - rounded(lo)).abs().max((lo - rounded(hi)).abs());
    let wh = r.policy.target_wh;
    let n = (wh[0] * wh[1] * 3) as u64;
    let (Some(converted), Some(unequal), Some(diff), Some(max)) = (
        v["converted_elements"].as_u64(),
        v["unequal_elements"].as_u64(),
        v["different_elements"].as_u64(),
        v["max_abs"].as_f64(),
    ) else {
        return false;
    };
    let status = if diff > 0 {
        "RESIDUAL"
    } else if unequal > 0 {
        "WITHIN_TOLERANCE"
    } else {
        "EXACT"
    };
    closed(
        v,
        &[
            "status",
            "reason",
            "informative",
            "total_elements",
            "original_different_elements",
            "converted_elements",
            "unequal_elements",
            "different_elements",
            "max_abs",
            "max_at_xyc",
            "first_unequal_at_xyc",
            "first_at_xyc",
        ],
    ) && v["status"] == status
        && v["reason"].is_null()
        && v["total_elements"] == n
        && v["original_different_elements"] == m.different_elements
        && converted <= n
        && unequal <= n
        && diff <= unequal
        && diff.abs_diff(m.different_elements as u64) <= converted
        && (unequal != 1 || v["first_unequal_at_xyc"] == v["max_at_xyc"])
        && (unequal != diff || v["first_unequal_at_xyc"] == v["first_at_xyc"])
        && (r.policy.atol != 0. || r.policy.rtol != 0. || diff == unequal)
        && (d.codes.contains(&Code::Range) || max <= max_residual)
        && max >= 0.
        && (max == 0.) == (unequal == 0)
        && (diff == 0 || max > r.policy.atol)
        && (r.policy.rtol != 0. || (max > r.policy.atol) == (diff > 0))
        && (converted != 0
            || (max == m.max_abs
                && diff == m.different_elements as u64
                && v["max_at_xyc"] == json!(m.max_at_xyc)))
        && (m.max_abs != 0. || converted == unequal)
        && v["informative"] == (m.max_abs > 0. && converted != 0)
        && coord(&v["max_at_xyc"], unequal > 0, [0, 0], wh)
        && coord(&v["first_unequal_at_xyc"], unequal > 0, [0, 0], wh)
        && coord(&v["first_at_xyc"], diff > 0, [0, 0], wh)
        && precision_bounds(v, wh, r, m.max_abs, max, d)
}
fn colour(v: &Value) -> bool {
    v.is_null() || serde_json::from_value::<[u8; 3]>(v.clone()).is_ok()
}

// With two uniform colours every pixel in this strip has the same
// deltas. Validate their claimed support without emitting the colours.
fn constant_strip(zone: &Value, [x, y]: Wh, area: u64) -> bool {
    let (Ok(a), Ok(b)) = (
        serde_json::from_value::<[u8; 3]>(zone["ref_fill_bgr"].clone()),
        serde_json::from_value::<[u8; 3]>(zone["cand_fill_bgr"].clone()),
    ) else {
        return true;
    };
    let delta: [u8; 3] = std::array::from_fn(|i| a[i].abs_diff(b[i]));
    let first = delta.iter().position(|&d| d != 0);
    let peak = delta.into_iter().max().unwrap();
    let peak_channel = delta.iter().position(|&d| d != 0 && d == peak);
    let changed = delta.iter().filter(|&&d| d != 0).count() as u64;
    zone["different_pixels"] == if changed == 0 { 0 } else { area }
        && zone["different_elements"] == changed * area
        && zone["max_abs"] == peak
        && zone["first_at_xyc"] == json!(first.map(|channel| [x, y, channel]))
        && zone["max_at_xyc"] == json!(peak_channel.map(|channel| [x, y, channel]))
}

fn padding(v: &Value, c: &CaseResult, files: &Value, r: &Report) -> bool {
    let d = &c.stages.letterbox;
    let no = |reason| v == &explain::no_padding(reason);
    if let Some(reason) = block(d, r.mode == Mode::Full, files) {
        return no(reason);
    }
    if d.codes.contains(&Code::GeometryInvalid) {
        return no("GEOMETRY_INVALID");
    }
    let (Some(l), Some(b)) = (c.ref_geometry, c.cand_geometry) else {
        return no("GEOMETRY_MISSING");
    };
    if l.evidence == Evidence::Derived || b.evidence == Evidence::Derived {
        return no("GEOMETRY_MISSING");
    }
    if c.stages.resized.status == crate::report::Status::Incomplete {
        return no("MISSING");
    }
    if l.pad_ltrb != b.pad_ltrb || l.resized_wh != b.resized_wh {
        return no("GEOMETRY_MISMATCH");
    }
    if incompatible(d) || d.metrics.is_none() {
        return no("INCOMPATIBLE");
    }
    if l.pad_ltrb == [0; 4] {
        return v
            == &json!({"status":"NOT_APPLICABLE","reason":null,
            "regions":null,"ref_fill_bgr":null,"cand_fill_bgr":null});
    }
    if !closed(
        v,
        &[
            "status",
            "reason",
            "regions",
            "ref_fill_bgr",
            "cand_fill_bgr",
        ],
    ) || !v["reason"].is_null()
        || !closed(
            &v["regions"],
            &["content", "top", "bottom", "left", "right"],
        )
    {
        return false;
    }
    let [w, h] = l.resized_wh;
    let [x, y, right, bottom] = l.pad_ltrb;
    let width = x + w + right;
    let mut sums = [0; 2];
    let mut peak: Option<(u64, [usize; 3])> = None;
    let mut fills: [Option<&Value>; 2] = [None, None];
    let mut uniform = [true; 2];
    for (name, origin, size) in [
        ("content", [x, y], [w, h]),
        ("top", [0, 0], [width, y]),
        ("bottom", [0, y + h], [width, bottom]),
        ("left", [0, y], [x, h]),
        ("right", [x + w, y], [right, h]),
    ] {
        let zone = &v["regions"][name];
        let area = (size[0] * size[1]) as u64;
        let (Some(p), Some(n), Some(m)) = (
            zone["different_pixels"].as_u64(),
            zone["different_elements"].as_u64(),
            zone["max_abs"].as_u64(),
        ) else {
            return false;
        };
        let mut keys = vec![
            "area_pixels",
            "different_pixels",
            "different_elements",
            "max_abs",
            "first_at_xyc",
            "max_at_xyc",
        ];
        if name != "content" {
            if !constant_strip(zone, origin, area) {
                return false;
            }
            for (side, key) in ["ref_fill_bgr", "cand_fill_bgr"].into_iter().enumerate() {
                keys.push(key);
                let val = &zone[key];
                if !colour(val) || (area == 0 && !val.is_null()) {
                    return false;
                }
                if area != 0 {
                    if val.is_null() || fills[side].is_some_and(|f| f != val) {
                        uniform[side] = false;
                    }
                    fills[side] = Some(val);
                }
            }
        }
        if !closed(zone, &keys)
            || zone["area_pixels"] != area
            || p > area
            || n < p
            || n > p * 3
            || m > 255
            || (p == 0) != (m == 0)
            || (n == 1 && zone["max_at_xyc"] != zone["first_at_xyc"])
            || !coord(&zone["max_at_xyc"], p > 0, origin, size)
            || !coord(&zone["first_at_xyc"], p > 0, origin, size)
        {
            return false;
        }
        if p > 0 {
            let first = offset(&zone["first_at_xyc"], origin, size[0]);
            let peak = offset(&zone["max_at_xyc"], origin, size[0]);
            if first > peak
                || first > 3 * area - n
                || first / 3 > area - p
                || (p == 1 && first / 3 != peak / 3)
                || (m == 1 && first != peak)
            {
                return false;
            }
        }
        sums[0] += p;
        sums[1] += n;
        if m > 0 {
            let Ok([u, v, k]) = serde_json::from_value::<[usize; 3]>(zone["max_at_xyc"].clone())
            else {
                return false;
            };
            let tie = [v, u, k];
            if peak.is_none_or(|(prior, pos)| m > prior || (m == prior && tie < pos)) {
                peak = Some((m, tie));
            }
        }
    }
    for (side, key) in ["ref_fill_bgr", "cand_fill_bgr"].into_iter().enumerate() {
        if uniform[side] {
            if Some(&v[key]) != fills[side] {
                return false;
            }
        } else if !v[key].is_null() {
            return false;
        }
    }
    let m = d.metrics.as_ref().unwrap();
    let status = if v["regions"]["content"]["different_pixels"] != 0 {
        "CONTENT_DIFF"
    } else if sums[0] == 0 {
        "UNCHANGED"
    } else if uniform == [true, true] && v["ref_fill_bgr"] != v["cand_fill_bgr"] {
        "FILL_ONLY"
    } else {
        "BORDER_DIFF"
    };
    v["status"] == status
        && sums == [m.different_pixels as u64, m.different_elements as u64]
        && peak.map_or(0, |p| p.0) as f64 == m.max_abs
        && peak.map(|(_, [y, x, k])| [x, y, k]) == m.max_at_xyc
}
pub fn valid(doc: &Value, r: &Report, hash: &str, attachments: &Value) -> bool {
    closed(
        doc,
        &[
            "format",
            "scope",
            "report_sha256",
            "atol",
            "rtol",
            "note",
            "cases",
        ],
    ) && doc["format"] == diagnostics::FORMAT
        && doc["report_sha256"] == hash
        && doc["scope"] == json!(r.scope)
        && doc["note"] == diagnostics::NOTE
        && document::matches(&doc["atol"], &json!(r.policy.atol))
        && document::matches(&doc["rtol"], &json!(r.policy.rtol))
        && r.cases.iter().enumerate().all(|(i, c)| {
            let row = &doc["cases"][i];
            let files = &attachments["cases"][i]["stages"];
            let structure = if let Some(aligned) = row.get("layout_trial") {
                closed(row, &["sample", "fp16", "padding", "layout_trial"])
                    && diagnostics::layout::valid(aligned, &c.stages.model_input, &r.policy)
            } else {
                closed(row, &["sample", "fp16", "padding"])
            };
            structure
                && fp16(&row["fp16"], c, &files[Stage::ModelInput.name()], r)
                && padding(&row["padding"], c, &files[Stage::Letterbox.name()], r)
        })
}
