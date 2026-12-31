//! Offline handover. Read only fixed members of the pinned result directory.
mod document;
mod evidence;
mod trials;
use crate::{
    audit::Audit,
    error::{Code, Result},
    format::{MAX_JSON, valid_hash},
    report::{Report, Status},
    review,
    storage::{self, Root},
};
use serde_json::{Value, json};
use std::path::PathBuf;

#[derive(clap::Args)]
pub struct Inspect {
    /// --json=2 统一查阅脱敏分组与逐阶段事实
    #[arg(long, require_equals=true, conflicts_with_all=["agent","summary","answer"], value_parser=clap::value_parser!(u8).range(2..=2))]
    pub json: Option<u8>,
    /// 只读验包后按组查看。定点 --sample 或续页 --cursor 均需 --expect
    #[arg(long, conflicts_with_all=["answer","agent","after","all"])]
    pub summary: bool,
    /// 使用 --summary 返回的游标，保持相同的索引摘要与历史核验范围
    #[arg(long, conflicts_with_all=["sample","all","after"])]
    pub cursor: Option<String>,
    /// --answer=3 分列阶段事实，--answer=2 只读含 evidence/2 的批次或短答目录。旧式移交用 --agent。不重读原件
    #[arg(long, require_equals=true, value_parser=answer_version, conflicts_with="agent")]
    pub answer: Option<crate::AnswerVersion>,
    /// 从上一页末条原序号后续查。要求同一 review 摘要和适用的旧报告
    #[arg(long, requires="expect", conflicts_with_all=["sample","all"])]
    pub after: Option<usize>,
    /// 整份结果目录，须含 review.json 及所依赖的原文
    pub dir: PathBuf,
    /// 查看原始样本序号（从 1 起），保留全批决定
    #[arg(long, conflicts_with = "all")]
    pub sample: Option<usize>,
    /// 返回全部样本，含正常项
    #[arg(long)]
    pub all: bool,
    /// 输出 pixelaudit.inspect/1
    #[arg(long)]
    pub agent: bool,
    /// 对照旧 report.json 原文核验复验变化
    #[arg(long)]
    pub previous: Option<PathBuf>,
    /// 对照独立保存的 review.json SHA-256
    #[arg(long)]
    pub expect: Option<String>,
}

fn answer_version(raw: &str) -> std::result::Result<crate::AnswerVersion, &'static str> {
    if raw == "3" {
        Ok(crate::AnswerVersion::Three)
    } else if raw == "2" {
        Ok(crate::AnswerVersion::Two)
    } else {
        Err("inspect 支持 --answer=2 或 --answer=3")
    }
}

type Read<T> = std::result::Result<T, &'static str>;
const FORMAT: &str = "pixelaudit.inspect/1";
const NOTE: &str = "核对判定所需 JSON。交接班报核验见 brief_status，不核对 HTML 和无关附件。独立摘要只能绑定所收字节，不证明发行人、原始采集或当前构建。此次不重读实物，不能用作新 CI 放行。";

// The public reason remains stable across inspect/1 and both answer formats.
// A damaged bound member cannot be repaired with a different --previous.
pub(crate) fn history_member(tag: &str) -> Option<(&'static str, &'static str)> {
    let file = match tag {
        "PACKED_PREVIOUS" => "previous.json",
        "PACKED_ATTACHMENTS" => "previous-attachments.json",
        "PACKED_EXPLAIN" => "previous-explain.json",
        "EXTRA_PREVIOUS" => return Some(("UNEXPECTED_PREVIOUS", "previous.json")),
        _ => return None,
    };
    Some(("PREVIOUS_MISMATCH", file))
}

fn public_reason(tag: &str) -> &str {
    history_member(tag).map_or(tag, |(code, _)| code)
}

