//! Read-only six-order trial on the arrays already opened by quick::diff.
//! Neither the original verdict nor the probe's compatible orders are inputs.
use crate::{
    format::Dtype,
    npy::Array,
    probe::ORDERS,
    spatial::{Accumulator, Spatial},
};
use serde::Serialize;
use serde_json::{Value, json};

type Order = [usize; 3];
type Pixel = [f64; 3];

const COLOR: &str =
    "用 pixelaudit probe color -o chart.png 生成色卡，两端按恒等几何采集，核对实际通道。";
const RESIDUAL: &str = "用 pixelaudit probe color -o chart.png 核对通道，并采集两端的内容框、补边和最终输入。固定 640 方形居中等比且无裁剪时，可用 pixelaudit probe rounding -o size.png 核对取整。";
const RECAPTURE: &str = "核对原始数组的形状、布局、类型和有限性，再从相同采集点分别重采。";

#[derive(Default, Serialize)]
struct Row {
    order: Order,
    mean_abs: f64,
    max_abs: f64,
    max_at_xyc: Option<[usize; 3]>,
    nonzero_elements: usize,
    first_nonzero_xyc: Option<[usize; 3]>,
    over_tolerance_elements: usize,
    over_tolerance_pixels: usize,
    first_over_xyc: Option<[usize; 3]>,
}

impl Row {
    #[inline]
    fn pixel(&mut self, x: usize, y: usize, a: Pixel, b: Pixel, limit: Pixel) {
        let mut over = false;
        for (c, k) in self.order.into_iter().enumerate() {
            let d = (b[k] - a[c]).abs();
            if d == 0. {
                continue;
            }
            self.mean_abs += d;
            self.nonzero_elements += 1;
            self.first_nonzero_xyc.get_or_insert([x, y, c]);
            if d > self.max_abs {
                self.max_abs = d;
                self.max_at_xyc = Some([x, y, c]);
            }
            if d > limit[c] {
                over = true;
                self.over_tolerance_elements += 1;
                self.first_over_xyc.get_or_insert([x, y, c]);
            }
        }
        self.over_tolerance_pixels += usize::from(over);
    }
}

// Welford's recurrence avoids squaring and subtracting two nearly equal means.
// Pair differences compare channels at the very same position on one side.
#[derive(Default)]
struct Moments {
    mean: Pixel,
    sum_squared: Pixel,
    pair_abs: Pixel,
}
#[derive(Serialize)]
struct Signal {
    min_std: f64,
    min_pair_mae: f64,
}
impl Moments {
    #[inline]
    fn add(&mut self, pixel: Pixel, inverse_count: f64) {
        for c in 0..3 {
            let delta = pixel[c] - self.mean[c];
            self.mean[c] += delta * inverse_count;
            self.sum_squared[c] += delta * (pixel[c] - self.mean[c]);
            self.pair_abs[c] += (pixel[c] - pixel[(c + 1) % 3]).abs();
        }
    }

    fn finish(self, n: usize) -> Signal {
        let min_mean = |v: Pixel| v.into_iter().fold(f64::INFINITY, f64::min) / n as f64;
        Signal {
            min_std: min_mean(self.sum_squared).max(0.).sqrt(),
            min_pair_mae: min_mean(self.pair_abs),
        }
    }
}

// Preserve the pre-registered signal checks as explanatory flags. Even a
// unique, well separated minimum cannot distinguish a channel permutation
// from a one-column shift on periodic textures. No input gets a recommendation.
fn abstain(
    wh: [usize; 2],
    signals: [&Signal; 2],
    scale: f64,
    gap: f64,
    identity: &Row,
    best: Option<&Row>,
) -> Option<&'static str> {
    let [w, h] = wh;
    if w < 2 || h < 2 || w * h < 16 {
        return Some("TOO_FEW_PIXELS");
    }
    if signals.iter().any(|s| s.min_std < 0.02 * scale) {
        return Some("LOW_TEXTURE");
    }
    if signals.iter().any(|s| s.min_pair_mae < 0.05 * scale) {
        return Some("SIMILAR_CHANNELS");
    }
    let Some(best) = best else {
        return Some("TIED");
    };
    if gap < 0.02 * scale {
        Some("SMALL_GAP")
    } else if identity.over_tolerance_elements == 0 {
        Some("NO_ORIGINAL_EXCEEDANCE")
    } else if best.order == identity.order {
        Some("IDENTITY_BEST")
    } else if best.mean_abs > 0.01 * scale || best.max_abs > 0.02 * scale {
        Some("LARGE_RESIDUAL")
    } else if best.mean_abs > 0.10 * identity.mean_abs {
        Some("WEAK_IMPROVEMENT")
    } else {
        None
    }
}

