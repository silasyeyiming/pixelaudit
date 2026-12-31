use crate::{
    error::{Code, Failure, Result, output, require},
    format::{MAX_JSON, token},
};
use rustix::fs::{self as unix, CWD, Mode, OFlags, RenameFlags};
use serde::{Serialize, de::DeserializeOwned};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{Read, Write},
    path::{Path, PathBuf},
};
use tempfile::{NamedTempFile, TempDir};

pub fn sha(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn flags() -> OFlags {
    OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC | OFlags::NONBLOCK
}
fn regular(file: File) -> Result<File> {
    require(
        file.metadata()?.is_file(),
        Code::UnsafePath,
        "只允许常规文件",
    )?;
    Ok(file)
}
pub fn open_file(p: &Path) -> Result<File> {
    require(
        fs::symlink_metadata(p)?.is_file(),
        Code::UnsafePath,
        "只允许常规文件，拒绝链接",
    )?;
    regular(unix::open(p, flags(), Mode::empty())?.into())
}
pub fn bounded(file: File, max: usize) -> Result<Vec<u8>> {
    let len = file.metadata()?.len();
    require(len <= max as u64, Code::Limit, "文件超出预算，请拆分套件")?;
    let mut buf = Vec::with_capacity(len as usize);
    file.take(len + 1).read_to_end(&mut buf)?;
    require(
        buf.len() as u64 == len,
        Code::Io,
        "读取期间文件大小发生变化",
    )?;
    Ok(buf)
}
/// Compare decimal values, not spellings or rounded binary64 approximations.
/// Reject tokens outside the lossless decimal round-trip subset of our writer.
/// The JSON parser still validates syntax, structure and integer-only fields.
pub fn number(raw: &str) -> std::result::Result<f64, &'static str> {
    const INVALID: &str = "数值无效或超出可精确交接的范围";
    fn decimal(s: &str) -> Option<(String, i64)> {
        let unsigned = s.trim_start_matches(['-', '+']);
        let (m, e) = match unsigned.split_once(['e', 'E']) {
            Some((m, exponent)) => (m, i64::from(exponent.parse::<i32>().ok()?)),
            None => (unsigned, 0),
        };
        let (whole, part) = m.split_once('.').unwrap_or((m, ""));
        let mut digits = String::with_capacity(m.len());
        digits.push_str(whole);
        digits.push_str(part);
        let coeff = digits.trim_start_matches('0');
        if coeff.is_empty() {
            return Some((String::new(), 0));
        }
        let significant = coeff.trim_end_matches('0');
        Some((
            significant.to_owned(),
            e - part.len() as i64 + (coeff.len() - significant.len()) as i64,
        ))
    }
    if raw.len() > 128 {
        return Err(INVALID);
    }
    let value = raw.parse::<f64>().map_err(|_| INVALID)?;
    if !value.is_finite()
        || decimal(raw) != decimal(&serde_json::to_string(&value).map_err(|_| INVALID)?)
    {
        return Err(INVALID);
    }
    Ok(value)
}

