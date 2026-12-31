//! A small non-evaluating parser for the NPY 1.0 subset in protocol 1.
use crate::{
    error::{Code, Failure, Result, require},
    format::{Dtype, EDGE, Layout, MAX_ARRAY, Meta, Wh},
    storage,
};
use sha2::{Digest, Sha256};
use std::{fs::File, io::Read, path::Path};

struct Header {
    prefix: Vec<u8>,
    shape: Vec<usize>,
    dtype: Dtype,
    len: usize,
}

fn inspect(file: File) -> Result<(File, Header)> {
    let (file, prefix, len) = header(file)?;
    let (dtype, shape) = parse_header(&prefix[10..])?;
    require(
        prefix.len() + byte_count(&shape, dtype)? == len,
        Code::Schema,
        "NPY 数据长度与头不符，禁止截断或尾随内容",
    )?;
    Ok((
        file,
        Header {
            prefix,
            shape,
            dtype,
            len,
        },
    ))
}

pub(crate) fn candidates(shape: &[usize]) -> impl Iterator<Item = Layout> {
    [Layout::Hwc, Layout::Nchw, Layout::Nhwc]
        .into_iter()
        .filter(|l| l.wh(shape).is_some())
}

pub struct Preview {
    pub choices: Vec<Layout>,
    pub dtype: Dtype,
    pub digest: String,
    pub shape: Vec<usize>,
}

/// Bind the preview to the same header and byte stream. Bound the read
/// even if an input grows concurrently. The actual diff checks its own bytes.
pub fn layouts(path: &Path) -> Result<Preview> {
    let (file, header) = inspect(storage::open_file(path)?)?;
    let choices: Vec<_> = candidates(&header.shape).collect();
    require(
        !choices.is_empty(),
        Code::Schema,
        "仅支持单图三通道 HWC / NCHW / NHWC",
    )?;
    let mut hash = Sha256::new();
    hash.update(&header.prefix);
    let expected = (header.len - header.prefix.len()) as u64;
    let n = std::io::copy(&mut file.take(expected + 1), &mut hash)?;
    require(n == expected, Code::Schema, "预览中数组长度改变")?;
    Ok(Preview {
        choices,
        dtype: header.dtype,
        digest: format!("{:x}", hash.finalize()),
        shape: header.shape,
    })
}

/// Widen IEEE binary16 once, with no flush-to-zero or intermediate rounding.
/// All finite 16-bit codes are exactly representable in f32 and f64.
#[inline]
pub(crate) fn binary16(raw: [u8; 2]) -> f64 {
    let bits = u32::from(u16::from_le_bytes(raw));
    let sign = (bits & 0x8000) << 16;
    let fraction = bits & 0x03ff;
    let exponent = (bits >> 10) & 31;
    let word = match exponent {
        0 => {
            let unit = 1.0 / 16_777_216.0;
            return f64::from(fraction) * if sign != 0 { -unit } else { unit };
        }
        31 => 0x7f80_0000,
        value => (value + 112) << 23,
    };
    f64::from(f32::from_bits(sign | word | (fraction << 13)))
}

