//! Verify the original byte stream. Producer-decoded arrays are separate
//! evidence and are never generated or replaced by this decoder.
mod entropy;
use crate::{
    error::{Code, Result, require},
    format::{Jpeg, JpegCoding, MAX_ARRAY, valid_wh},
};

fn invalid() -> crate::error::Error {
    Code::Schema.err("JPEG 原件损坏、截断或编码不受支持")
}

fn be(data: &[u8]) -> usize {
    u16::from_be_bytes([data[0], data[1]]) as usize
}

// Only read orientation in TIFF IFD0. Never follow offsets to thumbnails,
// camera, GPS, vendor or linked metadata. No such data enters reports.
fn orientation(tiff: &[u8]) -> Result<Option<u8>> {
    let little = match tiff.get(..4) {
        Some(b"II\x2a\x00") => true,
        Some(b"MM\x00\x2a") => false,
        _ => return Err(invalid()),
    };
    let short = |buf: &[u8]| {
        let pair = [buf[0], buf[1]];
        if little {
            u16::from_le_bytes(pair)
        } else {
            u16::from_be_bytes(pair)
        }
    };
    let long = |buf: &[u8]| {
        let word = [buf[0], buf[1], buf[2], buf[3]];
        if little {
            u32::from_le_bytes(word)
        } else {
            u32::from_be_bytes(word)
        }
    };
    let offset = long(tiff.get(4..8).ok_or_else(invalid)?) as usize;
    let table = tiff
        .get(offset..)
        .filter(|t| offset >= 8 && t.len() >= 6)
        .ok_or_else(invalid)?;
    let end = 2 + usize::from(short(table)) * 12;
    require(
        end + 4 <= table.len(),
        Code::Schema,
        "JPEG 的 EXIF 目录不完整",
    )?;
    let mut value = None;
    for field in table[2..end].as_chunks::<12>().0 {
        if short(field) == 0x0112 {
            let v = short(&field[8..]);
            require(
                value.is_none()
                    && short(&field[2..]) == 3
                    && long(&field[4..]) == 1
                    && (1..=8).contains(&v),
                Code::Schema,
                "JPEG 的 EXIF 方向重复或无效",
            )?;
            value = Some(v as u8);
        }
    }
    Ok(value)
}

// Strict framing matters here. A decoder may recover an incomplete image,
// ignore bytes after EOI, or choose just one of several EXIF declarations.
fn frame(data: &[u8]) -> Result<Jpeg> {
    let mut rest = data.strip_prefix(b"\xff\xd8").ok_or_else(invalid)?;
    let mut header = None;
    let mut exif = None;
    let mut scans = 0usize;
    let mut entropy = entropy::Entropy::default();
    let mut components = [0u8; 3];
    let mut coefficients = [[None; 64]; 3];
    loop {
        rest = rest.strip_prefix(&[0xff]).ok_or_else(invalid)?;
        while rest.first() == Some(&0xff) {
            rest = &rest[1..];
        }
        let (&marker, tail) = rest.split_first().ok_or_else(invalid)?;
        if marker == 0xd9 {
            require(
                tail.is_empty()
                    && scans > 0
                    && coefficients.iter().flatten().all(|&v| v == Some(0)),
                Code::Schema,
                "JPEG 扫描不完整或结束标记后有额外数据",
            )?;
            let (coding, encoded_wh) = header.ok_or_else(invalid)?;
            return Ok(Jpeg {
                coding,
                encoded_wh,
                exif_orientation: exif.flatten(),
            });
        }
        let length = be(tail.get(..2).ok_or_else(invalid)?);
        let segment = tail.get(2..length).ok_or_else(invalid)?;
        rest = &tail[length..];
        match marker {
            0xc0 | 0xc2 => {
                require(
                    header.is_none() && segment.len() == 15 && segment[0] == 8 && segment[5] == 3,
                    Code::Schema,
                    "JPEG 只接受 8 位三通道基线或渐进图像，不支持 CMYK 与灰度",
                )?;
                let wh = [be(&segment[3..]), be(&segment[1..])];
                require(valid_wh(wh), Code::Limit, "JPEG 宽高必须在 1 至 8192 之间")?;
                let coding = if marker == 0xc0 {
                    JpegCoding::Baseline
                } else {
                    JpegCoding::Progressive
                };
                header = Some((coding, wh));
                entropy.sampling(segment)?;
                components = [segment[6], segment[9], segment[12]];
            }
            0xe1 if segment.starts_with(b"Exif\0\0") => {
                require(exif.is_none(), Code::Schema, "JPEG 包含多个 EXIF 声明")?;
                exif = Some(orientation(&segment[6..])?);
            }
            0xda => {
                let (coding, _) = header.ok_or_else(invalid)?;
                let n = usize::from(*segment.first().ok_or_else(invalid)?);
                if !(1..=3).contains(&n) || segment.len() != 4 + 2 * n {
                    return Err(invalid());
                }
                scans += 1;
                require(scans <= 128, Code::Limit, "JPEG 扫描数超过 128")?;
                let spectral = &segment[1 + 2 * n..];
                let (lo, hi) = (usize::from(spectral[0]), usize::from(spectral[1]));
                let (high, low) = (spectral[2] >> 4, spectral[2] & 15);
                if lo > hi
                    || hi > 63
                    || low > 13
                    || (high != 0 && high != low + 1)
                    || (coding == JpegCoding::Baseline && spectral != [0, 63, 0])
                {
                    return Err(invalid());
                }
                let mut components_in_scan = [0; 3];
                for i in 0..n {
                    let id = segment[1 + 2 * i];
                    let component = components
                        .iter()
                        .position(|&v| v == id)
                        .ok_or_else(invalid)?;
                    components_in_scan[i] = component;
                    for coeff in &mut coefficients[component][lo..=hi] {
                        if *coeff != (high != 0).then_some(high) {
                            return Err(invalid());
                        }
                        *coeff = Some(low);
                    }
                }
                // Scan data escapes FF with a zero byte. Restart markers
                // are internal to this scan, not new image segments.
                let body = rest;
                loop {
                    let at = rest.iter().position(|&v| v == 0xff).ok_or_else(invalid)?;
                    rest = &rest[at..];
                    match rest.get(1) {
                        Some(0 | 0xd0..=0xd7) => rest = &rest[2..],
                        _ => break,
                    }
                }
                entropy.scan(
                    header.ok_or_else(invalid)?,
                    &components_in_scan[..n],
                    segment,
                    &body[..body.len() - rest.len()],
                )?;
            }
            0xc4 | 0xdd => entropy.update(marker, segment)?,
            0xdb | 0xe0..=0xef | 0xfe => (),
            _ => return Err(invalid()),
        }
    }
}

pub(super) fn verify(bytes: &[u8]) -> Result<Jpeg> {
    let meta = frame(bytes)?;
    let mut decoder = jpeg_decoder::Decoder::new(bytes);
    decoder.set_max_decoding_buffer_size(MAX_ARRAY);
    decoder.read_info().map_err(|_| invalid())?;
    let info = decoder.info().ok_or_else(invalid)?;
    let [w, h] = meta.encoded_wh;
    require(
        info.pixel_format == jpeg_decoder::PixelFormat::RGB24
            && info.width as usize == w
            && info.height as usize == h,
        Code::Schema,
        "JPEG 编码尺寸或颜色模式不符",
    )?;
    let pixels = decoder.decode().map_err(|_| invalid())?;
    require(pixels.len() == w * h * 3, Code::Schema, "JPEG 解码尺寸不符")?;
    Ok(meta)
}
