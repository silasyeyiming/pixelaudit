//! Read-only presentation layer. Only explicitly requested local reports may
//! carry raw values. Official JSON is embedded byte-for-byte for export.
use crate::{
    compare::Observation,
    error::{Code, Result},
    format::Stage,
    format::{Channels, Dtype, Layout, STAGES, Sample, Trace, Wh},
    npy::Array,
    report::{self, Changes, Report},
    spatial::{Region, Spatial},
};
use base64::{Engine, engine::general_purpose::STANDARD};
use flate2::{Compression, write::ZlibEncoder};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, io::Write};

const STYLE: &str = include_str!("../web/report.css");
const SCRIPT: &str = include_str!("../web/report.js");
const PAGE: &str = include_str!("../web/report.html");
const MAX_PAIR: usize = 48 << 20;
const MAX_AXIS: usize = 96;

#[derive(Serialize)]
struct Pixels {
    dtype: Dtype,
    layout: Layout,
    wh: [usize; 2],
    channels: Option<[Channels; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    encoding: Option<&'static str>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    palette: Vec<u32>,
    data: String,
    #[serde(skip)]
    priority: u8,
}
impl Pixels {
    fn cost(&self) -> usize {
        self.data.len() + self.palette.len() * 12
    }
    fn encode(a: &Array, b: &Array, channels: Option<[Channels; 2]>, priority: u8) -> Self {
        let mut z = ZlibEncoder::new(Vec::new(), Compression::fast());
        let mut palette = Vec::new();
        let mut encoding = None;
        let filtered = if a.raw().len() < 4096 || a.dtype.extended() {
            None
        } else if a.dtype == Dtype::U8 {
            encoding = Some("delta8");
            Some([a.raw(), b.raw()].concat())
        } else {
            indexed(a, b).map(|(keys, packed)| {
                palette = keys;
                encoding = Some("indexed32");
                packed
            })
        };
        if let Some(mut bytes) = filtered {
            // Reversible byte differences across sides, then spatially on
            // the reference. Preserve every float bit, including -0.0.
            let half = bytes.len() / 2;
            let stride = if a.layout == Layout::Nchw { 1 } else { 3 };
            for i in 0..half {
                bytes[half + i] = bytes[half + i].wrapping_sub(bytes[i]);
            }
            for i in (stride..half).rev() {
                bytes[i] = bytes[i].wrapping_sub(bytes[i - stride]);
            }
            z.write_all(&bytes).expect("memory buffer");
        } else {
            z.write_all(a.raw()).expect("memory buffer");
            z.write_all(b.raw()).expect("memory buffer");
        }
        Self {
            dtype: a.dtype,
            layout: a.layout,
            wh: a.wh,
            channels,
            encoding,
            palette,
            data: STANDARD.encode(z.finish().expect("memory buffer")),
            priority,
        }
    }
}
fn indexed(a: &Array, b: &Array) -> Option<(Vec<u32>, Vec<u8>)> {
    let mut dict = std::collections::HashMap::with_capacity(256);
    let mut bytes = Vec::with_capacity(a.raw().len() / 2);
    for array in [a, b] {
        for &bits in array.raw().as_chunks::<4>().0 {
            let key = u32::from_le_bytes(bits);
            let i = dict.len();
            let index = match dict.entry(key) {
                std::collections::hash_map::Entry::Occupied(entry) => *entry.get(),
                std::collections::hash_map::Entry::Vacant(entry) => {
                    *entry.insert(u8::try_from(i).ok()?)
                }
            };
            bytes.push(index);
        }
    }
    let mut keys: Vec<_> = dict.keys().copied().collect();
    keys.sort_unstable();
    let mut map = [0u8; 256];
    for (i, key) in keys.iter().enumerate() {
        map[dict[key] as usize] = i as u8;
    }
    for x in &mut bytes {
        *x = map[*x as usize];
    }
    Some((keys, bytes))
}

#[derive(Serialize)]
struct Axis {
    len: usize,
    index: usize,
    max: f64,
    bars: Vec<u8>,
}
impl Axis {
    fn new(values: &[f64]) -> Self {
        let len = values.len();
        let index = (1..len).fold(0, |a, b| if values[b] > values[a] { b } else { a });
        let max = values[index];
        let size = len.min(MAX_AXIS);
        let mut bars = vec![0u8; size];
        if max > 0. {
            for (i, &v) in values.iter().enumerate() {
                let j = i * size / len;
                bars[j] = bars[j].max((v / max * 255.).ceil() as u8);
            }
        }
        Self {
            len,
            index,
            max,
            bars,
        }
    }
}
#[derive(Serialize)]
struct Summary {
    p999_abs: f64,
    row: Axis,
    column: Axis,
    region_count: usize,
    regions: Vec<Region>,
}
impl Summary {
    fn new(s: &Spatial) -> Self {
        Self {
            p999_abs: s.p999_abs,
            row: Axis::new(&s.row_mae),
            column: Axis::new(&s.column_mae),
            region_count: s.region_count,
            regions: s.regions.clone(),
        }
    }
}
#[derive(Serialize)]
struct Reading {
    at: [usize; 3],
    reference: [f64; 3],
    candidate: [f64; 3],
}
#[derive(Serialize)]
struct Position {
    first: Option<[usize; 3]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    spatial: Option<Summary>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pixels: Option<Pixels>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    points: Vec<Reading>,
}
struct Pair<'a> {
    a: &'a Array,
    b: &'a Array,
    channels: Option<[Channels; 2]>,
    first: Option<[usize; 3]>,
    peak: Option<[usize; 3]>,
    spatial: &'a Spatial,
}
impl Pair<'_> {
    fn points(&self) -> Vec<Reading> {
        let mut points = vec![];
        for at in self
            .first
            .into_iter()
            .chain(self.peak)
            .chain(self.spatial.regions.iter().map(|r| r.max_at_xyc))
        {
            // The first, maximum and region-maximum errors may occur in
            // different channels of a single pixel under relative tolerance.
            if points.iter().any(|v: &Reading| v.at == at) {
                continue;
            }
            let p = at[1] * self.a.wh[0] + at[0];
            points.push(Reading {
                at,
                reference: std::array::from_fn(|c| self.a.value(p, c)),
                candidate: std::array::from_fn(|c| self.b.value(p, c)),
            });
        }
        points
    }
}
// Supplemental declarations for the human reader. Keep filenames and full
// source hashes out of this view, even in explicitly enabled pixel previews.
#[derive(Serialize)]
struct Declaration {
    dtype: Dtype,
    layout: Layout,
    channels: Channels,
}
#[derive(Serialize)]
struct Context {
    wh: Wh,
    #[serde(skip_serializing_if = "Option::is_none")]
    source_prefixes: Option<[Option<String>; 3]>,
    declared: BTreeMap<&'static str, [Option<Declaration>; 2]>,
}
impl Context {
    fn new(sample: &Sample, records: [Option<&Trace>; 2]) -> Self {
        let mismatch = records
            .iter()
            .flatten()
            .any(|r| r.source_sha256 != sample.source_sha256);
        let source_prefixes = mismatch.then(|| {
            let [left, right] = records.map(|r| {
                r.filter(|t| crate::format::valid_hash(&t.source_sha256))
                    .map(|t| t.source_sha256[..12].to_owned())
            });
            [Some(sample.source_sha256[..12].to_owned()), left, right]
        });
        let declared = STAGES
            .into_iter()
            .map(|s| {
                let sides = records.map(|t| {
                    t?.stages.get(s).map(|m| Declaration {
                        dtype: m.dtype,
                        layout: m.layout,
                        channels: m.channels,
                    })
                });
                (s.name(), sides)
            })
            .collect();
        Self {
            wh: sample.wh,
            source_prefixes,
            declared,
        }
    }
}
#[derive(Serialize)]
pub struct Preview {
    local: bool,
    pub focus: Option<String>,
    omitted: usize,
    budget: usize,
    used: usize,
    #[serde(skip)]
    batch: bool,
    context: BTreeMap<String, Context>,
    items: BTreeMap<String, Position>,
}
impl Preview {
    pub fn new(local: bool) -> Self {
        Self {
            local,
            focus: None,
            omitted: 0,
            budget: 4 << 20,
            used: 0,
            batch: false,
            context: BTreeMap::new(),
            items: BTreeMap::new(),
        }
    }
    pub fn budget(&mut self, mib: Option<u8>) -> Result<()> {
        if mib.is_some() && !self.local {
            return Err(Code::Schema
                .err("--preview-budget-mib 需要 --preview local")
                .at(crate::error::Failure::Argument));
        }
        self.budget = usize::from(mib.unwrap_or(if self.focus.is_some() { 12 } else { 4 })) << 20;
        Ok(())
    }
    pub fn observe(&mut self, o: Observation<'_>) {
        match o {
            Observation::Finished(_) | Observation::Audit { .. } | Observation::Extra { .. } => {}
            Observation::Begin {
                sample,
                records,
                total,
                ..
            } => {
                self.batch = total > 1;
                self.context
                    .insert(sample.id.clone(), Context::new(sample, records));
            }
            Observation::Values {
                id,
                stage,
                left,
                right,
                channels,
                first,
                peak,
                spatial,
                anomaly,
                ..
            } => {
                let pair = Pair {
                    a: left,
                    b: right,
                    channels: Some(channels),
                    first,
                    peak,
                    spatial,
                };
                self.add(id, stage, pair, anomaly);
            }
        }
    }
    pub fn quick(&mut self, a: &Array, b: &Array, q: &crate::quick::Quick) {
        if let (Some(m), Some(spatial)) = (&q.result.metrics, &q.analysis) {
            self.add(
                "array",
                Stage::ModelInput,
                Pair {
                    a,
                    b,
                    channels: None,
                    first: q.first_at_xyc,
                    peak: m.max_at_xyc,
                    spatial,
                },
                !q.result.codes.is_empty(),
            );
        }
    }
    // Charge the encoded payload, not source bytes. Never evict an error
    // for a passing pair. At equal priority favor covering more samples.
    fn reserve(&mut self, pixels: Pixels) -> Option<Pixels> {
        let cost = pixels.cost();
        if cost > self.budget {
            return None;
        }
        if self.used + cost > self.budget {
            let mut evict: Vec<_> = self
                .items
                .iter()
                .filter_map(|(k, v)| {
                    let p = v.pixels.as_ref()?;
                    (p.priority < pixels.priority
                        || (p.priority == pixels.priority && p.cost() > cost))
                        .then(|| (p.priority, std::cmp::Reverse(p.cost()), k.clone()))
                })
                .collect();
            evict.sort_unstable();
            if evict.iter().map(|(_, c, _)| c.0).sum::<usize>() < self.used + cost - self.budget {
                return None;
            }
            for (_, c, key) in evict {
                self.items.get_mut(&key).unwrap().pixels = None;
                self.used -= c.0;
                self.omitted += 1;
                if self.used + cost <= self.budget {
                    break;
                }
            }
        }
        self.used += cost;
        Some(pixels)
    }
    fn add(&mut self, id: &str, stage: Stage, pair: Pair<'_>, anomaly: bool) {
        let requested = self.local && self.focus.as_ref().is_none_or(|s| s == id);
        let mut pixels = None;
        let mut points = vec![];
        if requested {
            if anomaly {
                points = pair.points();
                if points.is_empty() {
                    points.push(Reading {
                        at: [0, 0, 0],
                        reference: std::array::from_fn(|c| pair.a.value(0, c)),
                        candidate: std::array::from_fn(|c| pair.b.value(0, c)),
                    });
                }
            }
            let model = stage == Stage::ModelInput;
            let priority = u8::from(model) + 2 * u8::from(anomaly);
            let interesting = anomaly
                || !self.batch
                || self.focus.is_some()
                || (model && self.context.len() == 1);
            if interesting && pair.a.raw().len() + pair.b.raw().len() <= MAX_PAIR {
                pixels = self.reserve(Pixels::encode(pair.a, pair.b, pair.channels, priority));
            }
            self.omitted += usize::from(pixels.is_none());
        }
        if pair.peak.is_some() || pixels.is_some() || !points.is_empty() {
            self.items.insert(
                format!("{}/{}", id, stage.name()),
                Position {
                    first: pair.first,
                    spatial: pair.peak.map(|_| Summary::new(pair.spatial)),
                    pixels,
                    points,
                },
            );
        }
    }
}
#[derive(Serialize)]
#[serde(rename_all = "snake_case")]
enum Document {
    Raw(String),
    RawZlib(String),
}
impl Document {
    fn new(bytes: &[u8]) -> Self {
        // Keep short reports directly inspectable and preserve the exact
        // pretty-printed bytes for offline export, even for large batches.
        if bytes.len() >= 16 * 1024 {
            let mut z = ZlibEncoder::new(Vec::new(), Compression::fast());
            z.write_all(bytes).expect("memory buffer");
            let data = STANDARD.encode(z.finish().expect("memory buffer"));
            if data.len() < bytes.len() {
                return Self::RawZlib(data);
            }
        }
        Self::Raw(String::from_utf8_lossy(bytes).into_owned())
    }
}
// Compress the two potentially large projections independently. Small
// reports stay directly readable and all official export bytes stay intact.
#[derive(Serialize)]
#[serde(untagged)]
enum Details {
    Plain {
        handoffs: Vec<serde_json::Value>,
        #[serde(skip_serializing_if = "Option::is_none")]
        explain: Option<serde_json::Value>,
    },
    Packed {
        handoffs_zlib: String,
        #[serde(skip_serializing_if = "Option::is_none")]
        explain_zlib: Option<String>,
    },
}

