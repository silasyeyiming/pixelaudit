//! A CI verdict is only issued after the executable pinned by the caller
//! has been run by this process. A manifest from pack/compare is insufficient.
use crate::{
    AnswerVersion, Compare, Preview,
    analysis::Counts,
    capture::{self, Job, Record, Source},
    error::{self, Cause, Code, Result, require},
    format::{Kind, MAX_JSON, Policy, Suite, token, valid_hash},
    report::{Report, Status},
    storage,
};
use clap::Args;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::BTreeSet,
    env,
    path::{Path, PathBuf},
};

#[derive(Args)]
pub struct Ci {
    #[arg(long)]
    suite: PathBuf,
    #[arg(long)]
    policy: PathBuf,
    #[arg(long = "ref")]
    reference: PathBuf,
    #[arg(long)]
    images: PathBuf,
    #[command(flatten)]
    source: Source,
    /// 由当前构建步骤独立提供的可执行文件 SHA-256
    #[arg(long)]
    program_sha256: String,
    /// 完整的 Git 提交哈希
    #[arg(long)]
    revision: String,
    /// 每次任务唯一，Actions 中使用 RUN_ID.RUN_ATTEMPT.步骤名
    #[arg(long)]
    job_id: String,
    /// 上次 ci 生成的 report.json，需同目录 build.json
    #[arg(long)]
    previous: Option<PathBuf>,
    #[arg(short, long)]
    out: PathBuf,
    #[arg(long)]
    no_html: bool,
    /// --json=2 查询脱敏证据。裸 --json 保持原输出
    #[arg(long, num_args=0..=1, require_equals=true, value_parser=clap::value_parser!(u8).range(2..=2))]
    json: Option<Option<u8>>,
    /// --answer=3 只输出脱敏的本次构建摘要或结构化错误。完整报告和构建凭据留在新目录
    #[arg(long, require_equals = true, value_parser = answer_version, conflicts_with = "json")]
    pub answer: Option<AnswerVersion>,
}
fn answer_version(raw: &str) -> std::result::Result<AnswerVersion, &'static str> {
    if raw == "3" {
        Ok(AnswerVersion::Three)
    } else {
        Err("ci 仅支持 --answer=3")
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Build {
    format: String,
    report_sha256: String,
    ref_sha256: String,
    policy_sha256: String,
    previous_build_sha256: Option<String>,
    changes_sha256: Option<String>,
    pub capture: Record,
}
fn valid_job(j: &Job) -> bool {
    matches!(j.revision.len(), 40 | 64)
        && !j.revision.bytes().all(|b| b == b'0')
        && j.revision
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        && token(&j.job_id, 64)
}
fn check_env(job: &Job) -> Result<()> {
    require(
        valid_job(job),
        Code::Schema,
        "请提供完整的小写提交哈希及独立任务标识",
    )
    .map_err(|e| {
        e.because(if token(&job.job_id, 64) {
            Cause::RevisionMismatch
        } else {
            Cause::JobMismatch
        })
    })?;
    if env::var("GITHUB_ACTIONS").as_deref() == Ok("true") {
        let read = |key: &'static str| {
            env::var(key).map_err(|_| {
                Code::Missing
                    .err("缺少 Actions 运行上下文")
                    .because(if key == "GITHUB_SHA" {
                        Cause::RevisionMismatch
                    } else {
                        Cause::JobMismatch
                    })
                    .object(key)
            })
        };
        let id = read("GITHUB_RUN_ID")?;
        let attempt = read("GITHUB_RUN_ATTEMPT")?;
        let required = format!("{id}.{attempt}.");
        require(
            job.revision == read("GITHUB_SHA")?,
            Code::Hash,
            "提交与 Actions 上下文不一致",
        )
        .map_err(|e| e.because(Cause::RevisionMismatch))?;
        require(
            !id.is_empty()
                && !attempt.is_empty()
                && job
                    .job_id
                    .strip_prefix(&required)
                    .is_some_and(|s| token(s, 64)),
            Code::Hash,
            "任务标识与 Actions 上下文不一致",
        )
        .map_err(|e| e.because(Cause::JobMismatch))?;
    }
    Ok(())
}
impl Build {
    pub fn requires_live_recheck(path: &Path, report: &Report, digest: &str) -> bool {
        if report.scope != Kind::Captured {
            return false;
        }
        if capture::Identity::is_ci_run_id(&report.cand_id) {
            return true;
        }
        // A renamed candidate still belongs to its archived build. The mere
        // presence of an unrelated build.json says nothing about this report.
        storage::read_json::<Self>(&path.with_file_name("build.json")).is_ok_and(|(b, _)| {
            b.format == "pixelaudit.build/1"
                && b.capture.identity.job.is_some()
                && (b.report_sha256 == digest
                    || (b.capture.run_sha256 == report.cand_sha256
                        && b.capture.identity.suite_sha256 == report.suite_sha256))
        })
    }