pub(crate) fn recovery(code: &str) -> &'static str {
    match code {
        "BRIEF_MISMATCH" => "PixelAudit.md 与判定材料不符，请重新导出整份交接。",
        "INVALID_ARGUMENT" => {
            "指定结果目录，--sample N 与 --all 二选一，--expect 需独立保存的 SHA-256。"
        }
        "BUILD_REQUIRED" => "当前任务要求现场构建，请使用 pixelaudit ci。",
        "MISSING_INDEX" => {
            "缺少 review.json。旧版请打开 index.html。需新索引请从原始快照用同一受支持版本重新比较，复验须重建同版基线。"
        }
        "INVALID_INDEX" | "UNSUPPORTED_VERSION" => {
            "请用对应的可信旧版只读验包，或用本版从原始记录重建两轮结果。"
        }
        "EVIDENCE_MISMATCH" => "证据定位或历史材料不完整，请找回原输出目录并核对独立摘要。",
        "INDEX_MISMATCH" => "索引和正式材料不一致，请找回同批原始结果目录。",
        "EXPECT_MISMATCH" => "独立摘要与 review.json 不符，暂停使用并向交付人核实。",
        "CURSOR_RANGE" => "使用上一页的 next_after 原序号和相同的 review 摘要。",
        "HISTORY_REQUIRED" => {
            "复验续页须用 --previous 指定同一旧报告，另用 --expect 绑定 review 摘要。"
        }
        "EVIDENCE_REQUIRED" => {
            "此结果没有新版补充证据。用 inspect --agent 查原判定，或从原始记录重建。"
        }
        "SAMPLE_RANGE" => "--sample 必须是原报告中从 1 开始的序号。",
        "DUPLICATE_OR_MISSING_SAMPLE" => "样本序号重复、越界或缺失，重新取得同批完整材料。",
        "PACKED_PREVIOUS" => {
            "包内 previous.json 缺失、损坏或绑定不符。请找回同批完整目录并核对独立摘要，外部旧报告不能替代包内证据。"
        }
        "PACKED_ATTACHMENTS" => {
            "包内 previous-attachments.json 缺失或不符。请找回同批完整目录并核对独立摘要。"
        }
        "PACKED_EXPLAIN" => {
            "包内 previous-explain.json 缺失或不符。请找回同批完整目录并核对独立摘要。"
        }
        "EXTRA_PREVIOUS" => "普通比较目录混入了 previous.json。请找回同批完整目录并核对独立摘要。",
        "PREVIOUS_MISMATCH" => {
            "旧报告缺失、损坏或不是同一基线。请用 --previous 指定原复验所用的旧 report.json。"
        }
        "UNEXPECTED_PREVIOUS" => "这是普通比较，不能附加复验历史。请去掉 --previous。",
        "REPORT_MISMATCH" => "report.json 不可用、绑定不符或正式结论矛盾，请找回原文。",
        "ATTACHMENTS_MISMATCH" => "attachments.json 缺失、统计矛盾或混包，请找回原文。",
        "EXPLAIN_MISMATCH" => "explain.json 缺失、试算矛盾或混包，请找回原文。",
        "CHANGES_MISMATCH" => "changes.json 缺失、变化冲突或混包，请找回原文。",
        "BUILD_BOUND" => "该目录含构建关联，请按现场 CI 流程核验。",
        _ => "只读取同一结果目录的常规文件，请检查缺件、权限和链接。",
    }
}

pub fn error(reason: &str) -> u8 {
    crate::emit_agent(
        &json!({"format":FORMAT,"read_status":"ERROR","error":{"code":public_reason(reason),"next_step":recovery(reason)},
       "integrity":"UNVERIFIED","expectation":if reason=="EXPECT_MISMATCH"{"MISMATCH"}else{"UNVERIFIED"},
       "history":"UNVERIFIED","captures_rechecked":false,"status":null,"source_exit_code":null}),
        2,
    )
}