#[derive(Debug, Clone)]
pub struct Array {
    pub shape: Vec<usize>,
    pub dtype: Dtype,
    pub layout: Layout,
    pub wh: Wh,
    bytes: std::sync::Arc<Vec<u8>>,
    start: usize,
}
impl Array {
    pub fn file_bytes(&self) -> &[u8] {
        &self.bytes
    }
    pub fn raw(&self) -> &[u8] {
        &self.bytes[self.start..]
    }
    pub fn value(&self, p: usize, c: usize) -> f64 {
        let i = if self.layout == Layout::Nchw {
            c * self.wh[0] * self.wh[1] + p
        } else {
            3 * p + c
        };
        let buf = self.raw();
        match self.dtype {
            Dtype::U8 => buf[i] as f64,
            Dtype::I8 => f64::from(buf[i] as i8),
            Dtype::F16 => binary16([buf[i * 2], buf[i * 2 + 1]]),
            Dtype::F32 => f32::from_le_bytes(buf[i * 4..i * 4 + 4].try_into().unwrap()) as f64,
        }
    }
    pub fn hash(&self) -> String {
        storage::sha(&self.bytes)
    }
    pub fn read(file: File, meta: Option<&Meta>, layout: Option<Layout>) -> Result<Self> {
        let (
            mut file,
            Header {
                prefix: header,
                shape,
                dtype,
                len,
            },
        ) = inspect(file)?;
        if let Some(m) = meta {
            require(
                m.shape == shape && m.dtype == dtype,
                Code::Schema,
                "run.json 与 NPY 头不一致",
            )?;
        }
        let layout = match layout.or(meta.map(|m| m.layout)) {
            Some(l) => l,
            None => {
                let mut allowed = candidates(&shape);
                let first = allowed.next().ok_or_else(|| {
                    Code::Schema
                        .err("仅支持单图三通道 HWC / NCHW / NHWC")
                        .because(crate::error::Cause::UnsupportedLayout)
                })?;
                require(
                    allowed.next().is_none(),
                    Code::Schema,
                    "形状无法唯一确定通道轴，请指定 --layout 或两侧布局",
                )
                .map_err(|e| e.at(Failure::LayoutAmbiguous))?;
                first
            }
        };
        let wh = layout.wh(&shape).ok_or_else(|| {
            Code::Schema
                .err("布局与形状不符，仅支持单图三通道")
                .at(Failure::LayoutConflict)
        })?;
        let start = header.len();
        let mut bytes = header;
        bytes.resize(len, 0);
        file.read_exact(&mut bytes[start..])?;
        require(file.read(&mut [0])? == 0, Code::Schema, "NPY 有尾随数据")?;
        if let Some(m) = meta {
            require(
                storage::sha(&bytes) == m.sha256,
                Code::Hash,
                "数组 SHA-256 不匹配",
            )?;
        }
        Ok(Self {
            shape,
            dtype,
            layout,
            wh,
            bytes: std::sync::Arc::new(bytes),
            start,
        })
    }
    pub fn open(path: &Path, layout: Option<Layout>) -> Result<Self> {
        Self::read(storage::open_file(path)?, None, layout)
    }
}
pub fn byte_count(shape: &[usize], dtype: Dtype) -> Result<usize> {
    require(
        (3..=4).contains(&shape.len()) && !shape.contains(&0),
        Code::Schema,
        "只支持正尺寸的 3 或 4 维数组",
    )?;
    require(
        shape.iter().all(|&n| n <= EDGE),
        Code::Limit,
        "NPY 边长超出 8192",
    )?;
    shape
        .iter()
        .try_fold(dtype.size(), |a, &b| a.checked_mul(b))
        .filter(|&n| n <= MAX_ARRAY)
        .ok_or_else(|| Code::Limit.err("单个数组不得超过 256 MiB"))
}
fn header(mut file: File) -> Result<(File, Vec<u8>, usize)> {
    let size = file.metadata()?.len();
    let prefix = prefix(&mut file, size)?;
    Ok((file, prefix, size as usize))
}

fn prefix(mut file: impl Read, size: u64) -> Result<Vec<u8>> {
    require(
        size <= MAX_ARRAY as u64,
        Code::Limit,
        "单个数组含头不得超过 256 MiB",
    )?;
    let mut prefix = [0; 10];
    file.read_exact(&mut prefix)?;
    require(
        &prefix[..8] == b"\x93NUMPY\x01\x00",
        Code::Schema,
        "请重新采集为 NPY 1.0 单数组",
    )
    .map_err(|e| e.because(crate::error::Cause::UnsupportedFormat))?;
    let end = 10 + u16::from_le_bytes([prefix[8], prefix[9]]) as usize;
    require(
        end.is_multiple_of(16) && end <= size as usize,
        Code::Schema,
        "NPY 头长度或对齐无效",
    )?;
    let mut bytes = prefix.to_vec();
    bytes.resize(end, 0);
    file.read_exact(&mut bytes[10..])?;
    Ok(bytes)
}