    pub fn job(&self) -> &Job {
        self.capture.identity.job.as_ref().expect("validated job")
    }
    fn verify(&self, r: &Report, digest: &str) -> Result<()> {
        let i = &self.capture.identity;
        let mut challenges = BTreeSet::new();
        require(
            self.format == "pixelaudit.build/1"
                && r.scope == Kind::Captured
                && self.report_sha256 == digest
                && self.policy_sha256 == r.policy_sha256
                && self.ref_sha256 == r.ref_sha256
                && i.suite_sha256 == r.suite_sha256
                && i.job.as_ref().is_some_and(valid_job)
                && valid_hash(&i.program_sha256)
                && self.capture.run_sha256 == r.cand_sha256
                && i.run_id()? == r.cand_id
                && self
                    .previous_build_sha256
                    .as_ref()
                    .is_none_or(|h| valid_hash(h))
                && self.changes_sha256.as_ref().is_none_or(|h| valid_hash(h))
                && self.previous_build_sha256.is_some() == self.changes_sha256.is_some()
                && i.cases.len() == r.cases.len()
                && i.cases.iter().zip(&r.cases).all(|(a, b)| {
                    a.id == b.id
                        && valid_hash(&a.source_sha256)
                        && valid_hash(&a.model_input_sha256)
                        && valid_hash(&a.challenge)
                        && challenges.insert(&a.challenge)
                }),
            Code::Hash,
            "构建、候选采集与报告未绑定",
        )
    }
    fn previous(
        path: &Path,
        r: &Report,
        digest: &str,
        job: &Job,
    ) -> Result<(String, BTreeSet<String>)> {
        let (old, hash) =
            storage::read_json::<Self>(&path.with_file_name("build.json")).map_err(|e| {
                Code::BaselineChanged
                    .err("CI 复验必须提供同次归档的 report.json 和 build.json")
                    .because(if e.code == Code::Missing {
                        Cause::PreviousBuildMissing
                    } else {
                        Cause::PreviousBuildMismatch
                    })
            })?;
        old.verify(r, digest).map_err(|_| {
            Code::BaselineChanged
                .err("历史构建与报告不匹配")
                .because(Cause::PreviousBuildMismatch)
        })?;
        // report.json and build.json suffice. If the archive also carries
        // the previous recheck's changes, don't trust a mixed set of files.
        let attached = path.with_file_name("changes.json");
        let matches = match std::fs::symlink_metadata(&attached) {
            Ok(_) => old.changes_sha256.as_ref().is_some_and(|expected| {
                storage::open_file(&attached)
                    .and_then(|f| storage::bounded(f, MAX_JSON))
                    .is_ok_and(|bytes| storage::sha(&bytes) == *expected)
            }),
            Err(e) => e.kind() == std::io::ErrorKind::NotFound,
        };
        require(matches, Code::BaselineChanged, "历史复验记录与构建不匹配")
            .map_err(|e| e.because(Cause::PreviousChangesMismatch))?;
        require(
            old.job().job_id != job.job_id,
            Code::BaselineChanged,
            "CI 复验必须来自新的任务及本次现场采集",
        )
        .map_err(|e| e.because(Cause::JobReused))?;
        let challenges = old
            .capture
            .identity
            .cases
            .into_iter()
            .map(|c| c.challenge)
            .collect();
        Ok((hash, challenges))
    }
    pub fn finish(&mut self, r: &Report, bytes: &[u8], changes: Option<&[u8]>) -> Result<()> {
        self.report_sha256 = storage::sha(bytes);
        self.changes_sha256 = changes.map(storage::sha);
        self.verify(r, &self.report_sha256)
            .map_err(|e| e.because(Cause::BuildMismatch))
    }
}

/// Only called after finish checked the same report and capture. main emits
/// this projection after the whole output directory has been committed.
pub fn answer(build: &Build, report: &Report) -> Result<Value> {
    let build_sha256 = storage::sha(&storage::json(build).map_err(error::output)?);
    let identity = &build.capture.identity;
    let job = build.job();
    let next = match report.status {
        Status::Pass => "独立核对本次提交、任务、程序摘要及输出文件，按本次构建的门禁规则处理。",
        Status::Diff => {
            "暂停放行。按 report.json 核对差异，用新的任务和本次构建程序执行 ci --previous 现场复验。"
        }
        Status::Incomplete | Status::Skip => {
            "暂停放行。补齐缺失的证据，用新的任务重跑 ci。缺证报告不能作 --previous。"
        }
    };
    Ok(json!({
        "format":"pixelaudit.answer/3","command":"ci","redacted":true,
        "operation_status":"OK","status":report.status,"exit_code":report.exit_code,
        "decision":if report.status==Status::Pass {"PASS_IN_SCOPE"} else {"HOLD"},
        "engine_version":report.engine_version,"scope":report.scope,"mode":report.mode,
        "summary":Counts::from_report(report),
        "checks":{"current":"LIVE_CANDIDATE","build":"LIVE_VERIFIED",
            "history":if build.previous_build_sha256.is_some() {"REPORT_ONLY"} else {"NONE"},
            "within_side_continuity":"NOT_CHECKED","model_effect":"NOT_CHECKED","propagation":"NOT_CHECKED"},
        "report_sha256":build.report_sha256,"build_sha256":build_sha256,
        "suite_sha256":identity.suite_sha256,"policy_sha256":build.policy_sha256,"ref_sha256":build.ref_sha256,
        "previous_build_sha256":build.previous_build_sha256,"changes_sha256":build.changes_sha256,
        "revision":job.revision,"job_id_sha256":storage::sha(job.job_id.as_bytes()),"program_sha256":identity.program_sha256,
        "scope_note":"本次执行了摘要绑定的候选程序，核对了采集、任务和报告。历史最多核对旧报告及构建绑定，未重跑旧程序。构建来源须独立确认，归档不能放行其他任务。",
        "next_step":next
    }))
}