fn ensure(ok: bool, reason: &'static str) -> Read<()> {
    if ok { Ok(()) } else { Err(reason) }
}
fn bytes(root: &Root, name: &str) -> crate::error::Result<Vec<u8>> {
    storage::bounded(root.member(name)?, MAX_JSON)
}
fn absent(root: &Root, name: &str) -> bool {
    matches!(root.member(name),Err(e) if e.code==Code::Missing)
}
fn read_table(
    root: &Root,
    name: &str,
    pin: &Value,
    n: usize,
    reason: &'static str,
) -> Read<(Value, String)> {
    let raw = bytes(root, name).map_err(|_| reason)?;
    let sha = storage::sha(&raw);
    ensure(pin.as_str() == Some(&sha), reason)?;
    let mut doc = document::parse(&raw)
        .filter(Value::is_object)
        .ok_or(reason)?;
    ensure(document::order(&mut doc, n), "DUPLICATE_OR_MISSING_SAMPLE")?;
    Ok((doc, sha))
}
fn valid_changes(doc: &mut Value, r: &Report, hash: &str) -> bool {
    if !doc.as_object().is_some_and(|m| m.len() == 5)
        || doc["schema"] != 1
        || doc["current_sha256"] != hash
        || !doc["previous_sha256"]
            .as_str()
            .is_some_and(|h| valid_hash(h) && h != hash)
        || !doc["environment_changes"]
            .as_array()
            .is_some_and(|a| a.iter().all(Value::is_string))
    {
        return false;
    }
    let Some(rows) = doc["cases"].as_array_mut() else {
        return false;
    };
    rows.sort_unstable_by(|a, b| a["id"].as_str().cmp(&b["id"].as_str()));
    rows.len() == r.cases.len()
        && rows.iter().zip(&r.cases).all(|(change, c)| {
            change.as_object().is_some_and(|obj| obj.len() == 2)
                && change["id"] == c.id
                && matches!(
                    (change["change"].as_str(), c.status),
                    (Some("resolved" | "unchanged"), Status::Pass)
                        | (Some("persistent" | "new"), Status::Diff)
                        | (Some("unverified"), Status::Incomplete)
                )
        })
}

/// A detached old report is still supported. When the named report is in a
/// result directory, do not accept one that contradicts its adjacent index.
pub(crate) fn check_baseline_index(path: &std::path::Path, digest: &str) -> Result<()> {
    if path
        .file_name()
        .is_none_or(|n| !n.eq_ignore_ascii_case("report.json"))
    {
        return Ok(());
    }
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(std::path::Path::new("."));
    let bad = || Code::BaselineChanged.err("旧报告与同目录 review.json 不符，请核对旧交付");
    let root = Root::open(parent).map_err(|_| bad())?;
    match bytes(&root, "review.json") {
        Err(e) if e.code == Code::Missing => Ok(()),
        Ok(raw)
            if document::parse(&raw)
                .is_some_and(|j| j["format"] == review::FORMAT && j["report_sha256"] == digest) =>
        {
            Ok(())
        }
        _ => Err(bad()),
    }
}

impl Inspect {
    fn archived_changes(
        &self,
        root: &Root,
        review: &Value,
        r: &Report,
        hash: &str,
    ) -> Read<Option<(Value, String)>> {
        const BAD: &str = "CHANGES_MISMATCH";
        // A portable brief has a single source of truth. Do not accept a
        // second, potentially stale agent projection or a mismatched old copy.
        if !absent(root, crate::handoff::BRIEF) {
            ensure(absent(root, "handoff.json"), "BRIEF_MISMATCH")?;
            if review["command"] == "recheck" {
                let copied = bytes(root, "previous.json").map_err(|_| "PACKED_PREVIOUS")?;
                ensure(
                    review["previous_sha256"] == storage::sha(&copied),
                    "PACKED_PREVIOUS",
                )?;
            } else {
                ensure(absent(root, "previous.json"), "EXTRA_PREVIOUS")?;
            }
        }
        if review["command"] == "compare" {
            ensure(self.previous.is_none(), "UNEXPECTED_PREVIOUS")?;
            ensure(absent(root, "changes.json"), BAD)?;
            return Ok(None);
        }
        ensure(review["command"] == "recheck", BAD)?;
        let raw = bytes(root, "changes.json").map_err(|_| BAD)?;
        let digest = storage::sha(&raw);
        ensure(review["changes_sha256"] == digest, BAD)?;
        let mut doc = document::parse(&raw).filter(Value::is_object).ok_or(BAD)?;
        ensure(valid_changes(&mut doc, r, hash), BAD)?;
        Ok(Some((doc, digest)))
    }

