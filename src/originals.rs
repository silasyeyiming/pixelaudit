//! Optional static PNG checks for archived runs. A declaration, a readable
//! file and permission to compare the pair are three different facts.
use crate::{
    error::{Code, Result, require},
    format::{self, MAX_ARRAY, Sample, Suite, Trace, Wh},
    images,
    storage::{self, Root},
};
use rustix::fs::Dir;
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet},
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
};

const FORMAT: &str = "pixelaudit.originals/1";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Audit {
    pub format: String,
    pub cases: Vec<Original>,
    pub extra: usize,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Original {
    pub sample: usize,
    #[serde(deserialize_with = "Option::deserialize")]
    pub sha256: Option<String>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub decoded: Option<bool>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub wh: Option<Wh>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub size_match: Option<bool>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub suite_match: Option<bool>,
    pub ref_match: Claim,
    pub cand_match: Claim,
    #[serde(deserialize_with = "Option::deserialize")]
    pub reason: Option<Reason>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Claim {
    Match,
    Mismatch,
    Invalid,
    NoRecord,
    Unchecked,
}

impl Claim {
    fn compare(trace: Option<&Trace>, actual: Option<&str>) -> Self {
        let Some(trace) = trace else {
            return Self::NoRecord;
        };
        if !format::valid_hash(&trace.source_sha256) {
            return Self::Invalid;
        }
        match actual {
            None => Self::Unchecked,
            Some(hash) if hash == trace.source_sha256 => Self::Match,
            Some(_) => Self::Mismatch,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Reason {
    Missing,
    Alias,
    UnsafePath,
    Io,
    Limit,
    InvalidPng,
    SizeMismatch,
    HashMismatch,
    SourceMismatch,
}

impl Original {
    pub fn file_ok(&self) -> bool {
        self.suite_match == Some(true) && self.size_match == Some(true)
    }

    pub fn verified(&self) -> bool {
        self.file_ok() && self.ref_match == Claim::Match && self.cand_match == Claim::Match
    }

    fn mismatch(&self) -> Option<Reason> {
        if self.size_match == Some(false) {
            Some(Reason::SizeMismatch)
        } else if self.suite_match == Some(false) {
            Some(Reason::HashMismatch)
        } else if !self.verified() {
            Some(Reason::SourceMismatch)
        } else {
            None
        }
    }

    fn consistent(&self) -> bool {
        let read = self.sha256.is_some();
        let decoded = self.decoded == Some(true);
        if self.decoded.is_some() != read
            || self.suite_match.is_some() != read
            || self.wh.is_some() != decoded
            || self.size_match.is_some() != decoded
            || self.wh.is_some_and(|wh| !format::valid_wh(wh))
            || self.sha256.as_ref().is_some_and(|s| !format::valid_hash(s))
        {
            return false;
        }
        for claim in [self.ref_match, self.cand_match] {
            match claim {
                Claim::Unchecked if read => return false,
                Claim::Match | Claim::Mismatch if !read => return false,
                _ => {}
            }
        }
        match self.decoded {
            None => matches!(
                self.reason,
                Some(
                    Reason::Missing
                        | Reason::Alias
                        | Reason::UnsafePath
                        | Reason::Io
                        | Reason::Limit
                )
            ),
            Some(false) => matches!(self.reason, Some(Reason::InvalidPng | Reason::Limit)),
            Some(true) => self.reason == self.mismatch(),
        }
    }
}

impl Audit {
    pub fn validate(&self, count: usize) -> Result<()> {
        format::check_count(count)?;
        require(
            self.format == FORMAT && self.cases.len() == count,
            Code::Schema,
            "原件核对版本或数量不符",
        )?;
        let mut decoded = BTreeMap::new();
        for (i, c) in self.cases.iter().enumerate() {
            require(
                c.sample == i + 1 && c.consistent(),
                Code::Schema,
                "原件核对的序号或证据矛盾",
            )?;
            if let Some(hash) = &c.sha256 {
                require(
                    decoded.insert(hash, c.wh).is_none_or(|wh| wh == c.wh),
                    Code::Schema,
                    "相同原件字节的解码结果不一致",
                )?;
            }
        }
        Ok(())
    }
}

#[derive(Default)]
struct Entry {
    ambiguous: bool,
    inode: Option<u64>,
}

// Keep only the bounded set of expected names. Count every unregistered entry,
// including hidden files, non-UTF-8 names and directories, without opening it.
// ASCII case folding detects collisions only. It never selects an input file.
fn inventory(root: &Root, suite: &Suite) -> Result<(BTreeMap<String, Entry>, usize)> {
    let mut folded = BTreeMap::new();
    let mut exact = BTreeSet::new();
    for sample in &suite.cases {
        let name = format!("{}.png", sample.id);
        folded
            .entry(name.to_ascii_lowercase())
            .and_modify(|entry: &mut Entry| entry.ambiguous = true)
            .or_default();
        exact.insert(name);
    }
    let mut extra = 0;
    for entry in Dir::read_from(root.dir())? {
        let entry = entry?;
        let bytes = entry.file_name().to_bytes();
        if matches!(bytes, b"." | b"..") {
            continue;
        }
        let Ok(name) = std::str::from_utf8(bytes) else {
            extra += 1;
            continue;
        };
        let expected = exact.contains(name);
        if !expected {
            extra += 1;
        }
        if let Some(slot) = folded.get_mut(&name.to_ascii_lowercase()) {
            slot.ambiguous |= !expected || slot.inode.replace(entry.ino()).is_some();
        }
    }
    Ok((folded, extra))
}

fn read(root: &Root, name: &str, entry: &Entry) -> std::result::Result<Vec<u8>, Reason> {
    if entry.ambiguous {
        return Err(Reason::Alias);
    }
    let inode = entry.inode.ok_or(Reason::Missing)?;
    let file = root.member(name).map_err(|err| match err.code {
        Code::Missing => Reason::Missing,
        Code::UnsafePath => Reason::UnsafePath,
        _ => Reason::Io,
    })?;
    let meta = file.metadata().map_err(|_| Reason::Io)?;
    if meta.nlink() != 1 || meta.ino() != inode {
        return Err(Reason::Alias);
    }
    storage::bounded(file, MAX_ARRAY).map_err(|err| match err.code {
        Code::Limit => Reason::Limit,
        _ => Reason::Io,
    })
}

fn check(
    sample: usize,
    expected: &Sample,
    bytes: std::result::Result<Vec<u8>, Reason>,
    reference: Option<&Trace>,
    candidate: Option<&Trace>,
) -> Original {
    // Decode exactly the hashed bytes, including when a digest disagrees.
    let (sha256, wh, reason) = match bytes {
        Err(reason) => (None, None, Some(reason)),
        Ok(bytes) => {
            let hash = Some(storage::sha(&bytes));
            match images::dimensions(&bytes) {
                Ok(wh) => (hash, Some(wh), None),
                Err(e) if e.code == Code::Limit => (hash, None, Some(Reason::Limit)),
                Err(_) => (hash, None, Some(Reason::InvalidPng)),
            }
        }
    };
    let mut c = Original {
        sample,
        decoded: sha256.as_ref().map(|_| wh.is_some()),
        wh,
        size_match: wh.map(|wh| wh == expected.wh),
        suite_match: sha256.as_ref().map(|hash| hash == &expected.source_sha256),
        ref_match: Claim::compare(reference, sha256.as_deref()),
        cand_match: Claim::compare(candidate, sha256.as_deref()),
        sha256,
        reason,
    };
    c.reason = c.reason.or_else(|| c.mismatch());
    c
}

pub fn verify(
    dir: &Path,
    suite: &Suite,
    reference: &BTreeMap<String, Trace>,
    candidate: &BTreeMap<String, Trace>,
) -> Result<Audit> {
    suite.validate()?;
    // Strip trailing separators and "/." before checking the root itself.
    let root = Root::open(&dir.components().collect::<PathBuf>())?;
    let (inventory, extra) = inventory(&root, suite)?;
    let mut cases = Vec::with_capacity(suite.cases.len());
    for (index, sample) in suite.cases.iter().enumerate() {
        let name = format!("{}.png", sample.id);
        let entry = &inventory[&name.to_ascii_lowercase()];
        cases.push(check(
            index + 1,
            sample,
            read(&root, &name, entry),
            reference.get(&sample.id),
            candidate.get(&sample.id),
        ));
    }
    let audit = Audit {
        format: FORMAT.into(),
        cases,
        extra,
    };
    audit.validate(suite.cases.len())?;
    Ok(audit)
}
