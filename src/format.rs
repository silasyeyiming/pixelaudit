use crate::error::{Code, Result, require};
use serde::{Deserialize, Deserializer, Serialize};
use std::collections::BTreeSet;

pub const ENGINE: &str = env!("CARGO_PKG_VERSION");
pub const EDGE: usize = 8192;
pub const MAX_ARRAY: usize = 256 * 1024 * 1024;
pub const MAX_TOTAL: u64 = 16 * 1024 * 1024 * 1024;
pub const MAX_JSON: usize = 8 * 1024 * 1024;
pub type Wh = [usize; 2];

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Synthetic,
    Captured,
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    Full,
    Input,
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "snake_case")]
pub enum Stage {
    Decoded,
    Resized,
    Letterbox,
    ModelInput,
}
pub const STAGES: [Stage; 4] = [
    Stage::Decoded,
    Stage::Resized,
    Stage::Letterbox,
    Stage::ModelInput,
];
impl Stage {
    pub fn name(self) -> &'static str {
        match self {
            Self::Decoded => "decoded",
            Self::Resized => "resized",
            Self::Letterbox => "letterbox",
            Self::ModelInput => "model_input",
        }
    }
    pub fn active(self, mode: Mode) -> bool {
        mode == Mode::Full || self == Self::ModelInput
    }
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Suite {
    pub schema: u8,
    pub suite_id: String,
    pub kind: Kind,
    pub cases: Vec<Sample>,
}
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Sample {
    pub id: String,
    pub source_sha256: String,
    pub wh: Wh,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub jpeg: Option<Jpeg>,
}
impl Sample {
    pub fn original_name(&self) -> String {
        format!(
            "{}.{}",
            self.id,
            if self.jpeg.is_some() { "jpg" } else { "png" }
        )
    }
    pub fn input_name(&self) -> &'static str {
        if self.jpeg.is_some() {
            "source.jpg"
        } else {
            "source.png"
        }
    }
}

#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(deny_unknown_fields)]
pub struct Jpeg {
    pub coding: JpegCoding,
    pub encoded_wh: Wh,
    #[serde(deserialize_with = "Option::deserialize")]
    pub exif_orientation: Option<u8>,
}
impl Jpeg {
    pub fn valid(self) -> bool {
        valid_wh(self.encoded_wh) && self.exif_orientation.is_none_or(|v| (1..=8).contains(&v))
    }
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "lowercase")]
pub enum JpegCoding {
    Baseline,
    Progressive,
}

#[derive(Debug, Deserialize, Serialize, PartialEq, Clone)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    pub schema: u8,
    pub policy_id: String,
    pub mode: Mode,
    pub target_wh: Wh,
    pub atol: f64,
    pub rtol: f64,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub model_input: Option<ModelInput>,
}

/// Explicit physical input contract. Do not learn these rules from either run.
#[derive(Debug, Deserialize, Serialize, PartialEq, Clone, Copy)]
#[serde(deny_unknown_fields)]
pub struct ModelInput {
    pub dtype: Dtype,
    pub layout: Layout,
    pub channels: Channels,
    pub value_range: [f64; 2],
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub quantization: Option<Quantization>,
}
impl ModelInput {
    pub const LEGACY: Self = Self {
        dtype: Dtype::F32,
        layout: Layout::Nchw,
        channels: Channels::Rgb,
        value_range: [0., 1.],
        quantization: None,
    };

    fn valid(self) -> bool {
        let [lo, hi] = self.value_range;
        let valid_type = match self.dtype {
            Dtype::F32 | Dtype::F16 => self.quantization.is_none(),
            Dtype::I8 => {
                lo >= -128.
                    && hi <= 127.
                    && lo.fract() == 0.
                    && hi.fract() == 0.
                    && self.quantization.is_none_or(Quantization::valid)
            }
            Dtype::U8 => false,
        };
        valid_type
            && matches!(self.layout, Layout::Nchw | Layout::Nhwc)
            && self.channels == Channels::Rgb
            && lo.is_finite()
            && hi.is_finite()
            && lo < hi
    }

