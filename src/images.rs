mod jpeg;
use crate::{
    error::{Code, Result, require},
    format::{self, Capacity, Kind, MAX_ARRAY, Mode, Policy, Sample, Suite, Wh},
    storage::{self, Output},
};
use std::{fs, io::Cursor, path::Path};

fn be(v: &[u8]) -> usize {
    u32::from_be_bytes(v[..4].try_into().unwrap()) as usize
}
pub(crate) fn metadata(bytes: &[u8], jpeg: bool) -> Result<(Wh, Option<format::Jpeg>)> {
    if jpeg {
        let image = jpeg::verify(bytes)?;
        return Ok((image.encoded_wh, Some(image)));
    }
    png_dimensions(bytes).map(|wh| (wh, None))
}

pub(crate) fn matches(sample: &Sample, bytes: &[u8]) -> Result<bool> {
    Ok(metadata(bytes, sample.jpeg.is_some())? == (sample.wh, sample.jpeg))
}

fn png_dimensions(bytes: &[u8]) -> Result<Wh> {
    require(
        bytes.starts_with(b"\x89PNG\r\n\x1a\n"),
        Code::Schema,
        "需要静态 RGB8 PNG 或带 .jpg / .jpeg 后缀的 8 位三通道 JPEG",
    )?;
    let mut chunks = &bytes[8..];
    let mut dims = None;
    loop {
        require(chunks.len() >= 12, Code::Schema, "PNG 缺少完整块")?;
        let n = be(chunks);
        require(n <= chunks.len() - 12, Code::Schema, "PNG 块被截断")?;
        require(
            crc32fast::hash(&chunks[4..8 + n]) as usize == be(&chunks[8 + n..]),
            Code::Schema,
            "PNG CRC 错误",
        )?;
        let kind = &chunks[4..8];
        require(
            dims.is_some() || kind == b"IHDR",
            Code::Schema,
            "PNG 缺少 IHDR",
        )?;
        match kind {
            b"IHDR" => {
                require(
                    n == 13 && dims.is_none() && chunks[16..18] == [8, 2],
                    Code::Schema,
                    "要求 8 位 RGB PNG，不接受灰度、索引色或 RGBA",
                )?;
                let wh = [be(&chunks[8..]), be(&chunks[12..])];
                require(
                    format::valid_wh(wh),
                    Code::Limit,
                    "PNG 宽高必须在 1 至 8192 之间",
                )?;
                dims = Some(wh);
            }
            b"tRNS" | b"acTL" | b"fcTL" | b"fdAT" | b"eXIf" => {
                return Err(
                    Code::Schema.err("不接受透明、动画或带 eXIf 的 PNG，请单独导出静态 RGB8 原件")
                );
            }
            b"IEND" => {
                require(
                    n == 0 && chunks.len() == 12,
                    Code::Schema,
                    "PNG 尾部不完整或有多余数据",
                )?;
                break;
            }
            _ => {}
        }
        chunks = &chunks[12 + n..];
    }
    let mut decoder =
        png::Decoder::new_with_limits(Cursor::new(bytes), png::Limits { bytes: MAX_ARRAY });
    decoder.set_ignore_text_chunk(true);
    decoder.set_ignore_iccp_chunk(true);
    let mut reader = decoder
        .read_info()
        .map_err(|_| Code::Schema.err("PNG 头无效"))?;
    let [w, h] = dims.unwrap();
    let mut buf = vec![0; w * h * 3];
    reader
        .next_frame(&mut buf)
        .map_err(|_| Code::Schema.err("无法完整解码 PNG"))?;
    Ok([w, h])
}
pub fn paths(images: &Path) -> Result<Vec<std::path::PathBuf>> {
    require(
        fs::symlink_metadata(images)?.is_dir(),
        Code::UnsafePath,
        "请指定真实图片目录",
    )?;
    let mut files = vec![];
    for entry in fs::read_dir(images)? {
        let entry = entry?;
        if entry.file_name() == ".DS_Store" {
            continue;
        }
        files.push(entry.path());
        format::check_count(files.len())?;
    }
    format::check_count(files.len())?;
    files.sort();
    Ok(files)
}
pub fn init(images: &Path, out: &Path, target: Wh, input_only: bool) -> Result<usize> {
    let input_file_bytes = Capacity::input_file(target)?;
    let output = Output::new(out, &[images])?;
    let (suite, capacity, _) = plan(images, target, input_only, input_file_bytes)?;
    if !input_only && capacity.optional_resize_may_exceed_limit() {
        eprintln!("容量提醒 · 含可选缩放图可能超过单端预算，实际大小见采集记录。");
    }
    publish(output, suite, capacity, input_only)
}

