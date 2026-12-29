use serde::{Deserialize, Serialize};
use std::{fmt, io};

/// Declaration order is protocol order. Never rely on map iteration for this.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Code {
    Schema,
    CaseSet,
    SourceMismatch,
    Hash,
    Missing,
    GeometryInvalid,
    Limit,
    UnsafePath,
    BaselineChanged,
    OriginalInvalid,
    Io,
    Shape,
    Abi,
    Nonfinite,
    Range,
    Geometry,
    Value,
}
impl Code {
    pub fn evidence(self) -> bool {
        // The declaration order controls sorting only. Classifying a newly
        // added code must always be an explicit protocol decision.
        match self {
            Self::Schema
            | Self::CaseSet
            | Self::SourceMismatch
            | Self::Hash
            | Self::Missing
            | Self::GeometryInvalid
            | Self::Limit
            | Self::UnsafePath
            | Self::BaselineChanged
            | Self::OriginalInvalid
            | Self::Io => true,
            Self::Shape
            | Self::Abi
            | Self::Nonfinite
            | Self::Range
            | Self::Geometry
            | Self::Value => false,
        }
    }
    pub fn err(self, message: impl Into<String>) -> Error {
        Error {
            code: self,
            side: None,
            cause: None,
            object: None,
            message: message.into(),
            failure: match self {
                Code::BaselineChanged => Failure::BaselineChanged,
                _ => Failure::InputRead,
            },
        }
    }
}

/// More precise diagnostic for answer/3. Keep the original evidence code
/// and Failure::name intact for legacy consumers.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Cause {
    CapturedSuiteRequired,
    SuiteChanged,
    PolicyChanged,
    ReferenceChanged,
    CandidateReused,
    ProducerChanged,
    ScopeChanged,
    CoverageChanged,
    EngineChanged,
    PreviousInvalid,
    PreviousIncomplete,
    PreviousMissing,
    PreviousIndexMismatch,
    PreviousBuildMissing,
    PreviousBuildMismatch,
    PreviousChangesMismatch,
    JobReused,
    JobMismatch,
    RevisionMismatch,
    ProgramMismatch,
    BuildMismatch,
    BuildBound,
    ChallengeReused,
    OutputFull,
    UnsupportedFormat,
    UnsupportedLayout,
    UnsupportedVersion,
}
impl fmt::Display for Code {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}",
            serde_json::to_value(self).unwrap().as_str().unwrap()
        )
    }
}
/// A process failure has a different vocabulary from protocol evidence codes.
/// Tag the boundary that failed, never parse an OS message or expose its data.
#[derive(Clone, Copy, Debug)]
pub enum Failure {
    Argument,
    LayoutAmbiguous,
    LayoutConflict,
    SameRunId,
    BuildRequired,
    CaptureFailed,
    CaptureTimeout,
    InputRead,
    OutputExists,
    OutputWrite,
    BaselineChanged,
}
impl Failure {
    pub fn name(self) -> &'static str {
        match self {
            Self::Argument => "INVALID_ARGUMENT",
            Self::LayoutAmbiguous => "LAYOUT_AMBIGUOUS",
            Self::LayoutConflict => "LAYOUT_CONFLICT",
            Self::SameRunId => "SAME_RUN_ID",
            Self::BuildRequired => "BUILD_REQUIRED",
            Self::CaptureFailed => "CAPTURE_FAILED",
            Self::CaptureTimeout => "CAPTURE_TIMEOUT",
            Self::InputRead => "INPUT_READ",
            Self::OutputExists => "OUTPUT_EXISTS",
            Self::OutputWrite => "OUTPUT_WRITE",
            Self::BaselineChanged => "BASELINE_CHANGED",
        }
    }
}
#[derive(Debug)]
pub struct Error {
    pub code: Code,
    pub side: Option<&'static str>,
    pub cause: Option<Cause>,
    pub object: Option<&'static str>,
    pub message: String,
    pub failure: Failure,
}
impl Error {
    pub fn because(self, cause: Cause) -> Self {
        Self {
            cause: Some(cause),
            ..self
        }
    }
    /// A fixed CLI flag or protocol member, never its value.
    pub fn object(self, object: &'static str) -> Self {
        Self {
            object: Some(object),
            ..self
        }
    }
    pub fn capture(mut self, side: &'static str) -> Self {
        self.side = Some(side);
        if !matches!(
            self.failure,
            Failure::CaptureTimeout | Failure::OutputWrite | Failure::OutputExists
        ) {
            self.failure = Failure::CaptureFailed;
        }
        self
    }
    pub fn at(self, failure: Failure) -> Self {
        Self { failure, ..self }
    }
}
pub fn output(e: impl Into<Error>) -> Error {
    e.into().at(Failure::OutputWrite)
}
pub type Result<T> = std::result::Result<T, Error>;

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(side) = self.side {
            write!(f, "{side} · ")?;
        }
        write!(f, "{}: {}", self.code, self.message)
    }
}
impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        if matches!(
            e.kind(),
            io::ErrorKind::StorageFull | io::ErrorKind::QuotaExceeded
        ) {
            return Code::Io.err(e.to_string()).because(Cause::OutputFull);
        }
        match e.kind() {
            io::ErrorKind::NotFound => Code::Missing,
            io::ErrorKind::UnexpectedEof => Code::Schema,
            _ => Code::Io,
        }
        .err(e.to_string())
    }
}
impl From<rustix::io::Errno> for Error {
    fn from(e: rustix::io::Errno) -> Self {
        use rustix::io::Errno;
        match e {
            Errno::LOOP | Errno::NOTDIR => Code::UnsafePath.err("拒绝符号链接或无效目录"),
            _ => io::Error::from(e).into(),
        }
    }
}
pub fn require(ok: bool, code: Code, reason: &str) -> Result<()> {
    if ok { Ok(()) } else { Err(code.err(reason)) }
}

#[cfg(test)]
mod protocol_order {
    use super::Code;

    #[test]
    fn protocol_order_and_evidence_boundary_are_stable() {
        let order = [
            "SCHEMA",
            "CASE_SET",
            "SOURCE_MISMATCH",
            "HASH",
            "MISSING",
            "GEOMETRY_INVALID",
            "LIMIT",
            "UNSAFE_PATH",
            "BASELINE_CHANGED",
            "ORIGINAL_INVALID",
            "IO",
            "SHAPE",
            "ABI",
            "NONFINITE",
            "RANGE",
            "GEOMETRY",
            "VALUE",
        ];
        let mut actual: Vec<Code> = order
            .iter()
            .rev()
            .map(|name| serde_json::from_value(serde_json::json!(name)).unwrap())
            .collect();
        actual.sort_unstable();
        for (i, (code, name)) in actual.into_iter().zip(order).enumerate() {
            assert_eq!(code.to_string(), name);
            assert_eq!(code.evidence(), i < 11, "{name}");
        }
    }
}