    // Bound only what can be represented in the input. The actual policy
    // endpoints remain f64 and are checked before any admission decision.
    pub fn max_magnitude(self) -> f64 {
        let [lo, hi] = self.value_range;
        lo.abs().max(hi.abs()).min(self.dtype.max_magnitude())
    }

    pub fn max_span(self) -> f64 {
        let [lo, hi] = self.value_range;
        (hi - lo).min(2. * self.dtype.max_magnitude())
    }
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Run {
    pub schema: u8,
    pub run_id: String,
    pub suite_sha256: String,
    pub producer: Producer,
    pub cases: Vec<Trace>,
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Clone)]
#[serde(deny_unknown_fields)]
pub struct Producer {
    pub name: String,
    pub version: String,
    pub kind: Kind,
    pub platform: String,
    pub entry: String,
    pub model_family: String,
    pub libraries: Vec<String>,
    pub settings: Vec<String>,
}
pub(crate) fn present<'de, T: Deserialize<'de>, D: Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Trace {
    pub id: String,
    pub source_sha256: String,
    pub stages: Files,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub geometry: Option<Geometry>,
}
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Files {
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub decoded: Option<Meta>,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub resized: Option<Meta>,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub letterbox: Option<Meta>,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub model_input: Option<Meta>,
}
impl Files {
    pub fn get(&self, s: Stage) -> Option<&Meta> {
        match s {
            Stage::Decoded => &self.decoded,
            Stage::Resized => &self.resized,
            Stage::Letterbox => &self.letterbox,
            Stage::ModelInput => &self.model_input,
        }
        .as_ref()
    }
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "lowercase")]
pub enum Evidence {
    Observed,
    Derived,
    Synthetic,
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
#[serde(deny_unknown_fields)]
pub struct Geometry {
    pub resized_wh: Wh,
    pub pad_ltrb: [usize; 4],
    pub evidence: Evidence,
}
impl Geometry {
    pub fn agrees_with(&self, resized: Option<Wh>, canvas: Option<Wh>) -> bool {
        resized.is_none_or(|wh| wh == self.resized_wh)
            && canvas.is_none_or(|wh| wh == self.canvas())
    }
    pub fn canvas(&self) -> Wh {
        let [w, h] = self.resized_wh;
        let [l, t, r, b] = self.pad_ltrb;
        [w + l + r, h + t + b]
    }
    pub fn valid(&self) -> bool {
        valid_wh(self.resized_wh) && self.pad_ltrb.iter().all(|&n| n <= EDGE)
    }
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy)]
pub enum Dtype {
    #[serde(rename = "|u1")]
    U8,
    #[serde(rename = "<f4")]
    F32,
    #[serde(rename = "<f2")]
    F16,
    #[serde(rename = "|i1")]
    I8,
}
impl Dtype {
    pub fn is_float(self) -> bool {
        matches!(self, Self::F32 | Self::F16)
    }
    pub fn extended(self) -> bool {
        matches!(self, Self::F16 | Self::I8)
    }
    pub fn admits_peak(self, x: f64) -> bool {
        match self {
            Self::U8 | Self::I8 => x <= 255. && x.fract() == 0.,
            // A difference of finite binary16 values is an integer multiple
            // of its smallest positive subnormal. The difference fits f64.
            Self::F16 => x <= 131_008. && (x * 16_777_216.).fract() == 0.,
            Self::F32 => x <= 2. * f64::from(f32::MAX),
        }
    }

    pub fn max_magnitude(self) -> f64 {
        match self {
            Self::U8 => 255.,
            Self::I8 => 128.,
            Self::F16 => 65504.,
            Self::F32 => f64::from(f32::MAX),
        }
    }

    pub fn size(self) -> usize {
        match self {
            Self::U8 | Self::I8 => 1,
            Self::F16 => 2,
            Self::F32 => 4,
        }
    }
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy, clap::ValueEnum)]
#[serde(rename_all = "UPPERCASE")]
pub enum Layout {
    Hwc,
    Nchw,
    Nhwc,
}
#[derive(Debug, Deserialize, Serialize, PartialEq, Eq, Clone, Copy, clap::ValueEnum)]
#[serde(rename_all = "UPPERCASE")]
pub enum Channels {
    Bgr,
    Rgb,
}
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Meta {
    pub file: String,
    pub sha256: String,
    pub shape: Vec<usize>,
    pub dtype: Dtype,
    pub layout: Layout,
    pub channels: Channels,
    #[serde(
        default,
        deserialize_with = "present",
        skip_serializing_if = "Option::is_none"
    )]
    pub quantization: Option<Quantization>,
}