impl Ci {
    pub fn run(mut self) -> Result<u8> {
        let job = Job {
            revision: self.revision,
            job_id: self.job_id,
        };
        check_env(&job)?;
        let (spec, suite_sha256) =
            storage::read_json::<Suite>(&self.suite).map_err(|e| e.object("--suite"))?;
        spec.validate().map_err(|e| e.object("--suite"))?;
        let (policy, policy_sha256) =
            storage::read_json::<Policy>(&self.policy).map_err(|e| e.object("--policy"))?;
        policy.validate(&spec).map_err(|e| e.object("--policy"))?;
        if (policy.schema > 1 || spec.cases.iter().any(|c| c.jpeg.is_some()))
            && (self.answer.is_some() || self.json == Some(None))
        {
            return Err(crate::machine::unsupported());
        }
        let ref_sha256 = capture::fingerprint(&self.reference.join("run.json"))
            .map_err(|e| e.object("--ref"))?;
        // The destination check resolves the image directory too. Preserve
        // the source flag when a missing input would otherwise be anonymous.
        storage::Root::open(&self.images).map_err(|e| e.object("--images"))?;
        let temp = tempfile::Builder::new()
            .prefix("pa-ci-")
            .tempdir()
            .map_err(|e| error::output(e).object("temporary-directory"))?;
        let candidate = temp.path().join("candidate");
        // Preflight the final destination before launching any user program.
        storage::check_destination(&self.out, &[&self.reference, &self.images])?;
        let mut previous_build_sha256 = None;
        let mut challenges = BTreeSet::new();
        let previous = self
            .previous
            .map(|path| -> Result<crate::history::Request> {
                let old = crate::history::Baseline::archived(&path, None)?;
                let r = &old.report;
                require(
                    r.suite_sha256 == suite_sha256,
                    Code::BaselineChanged,
                    "历史套件不符，请找回原套件",
                )
                .map_err(|e| e.because(Cause::SuiteChanged))?;
                require(
                    r.policy_sha256 == policy_sha256,
                    Code::BaselineChanged,
                    "历史策略不符，请找回原策略",
                )
                .map_err(|e| e.because(Cause::PolicyChanged))?;
                require(
                    r.ref_sha256 == ref_sha256,
                    Code::BaselineChanged,
                    "历史参考不符，请找回原参考目录或批准新基线",
                )
                .map_err(|e| e.because(Cause::ReferenceChanged))?;
                let (hash, seen) = Build::previous(&path, r, &old.digest, &job)?;
                previous_build_sha256 = Some(hash);
                challenges = seen;
                Ok(crate::history::Request::VerifiedBuild(Box::new(old)))
            })
            .transpose()?;
        if self.answer.is_some() || self.json == Some(Some(2)) {
            self.source.quiet();
        }
        let capture = capture::run(
            &self.suite,
            &self.images,
            &self.source,
            &candidate,
            Some((job, &self.program_sha256)),
        )
        .map_err(|e| {
            if self.answer.is_some() || self.json == Some(Some(2)) {
                e.capture("cand")
            } else {
                e
            }
        })?;
        require(
            capture
                .identity
                .cases
                .iter()
                .all(|c| !challenges.contains(&c.challenge)),
            Code::BaselineChanged,
            "CI 复验必须来自新的任务及本次现场采集",
        )
        .map_err(|e| e.because(Cause::ChallengeReused))?;
        let build = Build {
            format: "pixelaudit.build/1".into(),
            report_sha256: String::new(),
            ref_sha256,
            policy_sha256,
            previous_build_sha256,
            changes_sha256: None,
            capture,
        };
        let compare = Compare {
            parallel: Default::default(),
            summary: false,
            answer: self.answer,
            handoff: false,
            suite: Some(self.suite),
            policy: Some(self.policy),
            reference: Some(self.reference),
            candidate: Some(candidate),
            batch: None,
            originals: None,
            out: self.out,
            no_html: self.no_html,
            json: self.json,
            agent: false,
            explain: false,
            sample: None,
            confirmed: None,
            preview: Preview::None,
            preview_case: None,
            preview_budget_mib: None,
        };
        crate::run_compare(compare, previous, Some(build))
    }
}
