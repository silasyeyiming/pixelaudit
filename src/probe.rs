//! Experimental diagnostics. Probe results cannot be converted to a PASS.
use crate::{
    error::{Code, Result, require},
    format::{Dtype, Layout, Wh},
    images,
    npy::Array,
    storage,
};
use clap::Subcommand;
use serde::Serialize;
use std::{io::Write, path::PathBuf};

#[derive(Subcommand)]
pub enum Probe {
    /// 固定 640 方形、居中、等比无裁剪。按引导顺序传入实测内容高度
    Rounding {
        #[arg(value_name = "HEIGHT")]
        heights: Vec<usize>,
        /// 写入下一张校验 PNG
        #[arg(short, long)]
        out: Option<PathBuf>,
        #[arg(long)]
        json: bool,
    },
    /// 生成彩色色卡，或读入该色卡在恒等几何下的 NPY 观测
    Color {
        /// 写入新 640×640 PNG
        #[arg(
            short,
            long,
            required_unless_present = "input",
            conflicts_with = "input"
        )]
        out: Option<PathBuf>,
        /// 检查此色卡对应的实际三通道数组
        #[arg(long)]
        input: Option<PathBuf>,
        #[arg(long, value_enum, requires = "input")]
        layout: Option<Layout>,
        /// 最大拟合及留出误差预算，以观测值为单位
        #[arg(long, default_value_t = 0.00001)]
        tolerance: f64,
        /// 可选的期望通道顺序，如 RGB。未指定时只描述观测
        #[arg(long, requires = "input")]
        reference: Option<String>,
        #[arg(long)]
        json: bool,
    },
}
const SIZES: [Wh; 3] = [[1280, 721], [1280, 719], [1600, 901]];
const RULES: [&str; 4] = ["trunc", "nearest_even", "half_up", "ceil"];
/// Positive rational arithmetic, including exact ties.
fn predictions([w, h]: Wh) -> [usize; 4] {
    let (q, r) = (640 * h / w, 640 * h % w);
    [
        q,
        q + usize::from(r * 2 > w || (r * 2 == w && q % 2 == 1)),
        q + usize::from(2 * r >= w),
        q + usize::from(r > 0),
    ]
}
#[derive(Serialize, Debug)]
struct Reading {
    source_wh: Wh,
    content_h: usize,
}
#[derive(Serialize, Debug)]
struct Review {
    observed: Vec<Reading>,
    state: &'static str,
    compatible: Vec<&'static str>,
    next_wh: Option<Wh>,
    predictions: std::collections::BTreeMap<usize, Vec<&'static str>>,
}
fn review(heights: &[usize]) -> Result<Review> {
    let mut active = vec![0, 1, 2, 3];
    let mut observed: Vec<Reading> = vec![];
    for step in 0..=heights.len() {
        let next = SIZES
            .into_iter()
            .filter(|wh| !observed.iter().any(|r| r.source_wh == *wh))
            .map(|wh| {
                let p = predictions(wh);
                let worst = active
                    .iter()
                    .map(|&i| active.iter().filter(|&&j| p[i] == p[j]).count())
                    .max()
                    .unwrap_or(0);
                (wh, worst)
            })
            .filter(|&(_, score)| score < active.len())
            .min_by_key(|x| x.1)
            .map(|x| x.0);
        if let Some(&h) = heights.get(step) {
            let source_wh =
                next.ok_or_else(|| Code::Schema.err("无更多待测图，请勿追加未经请求的测量"))?;
            require(
                (1..=640).contains(&h),
                Code::Schema,
                "请传入 1 到 640 的实测内容高度",
            )?;
            let p = predictions(source_wh);
            active.retain(|&i| p[i] == h);
            observed.push(Reading {
                source_wh,
                content_h: h,
            });
        } else {
            let mut table = std::collections::BTreeMap::<_, Vec<_>>::new();
            if let Some(wh) = next {
                for &i in &active {
                    table.entry(predictions(wh)[i]).or_default().push(RULES[i]);
                }
            }
            let state = match active.len() {
                0 => "out_of_set",
                1 => "compatible",
                _ if next.is_some() => "need_measurement",
                _ => "ambiguous",
            };
            return Ok(Review {
                observed,
                state,
                compatible: active.iter().map(|&i| RULES[i]).collect(),
                next_wh: next,
                predictions: table,
            });
        }
    }
    unreachable!()
}
fn marker([w, h]: Wh, x: usize, y: usize) -> [u8; 3] {
    if y < 60 {
        return [245, 60, 29];
    }
    if y >= h - 60 {
        return [0, 174, 203];
    }
    if x < 60 {
        return [252, 195, 32];
    }
    if x >= w - 60 {
        return [147, 73, 235];
    }
    if (x < w / 3 && y < h / 2) || (x > w * 3 / 4 && y > h * 2 / 3) {
        [27, 52, 84]
    } else {
        [234, 241, 240]
    }
}