struct Lexer<'a>(&'a [u8]);
impl<'a> Lexer<'a> {
    fn ws(&mut self) {
        while matches!(self.0.first(), Some(b' ' | b'\t')) {
            self.0 = &self.0[1..];
        }
    }
    fn take(&mut self, x: u8) -> bool {
        self.ws();
        if self.0.first() == Some(&x) {
            self.0 = &self.0[1..];
            true
        } else {
            false
        }
    }
    fn expect(&mut self, x: u8) -> Result<()> {
        require(self.take(x), Code::Schema, "NPY 头语法无效")
    }
    fn string(&mut self) -> Result<&'a [u8]> {
        self.ws();
        let Some((&q, rest)) = self.0.split_first() else {
            return Err(Code::Schema.err("NPY 字符串缺失"));
        };
        require(matches!(q, b'\'' | b'"'), Code::Schema, "NPY 头应使用引号")?;
        let end = rest
            .iter()
            .position(|&b| b == q)
            .ok_or_else(|| Code::Schema.err("NPY 字符串未闭合"))?;
        self.0 = &rest[end + 1..];
        Ok(&rest[..end])
    }
    fn shape(&mut self) -> Result<Vec<usize>> {
        self.expect(b'(')?;
        let mut dims = vec![];
        while !self.take(b')') {
            let n = self.0.iter().take_while(|x| x.is_ascii_digit()).count();
            require(
                dims.len() < 4 && n > 0 && self.0[0] != b'0',
                Code::Schema,
                "NPY 维度必须为正整数",
            )?;
            let value = std::str::from_utf8(&self.0[..n])
                .unwrap()
                .parse::<usize>()
                .map_err(|_| Code::Limit.err("维度溢出"))?;
            dims.push(value);
            self.0 = &self.0[n..];
            if self.take(b')') {
                break;
            }
            self.expect(b',')?;
        }
        Ok(dims)
    }
}
fn parse_header(input: &[u8]) -> Result<(Dtype, Vec<usize>)> {
    let (descr, shape, fortran) = fields(input)?;
    let dtype = match descr {
        b"|u1" => Dtype::U8,
        b"<f4" => Dtype::F32,
        b"<f2" => Dtype::F16,
        b"|i1" => Dtype::I8,
        _ => {
            return Err(Code::Schema
                .err("不支持该 dtype，请从 CPU 入口重新采集 uint8、int8 或小端 float16、float32，禁用 pickle")
                .because(crate::error::Cause::UnsupportedFormat));
        }
    };
    require(
        !fortran,
        Code::Schema,
        "请以 C 顺序重新采集，禁止 Fortran 数组",
    )
    .map_err(|e| e.because(crate::error::Cause::UnsupportedFormat))?;
    Ok((dtype, shape))
}

/// Return only a recognized, non-executable scalar dtype token. Unknown
/// text in a malformed header is never included in a machine response.
pub(crate) fn descriptor(bytes: &[u8]) -> Option<String> {
    let prefix = prefix(bytes, bytes.len() as u64).ok()?;
    let (d, _, _) = fields(&prefix[10..]).ok()?;
    if !(2..=5).contains(&d.len())
        || !b"|<>=".contains(&d[0])
        || !b"?buifcOSUVmM".contains(&d[1])
        || !d[2..].iter().all(u8::is_ascii_digit)
    {
        return None;
    }
    std::str::from_utf8(d).ok().map(str::to_owned)
}

pub(crate) fn checked_header(bytes: &[u8]) -> Result<(Dtype, Vec<usize>)> {
    let raw = prefix(bytes, bytes.len() as u64)?;
    let (dtype, shape) = parse_header(&raw[10..])?;
    require(
        raw.len() + byte_count(&shape, dtype)? == bytes.len(),
        Code::Schema,
        "NPY 数据长度与头不符",
    )?;
    Ok((dtype, shape))
}

