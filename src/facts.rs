//! A bounded evidence view shared by direct, HTML and verified archive paths.
//! This module never opens a file. The verdict and changes are inputs, not
//! deductions from whichever rows fit on screen.
pub(crate) mod detail;
use crate::{
    analysis::Counts,
    error::Code,
    evidence::Prior,
    format::{Kind, STAGES},
    report::{Report, Status},
};
use serde_json::{Value, json};

pub struct Input<'a> {
    pub command: &'static str,
    pub report: &'a Report,
    pub previous: Option<&'a Report>,
    pub review: &'a Value,
    pub review_sha256: &'a str,
    pub evidence: &'a Value,
    pub prior: Option<&'a Prior>,
}

#[derive(Default)]
pub struct Query {
    pub sample: Option<usize>,
    pub all: bool,
    pub after: Option<usize>,
    pub pinned: bool,
}

fn attachment_counts(v: &Value) -> Value {
    let mut counts = v.clone();
    if let Some(map) = counts.as_object_mut() {
        map.remove("by_side");
    }
    counts
}

fn coverage(r: &Report) -> (Value, Value) {
    let mut comparable = json!({});
    let mut skipped = json!({});
    for key in STAGES {
        let stages = r.cases.iter().map(|case| case.stages.get(key));
        skipped[key.name()] = json!(stages.clone().filter(|d| d.status == Status::Skip).count());
        comparable[key.name()] = json!(stages.filter(|d| d.metrics.is_some()).count());
    }
    (comparable, skipped)
}

impl Input<'_> {
    pub(crate) fn history(&self) -> &'static str {
        if self.previous.is_some() {
            if self.prior.is_some() {
                "RECOMPUTED"
            } else {
                "REPORT_ONLY"
            }
        } else if self.review["command"] == "recheck" {
            "UNVERIFIED"
        } else {
            "NONE"
        }
    }
    fn directory(&self) -> &'static str {
        if self.command == "pair" {
            "report"
        } else {
            "."
        }
    }
    pub(crate) fn lookup(&self, key: &str, n: usize) -> Value {
        // Relative to the committed output root. Arguments are never assembled
        // from user-provided file names, IDs or untrusted archive strings.
        let mut cmd = vec![
            json!("pixelaudit"),
            json!("inspect"),
            json!(self.directory()),
            json!("--answer=2"),
            json!(key),
            json!(n.to_string()),
            json!("--expect"),
            json!(self.review_sha256),
        ];
        if self.previous.is_some() {
            cmd.extend([json!("--previous"), json!("previous.json")]);
        }
        Value::Array(cmd)
    }
    fn next(&self) -> String {
        let r = self.report;
        if self.history() == "UNVERIFIED" {
            return "历史未核，补 --previous 及同一 review 摘要再查变化。当前判定仍以本批为准。"
                .into();
        }
        if r.status == Status::Pass {
            if r.scope == Kind::Synthetic {
                return "只通过合成演示，需用真实采集记录另验。".into();
            }
            if self.evidence["current"]["mode"] == "LIVE_PAIR" {
                return "保留两端采集凭据，另验目标构建。".into();
            }
        }
        let action = &self.review["action"];
        let text = action["next_step"].as_str().unwrap_or_default();
        if let Some(sample) = action["sample"].as_u64() {
            let i = sample as usize - 1;
            let gaps = detail::gaps(&r.cases[i], &self.review["cases"][i], r.mode);
            // The next action is chosen by remediation priority. A separate
            // list sorted by stage may start with an unrelated side or issue.
            if let [gap] = gaps.as_slice() {
                let stage = gap["stage"].as_str().unwrap_or_default();
                let side = gap["side"].as_str().unwrap_or_default();
                return format!("#{sample} {side} {stage} · {text}");
            }
            return format!("#{sample} {text}");
        }
        text.into()
    }
    pub(crate) fn header(&self, query: &Query) -> Value {
        let r = self.report;
        let v = self.review;
        let read = self.command == "inspect";
        let decision = match (r.status, r.scope) {
            (Status::Pass, Kind::Synthetic) => "SYNTHETIC_ONLY",
            (Status::Pass, _) => "PASS_IN_SCOPE",
            _ => "HOLD",
        };
        let (comparable, skipped) = coverage(r);
        let mut out = json!({
            "command":self.command,"redacted":true,
            "status":r.status,"exit_code":r.exit_code,"decision":decision,
            "engine_version":r.engine_version,"scope":r.scope,"mode":r.mode,
            "target_wh":r.policy.target_wh,"atol":r.policy.atol,"rtol":r.policy.rtol,
            "summary":v["summary"],"errors":r.errors,"error_counts":v["error_counts"],
            "comparable":comparable,"skipped":skipped,
            "attachments":attachment_counts(&v["attachments"]),"originals":v["originals"],
            "checks":{"current":self.evidence["current"]["mode"],"history":self.history(),
                "archive":if read {"VERIFIED"} else {"NOT_RUN"},
                "build":"NOT_VERIFIED","within_side_continuity":"NOT_CHECKED",
                "trials":v["trials"]},
            "directory":self.directory(),"report_sha256":v["report_sha256"],
            "review_sha256":self.review_sha256,"evidence_sha256":v["evidence_sha256"],
            "scope_note":"仅核所列范围。摘要只绑定字节，不证明身份、采集、根因或责任端。试算不改判定，未核部署构建与同端连续性。",
            "where":"report.json cases[n-1]. evidence.json + attachments.json by sample n. [x,y,c] zero-based. uint8 exact. Earlier stages absent from both stages and skipped passed with zero peak.",
            "next_step":self.next()
        });
        if self.evidence["current"]["mode"] == "LIVE_PAIR" {
            out["checks"]["live_sources"] = json!(if r.cases.iter().any(|c| c.jpeg.is_some()) {
                "IMAGE_BY_CONTENT"
            } else {
                "PNG_BY_CONTENT"
            });
        }
        if read {
            out["read_status"] = json!("OK");
            out["expectation"] = json!(if query.pinned {
                "MATCH"
            } else {
                "NOT_PROVIDED"
            });
            out["captures_rechecked"] = json!(false);
            out["brief_status"] = v["brief_status"].clone();
            out["read_note"] =
                json!("只读归档，来源指原核验。未重读实物，不能替代现场复验或构建证明。");
        }
        if let Some(old) = self.previous {
            let (cmp, skip) = coverage(old);
            for k in [
                "previous_sha256",
                "changes_sha256",
                "changes",
                "environment_change_count",
            ] {
                out[k] = v[k].clone();
            }
            out["baseline"] = json!({"status":old.status,"summary":Counts::from_report(old),
                "comparable":cmp,"skipped":skip,"originals":crate::agent::originals(old),
                "attachments":self.prior.map(|p|attachment_counts(&p.attachments)),
                "where":"previous.json + changes.json: cases[n-1]"});
            if self.prior.is_none() {
                out["history_note"] = json!(
                    "仅旧报告，旧 ABI 码不标识具体字段，未记录的声明、非零数和首超差位置未知。"
                );
            }
        }
        if query.all {
            out["local_only"] = json!(
                "原始 ID、清单路径、数组和原件需另存。逐附件和完整试算见本地 JSON，原始数据不在短答中。"
            );
        }
        out
    }
}

/// Serde's ABI names, also used in policy documents and capture declarations.
pub fn expected(policy: &crate::format::Policy, stage: crate::format::Stage) -> [Value; 3] {
    let (dtype, layout, channels) = policy.abi(stage);
    [json!(dtype), json!(layout), json!(channels)]
}