    fn verify_previous(
        &self,
        changes: Option<&Value>,
        r: &Report,
        hash: &str,
    ) -> Read<Option<Report>> {
        const OLD: &str = "PREVIOUS_MISMATCH";
        if let (Some(path), Some(doc)) = (&self.previous, changes) {
            let (old, old_hash) = storage::read_json::<Report>(path).map_err(|_| OLD)?;
            ensure(
                doc["previous_sha256"] == old_hash
                    && !crate::ci::Build::requires_live_recheck(path, &old, &old_hash),
                OLD,
            )?;
            check_baseline_index(path, &old_hash).map_err(|_| OLD)?;
            let expected = r
                .changes_from(&old, old_hash, hash.into())
                .map_err(|_| OLD)?;
            ensure(*doc == json!(expected), "CHANGES_MISMATCH")?;
            Ok(Some(old))
        } else {
            Ok(None)
        }
    }

    pub(crate) fn read(&self, compose: Option<&mut String>) -> Read<(Value, u8)> {
        ensure(
            std::env::var("PIXELAUDIT_REQUIRE_BUILD").as_deref() != Ok("1"),
            "BUILD_REQUIRED",
        )?;
        let root = Root::open(&self.dir.components().collect::<PathBuf>())
            .map_err(|_| "DIRECTORY_READ")?;
        ensure(absent(&root, "build.json"), "BUILD_BOUND")?;
        let raw = bytes(&root, "review.json").map_err(|e| {
            if e.code == Code::Missing {
                "MISSING_INDEX"
            } else {
                "INVALID_INDEX"
            }
        })?;
        let digest = storage::sha(&raw);
        if let Some(pin) = &self.expect {
            ensure(valid_hash(&pin.to_ascii_lowercase()), "INVALID_ARGUMENT")?;
            ensure(pin.eq_ignore_ascii_case(&digest), "EXPECT_MISMATCH")?;
        }
        let mut index = document::parse(&raw)
            .filter(Value::is_object)
            .ok_or("INVALID_INDEX")?;
        ensure(
            index["format"] == review::FORMAT && index["engine_version"] == crate::format::ENGINE,
            "UNSUPPORTED_VERSION",
        )?;
        let (r, hash) = {
            let report = bytes(&root, "report.json").map_err(|_| "REPORT_MISMATCH")?;
            let hash = storage::sha(&report);
            ensure(index["report_sha256"] == hash, "REPORT_MISMATCH")?;
            let r: Report = storage::parse(&report).map_err(|_| "REPORT_MISMATCH")?;
            r.validate_export().map_err(|_| "REPORT_MISMATCH")?;
            (r, hash)
        };
        let n = r.cases.len();
        ensure(
            document::order(&mut index, n),
            "DUPLICATE_OR_MISSING_SAMPLE",
        )?;
        ensure(
            self.sample.is_none_or(|i| (1..=n).contains(&i)),
            "SAMPLE_RANGE",
        )?;
        let (files, file_digest) = read_table(
            &root,
            "attachments.json",
            &index["attachments_sha256"],
            n,
            "ATTACHMENTS_MISMATCH",
        )?;
        let audit =
            Audit::restore(&files, file_digest, &r, &hash).map_err(|_| "ATTACHMENTS_MISMATCH")?;
        let trial = if index["trials"] == "EXECUTED" {
            let pair = read_table(
                &root,
                "explain.json",
                &index["explain_sha256"],
                n,
                "EXPLAIN_MISMATCH",
            )?;
            ensure(
                trials::valid(&pair.0, &r, &hash, &files),
                "EXPLAIN_MISMATCH",
            )?;
            Some(pair)
        } else {
            ensure(
                index["trials"] == "NOT_RUN" && absent(&root, "explain.json"),
                "EXPLAIN_MISMATCH",
            )?;
            None
        };
        drop(files);
        let changes = self.archived_changes(&root, &index, &r, &hash)?;
        let evidence = evidence::validate(
            &root,
            &mut index,
            &r,
            changes.as_ref().map(|x| &x.0),
            &audit,
            trial.as_ref().map(|x| &x.0),
        )?;
        // Validate the bound copy first, even when the caller names that
        // very file as the external report or supplies a correct backup.
        let previous = self.verify_previous(changes.as_ref().map(|x| &x.0), &r, &hash)?;
        let history = match (&changes, &previous) {
            (None, _) => "NOT_APPLICABLE",
            (Some(_), None) => "UNVERIFIED",
            (Some(_), Some(_)) => "VERIFIED",
        };
        let mut expected = review::project(
            &r,
            review::Sources {
                report_sha256: &hash,
                audit: &audit,
                trials: trial.as_ref().map(|(v, h)| (v, h.as_str())),
                changes: changes.as_ref().map(|(v, h)| (v, h.as_str())),
            },
        );
        if index["ticket"] != expected["ticket"]
            && index["ticket"] == review::legacy_ticket(&r, &expected)
        {
            index["ticket"] = expected["ticket"].clone();
        }
        ensure(document::matches(&index, &expected), "INDEX_MISMATCH")?;
        drop(index);
        let obj = expected.as_object_mut().unwrap();
        obj.remove("exit_code");
        if history == "UNVERIFIED" {
            obj.remove("changes");
            obj.remove("environment_change_count");
        }
        let mut rows = std::mem::take(obj.get_mut("cases").unwrap().as_array_mut().unwrap());
        expected["source_hashes"] = json!({"suite":r.suite_sha256,"policy":r.policy_sha256,
            "ref":r.ref_sha256,"cand":r.cand_sha256});
        if let Some(old) = &previous {
            expected["source_hashes"]["previous_cand"] = json!(old.cand_sha256);
            for (row, c) in rows.iter_mut().zip(&old.cases) {
                row["previous_status"] = json!(c.status);
            }
        }
        expected["review_sha256"] = json!(digest);
        let proof = evidence
            .as_ref()
            .map(|packet| &packet.doc)
            .unwrap_or(&Value::Null);
        let present = !absent(&root, crate::handoff::BRIEF);
        if (present && history != "UNVERIFIED") || compose.is_some() {
            let canonical = crate::handoff::render(&expected, &rows, &r, previous.as_ref(), proof);
            if present {
                let brief = bytes(&root, crate::handoff::BRIEF).map_err(|_| "BRIEF_MISMATCH")?;
                ensure(brief == canonical.as_bytes(), "BRIEF_MISMATCH")?;
            }
            if let Some(dest) = compose {
                *dest = canonical;
            }
        }
        expected["brief_status"] = json!(if !present {
            "NOT_PROVIDED"
        } else if history == "UNVERIFIED" {
            "UNVERIFIED"
        } else {
            "MATCH"
        });
        if self.json.is_none()
            && (self.agent || self.answer.is_some() || self.summary)
            && crate::machine::extended(&r)
        {
            return Err("EXTENDED_POLICY");
        }
        if self.json.is_some() || self.answer.is_some() || self.summary {
            let facts = evidence.ok_or("EVIDENCE_REQUIRED")?;
            let exit_code = r.exit_code;
            expected["evidence_sha256"] = json!(facts.digest);
            expected["cases"] = Value::Array(rows);
            let input = crate::facts::Input {
                command: "inspect",
                report: &r,
                previous: previous.as_ref(),
                review: &expected,
                review_sha256: &digest,
                evidence: &facts.doc,
                prior: facts.prior.as_ref().filter(|_| previous.is_some()),
            };
            let query = crate::facts::Query {
                sample: self.sample,
                all: self.all,
                after: self.after,
                pinned: self.expect.is_some(),
            };
            let doc = if self.json.is_some() {
                crate::machine::project(&input, query, self.cursor.as_deref())?
            } else if self.summary {
                crate::summary::project(
                    &input,
                    crate::summary::Query {
                        sample: self.sample,
                        cursor: self.cursor.as_deref(),
                        pinned: self.expect.is_some(),
                    },
                )?
            } else if self.answer == Some(crate::AnswerVersion::Three) {
                crate::answer3::project(&input, query)?
            } else {
                input.project(query)?
            };
            return Ok((doc, exit_code));
        }
        if let Some(i) = self.sample {
            rows = vec![rows.swap_remove(i - 1)];
        } else if !self.all {
            rows.clear();
        }
        if history == "UNVERIFIED" {
            for row in &mut rows {
                row.as_object_mut().unwrap().remove("change");
            }
        }
        if !self.agent {
            for row in &mut rows {
                let n = row["sample"].as_u64().ok_or("SAMPLE_RANGE")? as usize;
                row["stage_note"] = json!(crate::answer3::note(
                    &r,
                    previous.as_ref(),
                    proof,
                    &row["attachments"],
                    n - 1
                ));
            }
        }
        expected["cases"] = Value::Array(rows);
        expected["format"] = json!(FORMAT);
        expected["source_exit_code"] = json!(r.exit_code);
        expected["read_status"] = json!("OK");
        expected["integrity"] = json!("MATCH");
        expected["expectation"] = json!(if self.expect.is_some() {
            "MATCH"
        } else {
            "NOT_PROVIDED"
        });
        expected["history"] = json!(history);
        expected["captures_rechecked"] = json!(false);
        expected["read_note"] = json!(format!("{}{NOTE}", crate::agent::scope_limit(&r)));
        Ok((expected, r.exit_code))
    }