/// Called on syntactically valid JSON. Serde would otherwise accept 1e-400
/// as a zero tolerance and compare it equal to a different bound document.
pub fn exact_numbers(bytes: &[u8]) -> Result<()> {
    let mut i = 0;
    let mut string = false;
    while i < bytes.len() {
        match bytes[i] {
            b'"' => string = !string,
            b'\\' if string => i += 1,
            b'0'..=b'9' | b'-' if !string => {
                let start = i;
                while i < bytes.len()
                    && matches!(bytes[i], b'0'..=b'9' | b'-' | b'+' | b'.' | b'e' | b'E')
                {
                    i += 1;
                }
                let raw = &bytes[start..i];
                if raw.len() > 15 || raw.iter().any(|c| matches!(c, b'.' | b'E' | b'e')) {
                    let text = std::str::from_utf8(raw).expect("ASCII number");
                    number(text).map_err(|message| Code::Schema.err(message))?;
                }
                continue;
            }
            _ => {}
        }
        i += 1;
    }
    Ok(())
}
pub fn parse<T: DeserializeOwned + Serialize>(bytes: &[u8]) -> Result<T> {
    // Deserialize directly first. Going through Value alone would silently
    // collapse duplicate keys. Serde also accepts positional sequences for
    // structs and tagged objects for unit enums, which protocol 1 forbids.
    let typed: T = serde_json::from_slice(bytes).map_err(|e| {
        Code::Schema.err(format!(
            "JSON 格式或字段无效，行 {} 列 {}",
            e.line(),
            e.column()
        ))
    })?;
    let syntax: serde_json::Value =
        serde_json::from_slice(bytes).map_err(|_| Code::Schema.err("无效的 JSON"))?;
    exact_numbers(bytes)?;
    let canonical = serde_json::to_value(&typed).map_err(|_| Code::Schema.err("无效的协议值"))?;
    require(
        same_form(&syntax, &canonical),
        Code::Schema,
        "协议要求具名 JSON 对象和字符串枚举",
    )?;
    Ok(typed)
}

