//! A baseline is either one immutable report or an actual second comparison.
//! Neither path can authorize a transition until Report::changes_from succeeds.
use crate::{
    analysis, ci, compare,
    error::{self, Cause, Code, Result, require},
    evidence::Locations,
    format::{ENGINE, MAX_JSON},
    inspect,
    report::{Report, Status},
    storage::{self, Output},
};
use std::path::{Path, PathBuf};

pub enum Request {
    VerifiedBuild(Box<Baseline>),
    Report(PathBuf, Option<String>),
    Run(PathBuf, Option<String>),
}
pub struct Inputs<'a> {
    pub parallel: compare::Parallel,
    pub suite: &'a Path,
    pub policy: &'a Path,
    pub reference: &'a Path,
    pub originals: Option<&'a Path>,
    pub confirmed: Option<&'a [String; 4]>,
    pub private: bool,
    pub sample: Option<usize>,
    pub preview_case: Option<&'a str>,
}
pub struct Recomputed {
    pub attachments_sha256: String,
    pub explain_sha256: String,
    pub locations: Locations,
    pub facts: Vec<crate::audit::Round>,
    pub supporting: crate::evidence::Prior,
}

pub struct Baseline {
    pub report: Report,
    pub raw: Vec<u8>,
    pub digest: String,
    pub recomputed: Option<Recomputed>,
}

fn eligible(r: &Report) -> Result<()> {
    require(
        r.engine_version == ENGINE,
        Code::BaselineChanged,
        "旧报告引擎版本不同。请用对应的可信旧版只读验包，或用本版从原始记录重建两轮。",
    )
    .map_err(|e| e.because(Cause::EngineChanged))?;
    r.validate_export().map_err(|_| {
        Code::BaselineChanged
            .err("旧报告字段或结论不一致，请找回可信原件并核对摘要")
            .because(Cause::PreviousInvalid)
    })?;
    require(
        matches!(r.status, Status::Pass | Status::Diff)
            && r.errors.is_empty()
            && r.originals
                .as_ref()
                .is_none_or(|o| o.extra == 0 && o.cases.iter().all(|c| c.verified())),
        Code::BaselineChanged,
        "旧轮缺证，请先补采并重建旧报告，或单独比较当前批次。",
    )
    .map_err(|e| e.because(Cause::PreviousIncomplete))
}

impl Baseline {
    // Parse and retain the same bytes in both the CI and snapshot paths.
    pub fn archived(path: &Path, confirmed: Option<&str>) -> Result<Self> {
        let raw = storage::open_file(path)
            .and_then(|f| storage::bounded(f, MAX_JSON))
            .map_err(|e| {
                Code::BaselineChanged
                    .err("历史报告不可用，请检查 --previous 并找回原件")
                    .because(if e.code == Code::Missing {
                        Cause::PreviousMissing
                    } else {
                        Cause::PreviousInvalid
                    })
            })?;
        let digest = storage::sha(&raw);
        require(
            confirmed.is_none_or(|sha| sha == digest),
            Code::BaselineChanged,
            "确认后旧报告发生变化，请重新选择",
        )
        .map_err(|e| e.because(Cause::PreviousInvalid))?;
        let report = storage::parse::<Report>(&raw).map_err(|_| {
            Code::BaselineChanged
                .err("历史报告无效，请从受信原始记录重建")
                .because(Cause::PreviousInvalid)
        })?;
        eligible(&report)?;
        Ok(Self {
            report,
            raw,
            digest,
            recomputed: None,
        })
    }
}

impl Request {
    pub fn load(self, inputs: Inputs<'_>, output: &Output, is_build: bool) -> Result<Baseline> {
        require(
            matches!(&self, Self::VerifiedBuild(_)) == is_build,
            Code::BaselineChanged,
            "现场构建须使用已核验的历史构建记录",
        )
        .map_err(|e| e.because(Cause::BuildBound))?;
        match self {
            Self::VerifiedBuild(b) => Ok(*b),
            Self::Report(path, confirmed) => {
                let old = Baseline::archived(&path, confirmed.as_deref())?;
                require(
                    !ci::Build::requires_live_recheck(&path, &old.report, &old.digest),
                    Code::BaselineChanged,
                    "历史报告含现场构建标识，请使用 pixelaudit ci --previous 现场复验",
                )
                .map_err(|e| e.because(Cause::BuildBound))?;
                inspect::check_baseline_index(&path, &old.digest)
                    .map_err(|e| e.because(Cause::PreviousIndexMismatch))?;
                Ok(old)
            }
            Self::Run(dir, confirmed) => {
                let mut index = analysis::Index::new(output.path());
                index.trials.configure(true, false);
                let mut locations = Locations::default();
                // A guided confirmation pins the same policy, suite and reference
                // and binds the old candidate separately from the current one.
                let fixed = inputs.confirmed.map(|pins| {
                    let mut old = pins.clone();
                    old[3] = confirmed.clone().unwrap_or_default();
                    old
                });
                let report = compare::compare(
                    inputs.suite,
                    inputs.policy,
                    inputs.reference,
                    &dir,
                    compare::Options {
                        parallel: inputs.parallel,
                        redact_logs: inputs.private,
                        sample: inputs.sample,
                        preview_case: inputs.preview_case,
                        confirmed: fixed.as_ref(),
                        originals: inputs.originals,
                        confirmed_run: confirmed.as_deref(),
                        locations: Some(&mut locations),
                        ..Default::default()
                    },
                    |o| index.observe(&o, false).map_err(error::output),
                )
                .map_err(|e| {
                    if e.object == Some("--cand") {
                        let cause = if e.code == Code::Missing {
                            Cause::PreviousMissing
                        } else {
                            Cause::PreviousInvalid
                        };
                        e.because(cause).object("--previous-run")
                    } else {
                        e
                    }
                })?;
                eligible(&report).map_err(|e| e.object("--previous-run"))?;
                let raw = storage::json(&report).map_err(error::output)?;
                let digest = storage::sha(&raw);
                require(
                    !ci::Build::requires_live_recheck(&dir.join("run.json"), &report, &digest),
                    Code::BaselineChanged,
                    "带构建标识的旧候选须在 ci 中现场复验",
                )
                .map_err(|e| e.because(Cause::BuildBound).object("--previous-run"))?;
                let audit = index.attachments(&raw).map_err(error::output)?;
                let trial = index
                    .trials
                    .finish(&report, &raw)
                    .map_err(error::output)?
                    .ok_or_else(|| Code::Schema.err("缺少历史试算"))?;
                output.write("previous-attachments.json", &audit)?;
                output.write("previous-explain.json", &trial)?;
                let recomputed = Some(Recomputed {
                    attachments_sha256: storage::sha(&audit),
                    explain_sha256: storage::sha(&trial),
                    locations,
                    supporting: crate::evidence::Prior {
                        trials: index
                            .trials
                            .doc
                            .take()
                            .ok_or_else(|| Code::Schema.err("缺少历史试算"))?,
                        attachments: index.audit.summary(),
                    },
                    facts: index.audit.facts,
                });
                Ok(Baseline {
                    report,
                    raw,
                    digest,
                    recomputed,
                })
            }
        }
    }
}