    pub fn run(self) -> Result<u8> {
        if self.json.is_none()
            && ((self.cursor.is_some() && !self.summary)
                || (self.after.is_some() && self.answer.is_none()))
        {
            return Ok(crate::emit_agent(
                &crate::summary::read_failure("INVALID_ARGUMENT"),
                2,
            ));
        }
        let (v, code) = match self.read(None) {
            Err("EXTENDED_POLICY") => return Ok(crate::machine::legacy_error(Some("inspect"))),
            Err(e) if self.json.is_some() => {
                return Ok(crate::emit_agent(&crate::machine::read_failure(e), 2));
            }
            Ok(ok) => ok,
            Err(e) if self.summary => {
                return Ok(crate::emit_agent(&crate::summary::read_failure(e), 2));
            }
            Err(e) if self.answer == Some(crate::AnswerVersion::Three) => {
                return Ok(crate::emit_agent(&crate::recovery::read_failure(e), 2));
            }
            Err(e) if self.answer.is_some() => {
                let code = public_reason(e);
                let mut out = crate::answer2::failure("inspect", code, code, None);
                if code != e {
                    out["next_step"] = json!(recovery(e));
                }
                return Ok(crate::emit_agent(&out, 2));
            }
            Err(e) if self.agent => return Ok(error(e)),
            Err(e) => {
                let error = Code::Schema.err(format!("{} · {}", public_reason(e), recovery(e)));
                return Err(if e == "UNSUPPORTED_VERSION" {
                    error.because(crate::error::Cause::UnsupportedVersion)
                } else {
                    error
                });
            }
        };
        if self.json.is_some() || self.agent || self.answer.is_some() || self.summary {
            return Ok(crate::emit_agent(&v, code));
        }
        human(&v, code)?;
        Ok(code)
    }
}