// Only the unique numerical minimum needs a spatial pass. Reuse the exact
// streaming eight-neighbour component and tail logic, with no reordered copy.
fn spatial(a: &Array, b: &Array, row: &Row, atol: f64, rtol: f64) -> Spatial {
    if row.nonzero_elements == 0 {
        return Spatial::zero(a.wh);
    }
    let [w, h] = a.wh;
    let mut stats = Accumulator::new(a.wh);
    for p in 0..w * h {
        let (x, y) = (p % w, p / w);
        let (mut count, mut peak) = (0, (0, 0.));
        for (c, k) in row.order.into_iter().enumerate() {
            let r = a.value(p, c);
            let d = (b.value(p, k) - r).abs();
            stats.scalar(x, y, d);
            if d > atol + rtol * r.abs() {
                count += 1;
                if d > peak.1 {
                    peak = (c, d);
                }
            }
        }
        stats.pixel(x, y, count, peak);
    }
    stats.finish()
}

fn unavailable(reason: &str) -> Value {
    json!({
        "status":"UNAVAILABLE", "reason":reason, "diagnostic_only":true,
        "orders":[], "best_order":null, "runner_up_gap_mae":null, "candidate_order":null,
        "residual_spatial":null, "information":null, "next_step":RECAPTURE
    })
}

/// An order maps reference channel c to candidate channel order[c]. The
/// identity is always orders[0]. Read only validated single-image arrays.
pub fn trial(a: &Array, b: &Array, atol: f64, rtol: f64) -> Value {
    if a.shape != b.shape {
        return unavailable("SHAPE_MISMATCH");
    }
    if a.layout != b.layout {
        return unavailable("LAYOUT_MISMATCH");
    }
    if a.dtype != b.dtype {
        return unavailable("DTYPE_MISMATCH");
    }
    let [w, h] = a.wh;
    let n = w * h;
    let (atol, rtol, mut scale) = match a.dtype {
        Dtype::U8 | Dtype::I8 => (0., 0., 255_f64),
        Dtype::F32 | Dtype::F16 => (atol, rtol, 1_f64),
    };
    let mut rows = ORDERS.map(|(_, order)| Row {
        order,
        ..Row::default()
    });
    let (mut left, mut right) = (Moments::default(), Moments::default());
    for p in 0..n {
        let r = [0, 1, 2].map(|c| a.value(p, c));
        let v = [0, 1, 2].map(|c| b.value(p, c));
        if a.dtype.is_float() {
            for x in r.into_iter().chain(v) {
                if !x.is_finite() {
                    return unavailable("NONFINITE");
                }
                scale = scale.max(x.abs());
            }
        }
        let inverse_count = 1. / (p + 1) as f64;
        left.add(r, inverse_count);
        right.add(v, inverse_count);
        let limit = r.map(|x| atol + rtol * x.abs());
        for row in &mut rows {
            row.pixel(p % w, p / w, r, v, limit);
        }
    }
    for row in &mut rows {
        row.mean_abs /= (3 * n) as f64;
    }
    let (reference, candidate) = (left.finish(n), right.finish(n));
    let mut ranked = rows.each_ref();
    ranked.sort_unstable_by(|a, b| a.mean_abs.total_cmp(&b.mean_abs));
    let gap = ranked[1].mean_abs - ranked[0].mean_abs;
    let best = (gap > 1e-12 * scale).then_some(ranked[0]);
    let reason = abstain(a.wh, [&reference, &candidate], scale, gap, &rows[0], best)
        .unwrap_or("NON_IDENTIFIABLE");
    let order = best.map(|r| r.order);
    let residual = best.map(|r| spatial(a, b, r, atol, rtol));
    let step = if best.is_some_and(|r| r.over_tolerance_elements > 0) {
        RESIDUAL
    } else {
        COLOR
    };
    json!({
        "status":"ABSTAIN",
        "reason":reason, "diagnostic_only":true,
        "orders":rows, "best_order":order, "runner_up_gap_mae":gap,
        "candidate_order":null,
        "residual_spatial":residual,
        "information":{"scale":scale, "pixels":n, "ref":reference, "cand":candidate,
                       "atol":atol, "rtol":rtol},
        "next_step":step
    })
}