fn same_form(a: &serde_json::Value, b: &serde_json::Value) -> bool {
    use serde_json::Value::{Array, Number, Object};
    match (a, b) {
        (Object(l), Object(r)) => {
            l.len() == r.len()
                && l.iter()
                    .all(|(k, v)| r.get(k).is_some_and(|w| same_form(v, w)))
        }
        (Array(l), Array(r)) => l.len() == r.len() && l.iter().zip(r).all(|(v, w)| same_form(v, w)),
        (Number(_), Number(_)) => true,
        _ => a == b,
    }
}
pub fn read_json<T: DeserializeOwned + Serialize>(path: &Path) -> Result<(T, String)> {
    let bytes = bounded(open_file(path)?, MAX_JSON)?;
    Ok((parse(&bytes)?, sha(&bytes)))
}
pub fn json<T: Serialize>(v: &T) -> Result<Vec<u8>> {
    let mut bytes = serde_json::to_vec_pretty(v).map_err(|_| Code::Schema.err("无法编码 JSON"))?;
    bytes.push(b'\n');
    require(
        bytes.len() <= MAX_JSON,
        Code::Limit,
        "JSON 超出 8 MiB，请拆分套件",
    )?;
    Ok(bytes)
}
/// Open untrusted members relative to pinned directory handles. Never follow
/// a symlink in data/ even when it is swapped after the metadata preflight.
pub struct Root(File);
impl Root {
    pub fn open(p: &Path) -> Result<Self> {
        require(
            fs::symlink_metadata(p)?.is_dir(),
            Code::UnsafePath,
            "采集根必须为真实目录",
        )?;
        Ok(Self(
            unix::open(p, flags() | OFlags::DIRECTORY, Mode::empty())?.into(),
        ))
    }
    pub fn dir(&self) -> &File {
        &self.0
    }
    pub fn member(&self, name: &str) -> Result<File> {
        require(token(name, 128), Code::UnsafePath, "文件名非法")?;
        member(&self.0, name)
    }
    pub fn manifest<T: DeserializeOwned + Serialize>(&self) -> Result<(T, String)> {
        let file = member(&self.0, "run.json")?;
        let bytes = bounded(file, MAX_JSON)?;
        Ok((parse(&bytes)?, sha(&bytes)))
    }
    pub fn array(&self, path: &str) -> Result<File> {
        let name = path
            .strip_prefix("data/")
            .filter(|n| n.strip_suffix(".npy").is_some_and(|s| token(s, 128)))
            .ok_or_else(|| Code::UnsafePath.err("只允许 data/<安全文件名>.npy"))?;
        let data = unix::openat(&self.0, "data", flags() | OFlags::DIRECTORY, Mode::empty())?;
        member(&data, name)
    }
}
fn member(fd: &impl std::os::fd::AsFd, name: &str) -> Result<File> {
    let stat = unix::statat(fd, name, unix::AtFlags::SYMLINK_NOFOLLOW)?;
    require(
        unix::FileType::from_raw_mode(stat.st_mode) == unix::FileType::RegularFile,
        Code::UnsafePath,
        "拒绝链接和非普通文件",
    )?;
    regular(unix::openat(fd, name, flags(), Mode::empty())?.into())
}
fn destination(path: &Path, roots: &[&Path]) -> Result<PathBuf> {
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
        .canonicalize()
        .map_err(output)?;
    let leaf = path.file_name().ok_or_else(|| {
        Code::UnsafePath
            .err("输出必须是新路径")
            .at(Failure::Argument)
    })?;
    let dest = parent.join(leaf);
    for root in roots {
        require(
            !dest.starts_with(root.canonicalize()?),
            Code::UnsafePath,
            "输出不能写入输入目录",
        )
        .map_err(|e| e.at(Failure::Argument))?;
    }
    match fs::symlink_metadata(&dest) {
        Ok(_) => {
            return Err(Code::Io
                .err("输出已存在，请指定新路径")
                .at(Failure::OutputExists));
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(output(e)),
    }
    Ok(dest)
}
pub fn check_destination(path: &Path, roots: &[&Path]) -> Result<()> {
    destination(path, roots).map(|_| ())
}
fn file_destination(path: &Path) -> Result<PathBuf> {
    // Path::file_name strips trailing separators and "/.". For a file this
    // could successfully publish to a name the original argument cannot open.
    let bytes = path.as_os_str().as_encoded_bytes();
    if bytes.ends_with(b"/") || bytes.ends_with(b"/.") {
        return Err(Code::UnsafePath
            .err("输出必须是新文件，不能使用目录路径")
            .at(Failure::Argument));
    }
    destination(path, &[])
}
pub fn check_file_destination(path: &Path) -> Result<()> {
    file_destination(path).map(|_| ())
}
pub struct Output {
    tmp: TempDir,
    dest: PathBuf,
}
impl Output {
    pub fn new(path: &Path, roots: &[&Path]) -> Result<Self> {
        let dest = destination(path, roots)?;
        let tmp = tempfile::Builder::new()
            .prefix(".pixelaudit-")
            .tempdir_in(dest.parent().unwrap())
            .map_err(output)?;
        Ok(Self { tmp, dest })
    }
    pub fn path(&self) -> &Path {
        self.tmp.path()
    }
    pub fn write(&self, name: &str, bytes: &[u8]) -> Result<()> {
        let mut file = File::create_new(self.path().join(name)).map_err(output)?;
        file.write_all(bytes).map_err(output)?;
        file.sync_all().map_err(output)?;
        Ok(())
    }
    pub fn commit(self) -> Result<()> {
        crate::capture::check_interrupted()?;
        unix::renameat_with(
            CWD,
            self.tmp.path(),
            CWD,
            &self.dest,
            RenameFlags::NOREPLACE,
        )
        .map_err(|e| publish_error(e.into()))?;
        let _ = self.tmp.keep();
        Ok(())
    }
}
fn publish_error(e: std::io::Error) -> crate::error::Error {
    if e.kind() == std::io::ErrorKind::AlreadyExists {
        crate::error::Error::from(e).at(Failure::OutputExists)
    } else {
        output(e)
    }
}
pub fn save_file(path: &Path, bytes: &[u8]) -> Result<()> {
    let dest = file_destination(path)?;
    let mut tmp = NamedTempFile::new_in(dest.parent().unwrap()).map_err(output)?;
    tmp.write_all(bytes).map_err(output)?;
    tmp.as_file().sync_all().map_err(output)?;
    tmp.persist_noclobber(dest)
        .map_err(|e| publish_error(e.error))?;
    Ok(())
}