fn human(v: &Value, code: u8) -> Result<()> {
    use std::io::Write;
    let mut out = std::io::stdout().lock();
    let label = |x: &Value| x.as_str().unwrap_or("—").to_owned();
    writeln!(
        out,
        "材料核对 MATCH · 外部摘要 {} · 历史 {} · 班报 {} · 源报告 {} · 源退出码 {code}",
        label(&v["expectation"]),
        label(&v["history"]),
        label(&v["brief_status"]),
        label(&v["status"])
    )?;
    writeln!(
        out,
        "{NOTE}\n范围 {} · 同端连续性、跨阶段传播和模型效果均未核。\n{}",
        label(&v["scope"]),
        label(&v["ticket"])
    )?;
    if v["history"] == "UNVERIFIED" {
        writeln!(out, "未核历史。核实变化请补 --previous 旧报告原文。")?;
    }
    if let Some(changes) = v.get("changes") {
        writeln!(out, "复验变化 {changes}")?;
    }
    if let Some(rows) = v["cases"].as_array() {
        for row in rows {
            writeln!(
                out,
                "#{}  {} · 首差 {} · 最终输入 {} · {}",
                row["sample"],
                label(&row["status"]),
                label(&row["first_diff"]),
                label(&row["final_input"]),
                label(&row["next_step"])
            )?;
            writeln!(out, "  {}", label(&row["stage_note"]))?;
            if let Some(change) = row.get("change") {
                writeln!(out, "  变化 {}", label(change))?;
            }
            if row["original"].is_object() {
                writeln!(out, "  原件 {}", row["original"])?;
            }
            for side in ["ref", "cand"] {
                let a = &row["attachments"][side];
                writeln!(
                    out,
                    "  {side} 附件 已核 {}/{}，失败 {}，未声明 {}，未核 {}，缺口 {}",
                    a["verified"],
                    a["declared"],
                    a["failed"],
                    a["absent"],
                    a["unchecked"],
                    a["gaps"]
                )?;
            }
            for stage in crate::format::STAGES {
                let d = &row["stages"][stage.name()];
                write!(
                    out,
                    "  {} · {} · 数值 {}",
                    stage.name(),
                    label(&d["status"]),
                    label(&d["numeric"])
                )?;
                if d["codes"] != json!([]) {
                    write!(
                        out,
                        " · {} · ref={} cand={}",
                        d["codes"], d["ref_codes"], d["cand_codes"]
                    )?;
                }
                if let Some(m) = d.get("metrics") {
                    write!(
                        out,
                        " · 超差 {} 像素 / {} 标量 · 峰值 {} @ {}",
                        m["different_pixels"],
                        m["different_elements"],
                        m["max_abs"],
                        m["max_at_xyc"]
                    )?;
                }
                writeln!(out)?;
            }
            if let Some(t) = row.get("explain") {
                let f = &t["fp16"];
                let p = &t["padding"];
                writeln!(
                    out,
                    "  补边 {} · FP16 {} · 原超差 {} · 试算后不等 {} / 仍超差 {} · 残差峰值 {} @ {} · 区分力 {}",
                    label(&p["status"]),
                    label(&f["status"]),
                    f["original_different_elements"],
                    f["unequal_elements"],
                    f["different_elements"],
                    f["max_abs"],
                    f["max_at_xyc"],
                    f["informative"]
                )?;
            } else {
                writeln!(out, "  未执行试算")?;
            }
        }
    }
    writeln!(out, "{}\n{}", label(&v["convention"]), label(&v["limits"]))?;
    Ok(())
}