impl Details {
    fn pack(value: &impl Serialize) -> Result<String> {
        let mut z = std::io::BufWriter::with_capacity(
            65536,
            ZlibEncoder::new(Vec::new(), Compression::fast()),
        );
        serde_json::to_writer(&mut z, value).map_err(|_| Code::Schema.err("无法编码交接详情"))?;
        let data = z.into_inner().map_err(|e| e.into_error())?.finish()?;
        Ok(STANDARD.encode(data))
    }

    fn new(handoffs: Vec<serde_json::Value>, explain: Option<serde_json::Value>) -> Result<Self> {
        Ok(if handoffs.len() >= 64 {
            Self::Packed {
                handoffs_zlib: Self::pack(&handoffs)?,
                explain_zlib: explain.as_ref().map(Self::pack).transpose()?,
            }
        } else {
            Self::Plain { handoffs, explain }
        })
    }
}

#[derive(Serialize)]
pub struct View {
    #[serde(skip)]
    opening: crate::first_use::Opening,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub live: bool,
    pub job: Option<crate::capture::Job>,
    #[serde(flatten)]
    details: Details,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub explain_raw: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    review_raw: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    review_zlib: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    answer2_zlib: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    answer3_zlib: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    groups_zlib: Option<String>,
    agent: serde_json::Value,
    case_steps: Vec<&'static str>,
    #[serde(flatten)]
    document: Document,
    pub changes: Option<Changes>,
    pub preview: Preview,
    pub environment: Vec<String>,
}
impl View {
    pub fn groups(&mut self, value: &serde_json::Value) -> Result<()> {
        self.groups_zlib = Some(Details::pack(value)?);
        Ok(())
    }
    pub fn answer3(&mut self, value: &serde_json::Value) -> Result<()> {
        self.answer3_zlib = Some(Details::pack(value)?);
        Ok(())
    }
    pub fn answer2(&mut self, value: &serde_json::Value) -> Result<()> {
        self.answer2_zlib = Some(Details::pack(value)?);
        Ok(())
    }
    pub fn review(&mut self, raw: &[u8], count: usize) -> Result<()> {
        if count >= 64 {
            let mut z = ZlibEncoder::new(Vec::new(), Compression::fast());
            z.write_all(raw)?;
            self.review_zlib = Some(STANDARD.encode(z.finish()?));
        } else {
            self.review_raw = Some(
                std::str::from_utf8(raw)
                    .map_err(|_| Code::Schema.err("交接索引编码错误"))?
                    .into(),
            );
        }
        Ok(())
    }
    pub fn project(
        r: &Report,
        bytes: &[u8],
        changes: Option<Changes>,
        preview: Preview,
        agent: serde_json::Value,
        handoffs: Vec<serde_json::Value>,
        explain: Option<serde_json::Value>,
    ) -> Result<Self> {
        Ok(Self {
            opening: crate::first_use::Opening::batch(r, preview.focus.as_deref()),
            agent,
            details: Details::new(handoffs, explain)?,
            case_steps: r
                .cases
                .iter()
                .map(|c| crate::agent::case_step(c, r.mode))
                .collect(),
            job: None,
            live: false,
            review_raw: None,
            review_zlib: None,
            answer2_zlib: None,
            answer3_zlib: None,
            groups_zlib: None,
            explain_raw: None,
            document: Document::new(bytes),
            changes,
            preview,
            environment: report::environment(&r.ref_producer, &r.cand_producer),
        })
    }
    pub fn quick(
        q: &crate::quick::Quick,
        bytes: &[u8],
        preview: Preview,
        agent: serde_json::Value,
        trial: Option<&crate::diagnostics::QuickTrial>,
        guided: bool,
    ) -> Self {
        Self {
            opening: crate::first_use::Opening::quick(q),
            agent,
            case_steps: vec![],
            details: Details::Plain {
                handoffs: trial
                    .filter(|_| guided)
                    .map(|t| vec![t.patch.clone()])
                    .unwrap_or_default(),
                explain: trial.map(|t| t.document.clone()),
            },
            job: None,
            live: false,
            review_raw: None,
            review_zlib: None,
            answer2_zlib: None,
            answer3_zlib: None,
            groups_zlib: None,
            explain_raw: trial.map(|t| t.raw.clone()),
            document: Document::new(bytes),
            changes: None,
            preview,
            environment: vec![],
        }
    }
}
fn escape_data(raw: &str) -> String {
    raw.replace('&', "\\u0026")
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029")
}
pub fn render(views: &[View]) -> Result<String> {
    let raw = serde_json::to_string(views).map_err(|_| Code::Schema.err("无法生成离线报告"))?;
    // Keep line boundaries for JavaScript ASI and // comments.
    let compact = |code: &str| {
        code.lines()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()
            .join("\n")
    };
    // Read, validate and present projections independently. The result is
    // still one offline document with a single CSP-bound executable script.
    let source = SCRIPT
        .replace("// @language", include_str!("../web/report.language.js"))
        .replace("// @inputs", include_str!("../web/report.inputs.js"))
        .replace("// @archive", include_str!("../web/report.archive.js"))
        .replace("// @glance", include_str!("../web/report.glance.js"));
    let script = compact(&source);
    let hash = STANDARD.encode(Sha256::digest(script.as_bytes()));
    // The data replacement must be last, so input cannot become template syntax.
    let fallback = views
        .first()
        .map(|v| v.opening.fallback())
        .unwrap_or_default();
    Ok(PAGE
        .replace(
            "%%LANG%%",
            if crate::first_use::english() {
                "en"
            } else {
                "zh-CN"
            },
        )
        .replace("%%FALLBACK%%", &fallback)
        .replace("%%HASH%%", &hash)
        .replace("%%STYLE%%", &compact(STYLE))
        .replace("%%SCRIPT%%", &script)
        .replace("%%PAYLOAD%%", &escape_data(&raw)))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn b25_script_context_and_roundtrip() {
        let hostile = "</script><script>alert('\"&')</script>\u{2028}";
        let data = escape_data(&serde_json::to_string(hostile).unwrap());
        assert!(!data.contains(['<', '>', '&']));
        assert_eq!(serde_json::from_str::<String>(&data).unwrap(), hostile);
    }
}