const PATCHES: [[u8; 3]; 16] = [
    [16, 16, 16],
    [81, 81, 81],
    [164, 164, 164],
    [242, 242, 242],
    [234, 29, 57],
    [45, 219, 113],
    [32, 68, 245],
    [241, 172, 37],
    [151, 35, 202],
    [51, 181, 228],
    [12, 117, 90],
    [235, 85, 25],
    [90, 88, 180],
    [176, 210, 74],
    [18, 158, 208],
    [188, 30, 121],
];
pub(crate) const ORDERS: [(&str, [usize; 3]); 6] = [
    ("RGB", [0, 1, 2]),
    ("RBG", [0, 2, 1]),
    ("GRB", [1, 0, 2]),
    ("GBR", [1, 2, 0]),
    ("BRG", [2, 0, 1]),
    ("BGR", [2, 1, 0]),
];
/// Only called after the original arrays have been found comparable, finite
/// and different. An order maps each reference channel to a candidate channel.
/// Evaluate against every element; a matching permutation is not a diagnosis.
pub fn matching_orders(a: &Array, b: &Array, atol: f64, rtol: f64) -> Vec<[usize; 3]> {
    let (atol, rtol) = if a.dtype == Dtype::U8 {
        (0., 0.)
    } else {
        (atol, rtol)
    };
    let mut orders = ORDERS[1..]
        .iter()
        .map(|&(_, order)| order)
        .collect::<Vec<_>>();
    for p in 0..a.wh[0] * a.wh[1] {
        let reference = [0, 1, 2].map(|c| a.value(p, c));
        let candidate = [0, 1, 2].map(|c| b.value(p, c));
        orders.retain(|order| {
            (0..3).all(|c| {
                let r = reference[c];
                (candidate[order[c]] - r).abs() <= atol + rtol * r.abs()
            })
        });
        if orders.is_empty() {
            break;
        }
    }
    orders
}
#[derive(Serialize)]
struct Fit {
    order: &'static str,
    slope: [f64; 3],
    offset: [f64; 3],
    train_max: f64,
    holdout_max: f64,
}
#[derive(Serialize)]
struct ColorReview<'a> {
    state: &'static str,
    compatible: Vec<&'static str>,
    reference: Option<&'a str>,
    reference_compatible: Option<bool>,
    tolerance: f64,
    fits: Vec<Fit>,
}
fn color<'a>(a: &Array, tolerance: f64, reference: Option<&'a str>) -> Result<ColorReview<'a>> {
    require(
        a.wh == [640, 640],
        Code::Schema,
        "要求 640×640 原色卡经过恒等几何，禁用补边、裁剪和缩放",
    )?;
    require(
        tolerance.is_finite() && tolerance >= 0.,
        Code::Schema,
        "容差无效",
    )?;
    if let Some(r) = reference {
        require(
            ORDERS.iter().any(|(name, _)| *name == r),
            Code::Schema,
            "参照应为 RGB 的排列",
        )?;
    }
    require(
        crate::metrics::facts(a, None).is_empty(),
        Code::Nonfinite,
        "输入含非有限值",
    )?;
    let mut fits = vec![];
    let mut compatible = vec![];
    for (order, indices) in ORDERS {
        let mut fit = Fit {
            order,
            slope: [0.; 3],
            offset: [0.; 3],
            train_max: 0.,
            holdout_max: 0.,
        };
        for (c, k) in indices.into_iter().enumerate() {
            let pos = |i: usize| (i / 4 * 160 + 80) * 640 + (i % 4) * 160 + 80;
            let x = |i: usize| PATCHES[i][k] as f64;
            let y = |i: usize| a.value(pos(i), c);
            let mean_x = (0..12).map(x).sum::<f64>() / 12.;
            let mean_y = (0..12).map(y).sum::<f64>() / 12.;
            let cov = (0..12)
                .map(|i| (x(i) - mean_x) * (y(i) - mean_y))
                .sum::<f64>();
            let var = (0..12).map(|i| (x(i) - mean_x).powi(2)).sum::<f64>();
            let slope = cov / var;
            let bias = mean_y - slope * mean_x;
            fit.slope[c] = slope;
            fit.offset[c] = bias;
            for i in 0..16 {
                for delta in [0, 32, -32, 32 * 640, -32 * 640] {
                    let v = a.value((pos(i) as isize + delta) as usize, c);
                    let err = (slope * x(i) + bias - v).abs();
                    if i < 12 {
                        fit.train_max = fit.train_max.max(err);
                    } else {
                        fit.holdout_max = fit.holdout_max.max(err);
                    }
                }
            }
        }
        if fit.train_max.max(fit.holdout_max) <= tolerance {
            compatible.push(order);
        }
        fits.push(fit);
    }
    let state = match compatible.len() {
        0 => "out_of_set",
        1 => "compatible",
        _ => "ambiguous",
    };
    let reference_compatible = reference.map(|r| compatible.contains(&r));
    Ok(ColorReview {
        state,
        compatible,
        reference,
        reference_compatible,
        tolerance,
        fits,
    })
}
impl Probe {
    pub fn run(self) -> Result<u8> {
        match self {
            Self::Rounding { heights, out, json } => {
                let r = review(&heights)?;
                if let Some(path) = out {
                    let wh = r
                        .next_wh
                        .ok_or_else(|| Code::Schema.err("本轮已结束，无待生成的下一张图"))?;
                    storage::save_file(&path, &images::encode(wh, |x, y| marker(wh, x, y))?)?;
                }
                if json {
                    std::io::stdout().write_all(&storage::json(&r)?)?;
                } else {
                    eprintln!(
                        "固定 640×640，居中等比、无 auto、无裁剪。只填实测内容高度，不能用最终 shape 代替。"
                    );
                    eprintln!("{} · 仍相容的候选 {:?}", r.state, r.compatible);
                    if let Some([w, h]) = r.next_wh {
                        eprintln!("下一张 {w}×{h} · 用同一管线处理后追加内容高度");
                        for (height, rules) in r.predictions {
                            eprintln!("  {height} px → {}", rules.join(", "));
                        }
                    } else if r.compatible.is_empty() {
                        eprintln!("超出候选集，请复查边界、裁剪和实际缩放目标。");
                    } else {
                        eprintln!("只在这四个候选中相容。请用竖图复核，尚不能确定代码原因。");
                    }
                }
            }
            Self::Color {
                input,
                out,
                layout,
                tolerance,
                reference,
                json,
            } => {
                if let Some(p) = input {
                    let a = Array::open(&p, layout)?;
                    let r = color(&a, tolerance, reference.as_deref())?;
                    if json {
                        std::io::stdout().write_all(&storage::json(&r)?)?;
                    } else {
                        eprintln!(
                            "{} · 相容排列 {:?} · 12 块拟合，4 块留出复核",
                            r.state, r.compatible
                        );
                        for f in &r.fits {
                            eprintln!(
                                "{}  拟合最大差 {:.6e}  留出最大差 {:.6e}",
                                f.order, f.train_max, f.holdout_max
                            );
                            if r.compatible.contains(&f.order) {
                                eprintln!("  斜率 {:?}  截距 {:?}", f.slope, f.offset);
                            }
                        }
                        if let Some(v) = r.reference_compatible {
                            eprintln!("与声明参照相容 {v}");
                        }
                        eprintln!("仅描述有效变换，无法确定交换次数或归一化的实际实现。");
                    }
                } else if let Some(p) = out {
                    storage::save_file(
                        &p,
                        &images::encode([640, 640], |x, y| PATCHES[y / 160 * 4 + x / 160])?,
                    )?;
                    if json {
                        println!(r#"{{"source_wh":[640,640],"state":"need_measurement"}}"#);
                    } else {
                        eprintln!(
                            "用恒等几何处理 640×640 色卡。采集实际张量后运行 pixelaudit probe color --input observed.npy"
                        );
                    }
                }
            }
        }
        Ok(0)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn minimax() {
        assert_eq!(review(&[]).unwrap().next_wh, Some([1280, 721]));
        assert_eq!(review(&[360]).unwrap().next_wh, Some([1280, 719]));
        assert_eq!(review(&[361]).unwrap().next_wh, Some([1600, 901]));
        for (i, log) in [[360, 359], [360, 360], [361, 360], [361, 361]]
            .iter()
            .enumerate()
        {
            assert_eq!(review(log).unwrap().compatible, vec![RULES[i]]);
        }
        assert_eq!(review(&[360, 361]).unwrap().state, "out_of_set");
        assert!(review(&[360, 359, 360]).is_err());
    }
}