fn reason_text(reason: &str) -> &'static str {
    match reason {
        "NON_IDENTIFIABLE" => "仅凭残差不能区分通道变化与几何错位",
        "TOO_FEW_PIXELS" => "样本不足",
        "LOW_TEXTURE" => "通道缺少空间变化",
        "SIMILAR_CHANNELS" => "通道过于相似",
        "TIED" => "多种排列并列",
        "SMALL_GAP" => "前两名过于接近",
        "NO_ORIGINAL_EXCEEDANCE" => "原位没有超差",
        "IDENTITY_BEST" => "原顺序的 MAE 最低",
        "LARGE_RESIDUAL" => "残差仍大",
        "WEAK_IMPROVEMENT" => "改善不足",
        _ => "输入不可比",
    }
}

// Keep the full values in JSON. Tiny residuals must stay visible in a terminal.
fn compact(value: &Value) -> String {
    let Some(x) = value.as_f64() else {
        return "—".into();
    };
    if x != 0. && !(1e-4..1e5).contains(&x) {
        format!("{x:.5e}")
    } else {
        format!("{x:.6}")
            .trim_end_matches('0')
            .trim_end_matches('.')
            .to_owned()
    }
}

/// Display only the diagnostic facts. The caller prints the original verdict.
pub fn print(t: &Value) {
    let Some(rows) = t["orders"].as_array().filter(|v| !v.is_empty()) else {
        eprintln!(
            "通道试算不可用。{}",
            t["next_step"].as_str().unwrap_or(RECAPTURE)
        );
        return;
    };
    let result = match t["reason"].as_str() {
        Some(why) => format!("弃权，{}", reason_text(why)),
        None => "弃权，证据不足".to_owned(),
    };
    eprintln!("只读通道试算 · {result}。不能确定色序或根因，原判定不变。");
    eprintln!("六种排列的 MAE 约值 · 每一项按参考通道顺序列出候选索引");
    for group in rows.chunks(3) {
        let mae = group
            .iter()
            .map(|r| format!("{} {:<12}", r["order"], compact(&r["mean_abs"])))
            .collect::<Vec<_>>()
            .join("  ");
        eprintln!("  {}", mae.trim_end());
    }
    if let Some(row) = rows.iter().find(|r| r["order"] == t["best_order"]) {
        let s = &t["residual_spatial"];
        eprintln!(
            "最低 MAE 对应 {} · 与次低相差约 {}",
            row["order"],
            compact(&t["runner_up_gap_mae"])
        );
        eprintln!(
            "试算后非零 {} 标量，超差 {} 标量 / {} 像素，超差区域 {}",
            row["nonzero_elements"],
            row["over_tolerance_elements"],
            row["over_tolerance_pixels"],
            s["region_count"]
        );
        if !row["max_at_xyc"].is_null() {
            eprintln!(
                "剩余最大绝对差 {} @ {} · [x,y,参考通道] 从 0 开始",
                row["max_abs"], row["max_at_xyc"]
            );
        }
        if !row["first_over_xyc"].is_null() {
            eprintln!(
                "首次超差 {} · 超差峰值所在区域半开框 [x0,y0,x1,y1] {}",
                row["first_over_xyc"], s["regions"][0]["bbox_xyxy"]
            );
        }
    } else {
        eprintln!("最低 MAE 并列，未选择单一排列。");
    }
    eprintln!("下一步 · {}", t["next_step"].as_str().unwrap_or(COLOR));
}