#[derive(Debug, Deserialize, Serialize, PartialEq, Clone, Copy)]
#[serde(deny_unknown_fields)]
pub struct Quantization {
    pub scale: f64,
    pub zero_point: i8,
}
impl Quantization {
    pub fn valid(self) -> bool {
        self.scale.is_finite() && self.scale > 0.
    }
}

impl Layout {
    pub fn wh(self, shape: &[usize]) -> Option<Wh> {
        match (self, shape) {
            (Self::Hwc, [h, w, 3]) | (Self::Nchw, [1, 3, h, w]) | (Self::Nhwc, [1, h, w, 3]) => {
                Some([*w, *h])
            }
            _ => None,
        }
    }
}
impl Meta {
    pub fn wh(&self) -> Option<Wh> {
        self.layout.wh(&self.shape)
    }
    pub fn valid_quantization(&self, stage: Stage) -> bool {
        self.quantization
            .is_none_or(|q| stage == Stage::ModelInput && self.dtype == Dtype::I8 && q.valid())
    }

    pub fn quantization_issue(&self, stage: Stage, policy: &Policy) -> Option<Code> {
        if stage != Stage::ModelInput {
            return None;
        }
        let expected = policy.input().quantization;
        if expected == self.quantization {
            None
        } else if self.quantization.is_none() {
            Some(Code::Missing)
        } else {
            Some(Code::Abi)
        }
    }

    pub fn abi(&self, stage: Stage, policy: &Policy) -> bool {
        (self.dtype, self.layout, self.channels) == policy.abi(stage)
    }
}
pub fn valid_wh([w, h]: Wh) -> bool {
    (1..=EDGE).contains(&w) && (1..=EDGE).contains(&h)
}
pub fn token(s: &str, max: usize) -> bool {
    s.len() <= max
        && s.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric)
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
}
pub fn valid_hash(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}
pub fn check_count(n: usize) -> Result<()> {
    require(n != 0, Code::CaseSet, "样本集合为空")?;
    require(n <= 1000, Code::Limit, "单套最多 1000 张，请拆分套件")
}
impl Suite {
    pub fn validate(&self) -> Result<()> {
        check_count(self.cases.len())?;
        require(
            self.schema
                == (if self.cases.iter().any(|s| s.jpeg.is_some()) {
                    2
                } else {
                    1
                })
                && token(&self.suite_id, 64),
            Code::Schema,
            "suite.schema / suite_id",
        )?;
        let mut ids = BTreeSet::new();
        for sample in &self.cases {
            require(
                token(&sample.id, 64)
                    && valid_hash(&sample.source_sha256)
                    && valid_wh(sample.wh)
                    && sample
                        .jpeg
                        .is_none_or(|v| v.valid() && v.encoded_wh == sample.wh),
                Code::Schema,
                "suite.cases 记录无效",
            )?;
            require(ids.insert(&sample.id), Code::CaseSet, "suite 中存在重复 ID")?;
        }
        Ok(())
    }
}
const NPY_HEADER: u64 = 128; // Current NumPy and C++ v1 writers.

#[derive(Serialize)]
pub struct Capacity {
    cases: usize,
    pub(crate) target_wh: Wh,
    pub(crate) npy_header_bytes: u64,
    pub(crate) input_file_bytes: u64,
    pub(crate) input_per_side: u64,
    pub(crate) full_required_per_side: u64,
    pub(crate) full_with_canvas_sized_resize_per_side: u64,
    per_side_limit: u64,
    per_file_limit: usize,
}

fn file_size([w, h]: Wh, bytes_per_pixel: u64, header: u64) -> u64 {
    header + w as u64 * h as u64 * bytes_per_pixel
}

impl Capacity {
    // init can reject an impossible target before opening any PNGs. The final
    // check below also applies to external policies and their validated suite.
    pub fn input_file(target: Wh) -> Result<u64> {
        Self::input_with_header(target, NPY_HEADER, Dtype::F32)
    }