/// The read-only probe and init use identical image, size and capacity checks.
pub(crate) fn plan(
    images: &Path,
    target: Wh,
    input_only: bool,
    input_file_bytes: u64,
) -> Result<(Suite, Capacity, u64)> {
    let files = paths(images)?;
    Capacity::input_total(input_file_bytes, files.len())?;
    let mut items = vec![];
    let mut largest_png = 0;
    for path in files {
        let bytes = storage::bounded(storage::open_file(&path)?, MAX_ARRAY)?;
        let jpeg = path
            .extension()
            .is_some_and(|s| s.eq_ignore_ascii_case("jpg") || s.eq_ignore_ascii_case("jpeg"));
        let (wh, info) = metadata(&bytes, jpeg).map_err(|e| {
            let code = e.code;
            let err = code.err(format!("{:?} · {}", path.file_name().unwrap(), e.message));
            if code == Code::Schema {
                err.because(crate::error::Cause::UnsupportedFormat)
                    .object("--images")
            } else {
                err
            }
        })?;
        largest_png = largest_png.max(bytes.len() as u64);
        items.push((storage::sha(&bytes), wh, info));
    }
    items.sort_by(|a, b| a.0.cmp(&b.0));
    let mut cases: Vec<Sample> = vec![];
    let mut copies = 1;
    for (source_sha256, wh, jpeg) in items {
        copies = if cases
            .last()
            .is_some_and(|s| s.source_sha256 == source_sha256)
        {
            copies + 1
        } else {
            1
        };
        let id = format!("img-{}-{copies}", &source_sha256[..24]);
        cases.push(Sample {
            id,
            source_sha256,
            wh,
            jpeg,
        });
    }
    let suite_id = format!("suite-{}", &storage::sha(&storage::json(&cases)?)[..16]);
    let suite = Suite {
        schema: if cases.iter().any(|s| s.jpeg.is_some()) {
            2
        } else {
            1
        },
        suite_id,
        kind: Kind::Captured,
        cases,
    };
    suite.validate()?;
    let mode = if input_only { Mode::Input } else { Mode::Full };
    let capacity = Capacity::check(&suite, target, mode)?;
    Ok((suite, capacity, largest_png))
}

pub(crate) fn publish(
    output: Output,
    suite: Suite,
    capacity: Capacity,
    input_only: bool,
) -> Result<usize> {
    let target = capacity.target_wh;
    output.write("capacity.json", &storage::json(&capacity)?)?;
    output.write("suite.json", &storage::json(&suite)?)?;
    for (name, mode) in [("input", Mode::Input), ("full", Mode::Full)] {
        if mode == Mode::Full && input_only {
            continue;
        }
        let p = Policy {
            schema: 1,
            policy_id: format!("strict-{name}"),
            model_input: None,
            mode,
            target_wh: target,
            atol: 1e-6,
            rtol: 0.0,
        };
        output.write(&format!("{name}.json"), &storage::json(&p)?)?;
    }
    output.commit()?;
    Ok(suite.cases.len())
}
pub fn encode(wh: Wh, mut pixel: impl FnMut(usize, usize) -> [u8; 3]) -> Result<Vec<u8>> {
    let [w, h] = wh;
    let mut rgb = Vec::with_capacity(w * h * 3);
    for y in 0..h {
        for x in 0..w {
            rgb.extend_from_slice(&pixel(x, y));
        }
    }
    let mut bytes = vec![];
    {
        let mut encoder = png::Encoder::new(&mut bytes, w as u32, h as u32);
        encoder.set_color(png::ColorType::Rgb);
        encoder.set_depth(png::BitDepth::Eight);
        let mut writer = encoder
            .write_header()
            .map_err(|_| Code::Io.err("无法生成 PNG 文件头"))?;
        writer
            .write_image_data(&rgb)
            .map_err(|_| Code::Io.err("无法生成 PNG 数据"))?;
        writer.finish().map_err(|_| Code::Io.err("无法生成 PNG"))?;
    }
    Ok(bytes)
}