fn fields(input: &[u8]) -> Result<(&[u8], Vec<usize>, bool)> {
    let mut lexer = Lexer(
        input
            .strip_suffix(b"\n")
            .ok_or_else(|| Code::Schema.err("NPY 头未以换行结束"))?,
    );
    lexer.expect(b'{')?;
    let (mut dtype, mut shape, mut order) = (None, None, None);
    while !lexer.take(b'}') {
        let key = lexer.string()?;
        lexer.expect(b':')?;
        match key {
            b"descr" if dtype.is_none() => dtype = Some(lexer.string()?),
            b"fortran_order" if order.is_none() => {
                lexer.ws();
                if let Some(rest) = lexer.0.strip_prefix(b"False") {
                    lexer.0 = rest;
                    order = Some(false);
                } else if let Some(rest) = lexer.0.strip_prefix(b"True") {
                    lexer.0 = rest;
                    order = Some(true);
                } else {
                    return Err(Code::Schema.err("fortran_order 必须为布尔值"));
                }
            }
            b"shape" if shape.is_none() => shape = Some(lexer.shape()?),
            _ => return Err(Code::Schema.err("NPY 头存在重复键或未知字段")),
        }
        if lexer.take(b'}') {
            break;
        }
        lexer.expect(b',')?;
    }
    lexer.ws();
    match (order, dtype, shape, lexer.0.is_empty()) {
        (Some(f), Some(d), Some(s), true) => Ok((d, s, f)),
        _ => Err(Code::Schema.err("NPY 头字段缺失或存在多余内容")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn every_binary16_word() {
        // Independently evaluate the mathematical significand and exponent.
        // Include both zeros, all NaN payloads, infinities and subnormals.
        let mut counts = [0usize; 3];
        for bits in 0..=u16::MAX {
            let value = binary16(bits.to_le_bytes());
            let exponent = i32::from((bits >> 10) & 31);
            let fraction = bits & 1023;
            let sign = if bits & 0x8000 == 0 { 1.0 } else { -1.0 };
            if exponent < 31 {
                let mantissa = f64::from(if exponent == 0 {
                    fraction
                } else {
                    1024 + fraction
                });
                let expected = sign * mantissa * 2.0_f64.powi(exponent.max(1) - 25);
                assert_eq!(value.to_bits(), expected.to_bits(), "word {bits:04x}");
                counts[0] += 1;
            } else if fraction == 0 {
                assert_eq!(value, sign * f64::INFINITY);
                counts[1] += 1;
            } else {
                assert!(value.is_nan());
                counts[2] += 1;
            }
        }
        assert_eq!(counts, [63488, 2, 2046]);
    }

    #[test]
    fn strict_header() {
        let valid = "{'descr':'<f4', 'shape': (1,3,2,4), 'fortran_order': False, } \n";
        assert_eq!(
            parse_header(valid.as_bytes()).unwrap(),
            (Dtype::F32, vec![1, 3, 2, 4])
        );
        for (descr, expected) in [("<f2", Dtype::F16), ("|i1", Dtype::I8)] {
            assert_eq!(
                parse_header(valid.replace("<f4", descr).as_bytes()).unwrap(),
                (expected, vec![1, 3, 2, 4])
            );
        }
        for (from, to) in [
            ("<f4", ">f2"),
            ("<f4", "<i2"),
            ("<f4", "|O"),
            ("False", "True"),
            ("2,4", "-1,4"),
            ("1,3", "1.0,3"),
            ("1,3", "18446744073709551616,3"),
            ("}", "'shape':(1,3,2,4)}"),
            ("}", "}x"),
        ] {
            assert!(
                parse_header(valid.replace(from, to).as_bytes()).is_err(),
                "{to}"
            );
        }
    }
}