    fn input_with_header(target: Wh, header: u64, dtype: Dtype) -> Result<u64> {
        require(valid_wh(target), Code::Limit, "目标宽高应为 1 到 8192")?;
        let bytes = file_size(target, (3 * dtype.size()) as u64, header);
        require(
            bytes <= MAX_ARRAY as u64,
            Code::Limit,
            &format!("目标输入每张需 {bytes} 字节，超过单文件 256 MiB，请减小目标宽高"),
        )?;
        Ok(bytes)
    }

    pub fn input_total(input_file_bytes: u64, count: usize) -> Result<u64> {
        let bytes = input_file_bytes * count as u64;
        require(
            bytes <= MAX_TOTAL,
            Code::Limit,
            &format!(
                "仅输入每端需 {bytes} 字节，超过 16 GiB，请拆分为每套最多 {} 张",
                MAX_TOTAL / input_file_bytes
            ),
        )?;
        Ok(bytes)
    }

    pub fn check(suite: &Suite, target_wh: Wh, mode: Mode) -> Result<Self> {
        Self::with_header(suite, target_wh, mode, NPY_HEADER, Dtype::F32)
    }

    fn with_header(
        suite: &Suite,
        target_wh: Wh,
        mode: Mode,
        header: u64,
        dtype: Dtype,
    ) -> Result<Self> {
        let cases = suite.cases.len();
        let input_file_bytes = Self::input_with_header(target_wh, header, dtype)?;
        let input_per_side = Self::input_total(input_file_bytes, cases)?;
        let canvas = file_size(target_wh, 3, header) * cases as u64;
        let decoded = suite
            .cases
            .iter()
            .map(|s| file_size(s.wh, 3, header))
            .sum::<u64>();
        let full_required_per_side = input_per_side + canvas + decoded;
        require(
            mode == Mode::Input || full_required_per_side <= MAX_TOTAL,
            Code::Limit,
            &format!(
                "完整模式必需快照每端需 {full_required_per_side} 字节，超过 16 GiB。请拆分套件或明确使用输入模式"
            ),
        )?;
        Ok(Self {
            cases,
            target_wh,
            npy_header_bytes: header,
            input_file_bytes,
            input_per_side,
            full_required_per_side,
            full_with_canvas_sized_resize_per_side: full_required_per_side + canvas,
            per_side_limit: MAX_TOTAL,
            per_file_limit: MAX_ARRAY,
        })
    }

    pub fn optional_resize_may_exceed_limit(&self) -> bool {
        self.full_with_canvas_sized_resize_per_side > MAX_TOTAL
    }
}

impl Policy {
    pub fn input(&self) -> ModelInput {
        self.model_input.unwrap_or(ModelInput::LEGACY)
    }

    pub fn abi(&self, stage: Stage) -> (Dtype, Layout, Channels) {
        if stage == Stage::ModelInput {
            let input = self.input();
            (input.dtype, input.layout, input.channels)
        } else {
            (Dtype::U8, Layout::Hwc, Channels::Bgr)
        }
    }

    pub fn range(&self, stage: Stage) -> Option<[f64; 2]> {
        (stage == Stage::ModelInput).then(|| self.input().value_range)
    }

    pub fn valid_rules(&self) -> bool {
        let supported = match (self.schema, self.model_input) {
            (1, None) => true,
            (2, Some(input)) => {
                input.valid() && (input.dtype != Dtype::I8 || self.atol == 0. && self.rtol == 0.)
            }
            _ => false,
        };
        supported
            && token(&self.policy_id, 64)
            && valid_wh(self.target_wh)
            && [self.atol, self.rtol]
                .into_iter()
                .all(|x| (0.0..=1.0).contains(&x))
    }

    pub fn validate(&self, suite: &Suite) -> Result<()> {
        require(
            self.valid_rules(),
            Code::Schema,
            "policy 的标识、目标尺寸、容差或 model_input 规则无效。schema 2 需要明确的模型输入声明与递增的有限值域",
        )?;
        Capacity::with_header(
            suite,
            self.target_wh,
            self.mode,
            NPY_HEADER,
            self.input().dtype,
        )?;
        Ok(())
    }

