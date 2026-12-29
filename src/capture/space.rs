//! A read-only estimate. Exactly one producer runs at a time. Its private
//! directory holds one PNG and its snapshots while the NPY files are copied
//! to the output volume. The enclosing Output commits with a same-volume rename.
use crate::{
    error::{Cause, Code, Failure, Result, output, require},
    format::{Capacity, MAX_TOTAL, Mode, Suite},
};
use rustix::fs::{Access, access, statvfs};
use serde::Serialize;
use std::{
    fs,
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
};

pub(super) fn temporary_directory(images: &Path) -> Result<PathBuf> {
    let directory = std::env::temp_dir()
        .canonicalize()
        .map_err(|e| output(e).object("TMPDIR"))?;
    require(
        !directory.starts_with(images.canonicalize()?),
        Code::UnsafePath,
        "临时目录不能位于原图目录内，请另选 TMPDIR",
    )
    .map_err(|e| e.at(Failure::Argument).object("TMPDIR"))?;
    Ok(directory)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
enum Status {
    EstimateFits,
    Insufficient,
    Unknown,
}

#[derive(Serialize)]
pub(crate) struct Space {
    required_npy_per_side: u64,
    required_npy_both: u64,
    required_files_per_side: usize,
    required_files_both: usize,
    full_with_canvas_sized_resize_npy_per_side: u64,
    full_with_canvas_sized_resize_npy_both: u64,
    largest_png_bytes: u64,
    temporary_bytes: u64,
    temporary_with_canvas_sized_resize_bytes: u64,
    shared_peak_bytes: u64,
    output_available_bytes: Option<u64>,
    temporary_available_bytes: Option<u64>,
    shared_filesystem: Option<bool>,
    quota_bytes: Option<u64>,
    status: Status,
    full_with_canvas_sized_resize_status: Status,
}

struct Volume {
    device: u64,
    available: Option<u64>,
}

impl Volume {
    fn read(path: &Path) -> Result<Self> {
        let info = fs::metadata(path).map_err(output)?;
        require(info.is_dir(), Code::Io, "输出或临时路径的上级不是目录").map_err(output)?;
        access(path, Access::WRITE_OK | Access::EXEC_OK).map_err(output)?;
        let available = statvfs(path).ok().and_then(|v| {
            // An unknown block size is not evidence of a full volume.
            if v.f_frsize == 0 {
                None
            } else {
                v.f_bavail.checked_mul(v.f_frsize)
            }
        });
        Ok(Self {
            device: info.dev(),
            available,
        })
    }
}

fn estimate(
    output: Option<u64>,
    temporary: Option<u64>,
    shared: Option<bool>,
    per_side: u64,
    work: u64,
) -> Status {
    let on_disk = 2 * per_side;
    let both = on_disk + work;
    if per_side > MAX_TOTAL
        || output.is_some_and(|n| n < on_disk || (shared == Some(true) && n < both))
        || temporary.is_some_and(|n| n < work || (shared == Some(true) && n < both))
    {
        Status::Insufficient
    } else if output.is_none() || temporary.is_none() || shared.is_none() {
        Status::Unknown
    } else {
        Status::EstimateFits
    }
}

impl Space {
    pub(crate) fn plan(
        images: &Path,
        png: u64,
        destination: Option<&Path>,
        suite: &Suite,
        c: &Capacity,
        mode: Mode,
    ) -> Result<Self> {
        let directory = destination.map(|path| {
            path.parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."))
        });
        let output = directory.map(Volume::read).transpose()?;
        let temporary =
            Volume::read(&temporary_directory(images)?).map_err(|e| e.object("TMPDIR"))?;
        let shared = output.as_ref().map(|v| v.device == temporary.device);
        let available = output.and_then(|v| v.available);
        // Separate maxima give a conservative allowance for differently
        // compressed PNGs. Text, filesystem blocks and producer scratch vary.
        let decoded = suite
            .cases
            .iter()
            .map(|s| c.npy_header_bytes + 3 * s.wh[0] as u64 * s.wh[1] as u64)
            .max()
            .unwrap_or_default();
        let canvas = c.npy_header_bytes + 3 * c.target_wh[0] as u64 * c.target_wh[1] as u64;
        let input = png + c.input_file_bytes;
        let (required, files, temp) = match mode {
            Mode::Input => (c.input_per_side, suite.cases.len(), input),
            Mode::Full => (
                c.full_required_per_side,
                suite.cases.len() * 3,
                input + decoded + canvas,
            ),
        };
        let all = c.full_with_canvas_sized_resize_per_side;
        let temp_all = input + decoded + 2 * canvas;
        Ok(Self {
            required_npy_per_side: required,
            required_npy_both: 2 * required,
            required_files_per_side: files,
            required_files_both: files * 2,
            full_with_canvas_sized_resize_npy_per_side: all,
            full_with_canvas_sized_resize_npy_both: 2 * all,
            largest_png_bytes: png,
            temporary_bytes: temp,
            temporary_with_canvas_sized_resize_bytes: temp_all,
            shared_peak_bytes: 2 * required + temp,
            output_available_bytes: available,
            temporary_available_bytes: temporary.available,
            shared_filesystem: shared,
            quota_bytes: None,
            status: estimate(available, temporary.available, shared, required, temp),
            full_with_canvas_sized_resize_status: estimate(
                available,
                temporary.available,
                shared,
                all,
                temp_all,
            ),
        })
    }

    pub(crate) fn ready(&self) -> bool {
        self.status != Status::Insufficient
    }

    pub(super) fn check(&self) -> Result<()> {
        require(
            self.ready(),
            Code::Io,
            "必需快照和临时文件的估计空间不足，请清理空间或另选位置后重试",
        )
        .map_err(|e| e.because(Cause::OutputFull).at(Failure::OutputWrite))
    }

    pub(super) fn display(&self) {
        let free = |v: Option<u64>| v.map_or_else(|| "未知".into(), |n| n.to_string());
        eprintln!(
            "采集预算（字节）· 必需 NPY 每端 {} 件 {}，两端 {} 件 {}。完整含画布大小的 resized 时每端 {}，两端 {}。",
            self.required_files_per_side,
            self.required_npy_per_side,
            self.required_files_both,
            self.required_npy_both,
            self.full_with_canvas_sized_resize_npy_per_side,
            self.full_with_canvas_sized_resize_npy_both
        );
        eprintln!(
            "临时 PNG 与快照约 {}，含四阶段约 {}。输出盘可用 {}，临时盘可用 {}，{}。配额未知，另留报告、回执和程序自用空间。",
            self.temporary_bytes,
            self.temporary_with_canvas_sized_resize_bytes,
            free(self.output_available_bytes),
            free(self.temporary_available_bytes),
            match self.shared_filesystem {
                Some(true) => format!("同卷合计约 {}", self.shared_peak_bytes),
                Some(false) => "分卷估算".into(),
                None => "卷关系未知".into(),
            }
        );
        if self.full_with_canvas_sized_resize_status == Status::Insufficient {
            eprintln!("容量提醒 · 若程序提交全部快照，可能超出可用空间或单端上限。");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{MAX_TOTAL, Status::*, estimate};

    #[test]
    fn budget_accounts_for_peak_per_volume_and_keeps_unknowns() {
        assert_eq!(
            estimate(Some(20), Some(6), Some(false), 10, 6),
            EstimateFits
        );
        assert_eq!(
            estimate(Some(19), Some(6), Some(false), 10, 6),
            Insufficient
        );
        assert_eq!(
            estimate(Some(20), Some(5), Some(false), 10, 6),
            Insufficient
        );
        assert_eq!(
            estimate(Some(26), Some(26), Some(true), 10, 6),
            EstimateFits
        );
        assert_eq!(
            estimate(Some(25), Some(25), Some(true), 10, 6),
            Insufficient
        );
        assert_eq!(estimate(None, Some(6), None, 10, 6), Unknown);
        assert_eq!(estimate(None, Some(5), None, 10, 6), Insufficient);
        assert_eq!(estimate(Some(20), None, Some(true), 10, 6), Insufficient);
        assert_eq!(estimate(None, None, None, MAX_TOTAL + 1, 1), Insufficient);
    }
}