    // Protocol 1 also admits shorter, 16-byte-aligned NPY headers. The
    // alignment is only a lower bound used to rule out impossible tasks.
    // A borderline offline archive must prove the actual sizes on both sides.
    pub fn needs_capacity_proof(&self, suite: &Suite) -> Result<bool> {
        match self.validate(suite) {
            Err(e)
                if e.code == Code::Limit
                    && Capacity::with_header(
                        suite,
                        self.target_wh,
                        self.mode,
                        16,
                        self.input().dtype,
                    )
                    .is_ok() =>
            {
                Ok(true)
            }
            result => result.map(|()| false),
        }
    }
}
// Only public component labels and preprocessing options may enter a report.
const SETTINGS: &[&str] = &[
    "auto",
    "backend",
    "batch",
    "center",
    "channels",
    "color",
    "decode",
    "device",
    "dtype",
    "fill",
    "imgsz",
    "interpolation",
    "layout",
    "mean",
    "normalize",
    "pad",
    "padding",
    "rect",
    "resize",
    "rounding",
    "scale",
    "scale_fill",
    "scale_up",
    "scaleup",
    "std",
    "stride",
    "swap_rb",
    "target",
    "target_wh",
    "value_range",
];
impl Producer {
    pub fn validate(&self, kind: Kind) -> Result<()> {
        require(
            self.kind == kind,
            Code::Schema,
            "producer.kind 与套件不一致",
        )?;
        for (key, v) in [
            ("name", &self.name),
            ("version", &self.version),
            ("platform", &self.platform),
            ("entry", &self.entry),
            ("model_family", &self.model_family),
        ] {
            require(
                token(v, 64),
                Code::Schema,
                &format!("producer.{key} 只能使用公开别名"),
            )?;
        }
        for (label, entries) in [("libraries", &self.libraries), ("settings", &self.settings)] {
            require(
                (1..=64).contains(&entries.len()),
                Code::Schema,
                "producer 配置不能为空或超过 64 项",
            )?;
            let mut seen = BTreeSet::new();
            let mut last = "";
            for item in entries {
                let (k, v) = match item.split_once('=') {
                    Some(pair) => pair,
                    None if kind == Kind::Synthetic && label == "libraries" => {
                        (item.as_str(), "synthetic")
                    }
                    None => {
                        return Err(Code::Schema.err(format!("producer.{label} 必须为 key=value")));
                    }
                };
                let public = v.len() <= 80
                    && !v.is_empty()
                    && v.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"._-,+".contains(&b));
                require(
                    token(k, 64)
                        && public
                        && (label != "settings" || SETTINGS.contains(&k))
                        && seen.insert(k)
                        && (kind == Kind::Synthetic || last < k),
                    Code::Schema,
                    &format!("producer.{label} 含非公开、重复或未排序的字段"),
                )?;
                last = k;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compact_archives_require_proof_only_at_the_boundary() {
        let suite = Suite {
            schema: 1,
            suite_id: "compact".into(),
            kind: Kind::Captured,
            cases: vec![Sample {
                id: "a".into(),
                source_sha256: "b".repeat(64),
                wh: [15, 1],
                jpeg: None,
            }],
        };
        let mut p = Policy {
            schema: 1,
            policy_id: "strict-input".into(),
            model_input: None,
            target_wh: [7711, 2901],
            mode: Mode::Input,
            atol: 1e-6,
            rtol: 0.,
        };
        // No 256 MiB allocation needed to exercise the two protocol-1 sizes.
        let compact = Capacity::with_header(&suite, p.target_wh, p.mode, 112, Dtype::F32).unwrap();
        assert_eq!(compact.input_file_bytes, MAX_ARRAY as u64 - 12);
        assert_eq!(p.validate(&suite).unwrap_err().code, Code::Limit);
        assert!(p.needs_capacity_proof(&suite).unwrap());
        p.target_wh = [7710, 2901];
        assert!(!p.needs_capacity_proof(&suite).unwrap());
        p.target_wh = [7712, 2901];
        assert_eq!(
            p.needs_capacity_proof(&suite).unwrap_err().code,
            Code::Limit
        );
    }
}
