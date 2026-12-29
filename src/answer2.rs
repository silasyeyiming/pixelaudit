//! A bounded evidence view shared by direct, HTML and verified archive paths.
//! This module never opens a file. The verdict and changes are inputs, not
//! deductions from whichever rows fit on screen.
pub(crate) mod facts;
use crate::{
    analysis::Counts,
    answer,
    error::Code,
    evidence::Prior,
    format::{Kind, MAX_JSON, STAGES},
    inspect,
    report::{Report, Status},
};
use serde_json::{Value, json};

pub const FORMAT: &str = "pixelaudit.answer/2";
const MAX_ROWS: usize = 8;
const PAGE_BYTES: usize = 8192;
type Result<T> = std::result::Result<T, &'static str>;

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

pub fn failure(command: &str, code: &str, reason: &str, side: Option<&str>) -> Value {
    let mut out = answer::failure(command, code, reason, side);
    out["command"] = json!(command);
    out["format"] = json!(FORMAT);
    if command == "inspect" {
        out["read_status"] = json!("ERROR");
        out["next_step"] = json!(inspect::recovery(reason));
    }
    match reason {
        "UNSUPPORTED_VERSION" if command != "inspect" || code == "UNSUPPORTED_VERSION" => {
            out["next_step"] =
                json!("使用 --answer=2。旧归档请用对应的可信旧版只读验包，或从原始记录重建两轮。");
        }
        "BASELINE_CHANGED" => {
            out["next_step"] = json!(
                "核对套件、策略、原件、参考及跑次。旧版归档用对应的可信程序只读验包，或用本版从两轮原始记录重建。"
            );
        }
        _ => (),
    }
    out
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
            let gaps = facts::gaps(&r.cases[i], &self.review["cases"][i], r.mode);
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
            "format":FORMAT,"command":self.command,"redacted":true,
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
            out["checks"]["live_sources"] = json!("PNG_BY_CONTENT");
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

    fn focused(&self, i: usize) -> bool {
        self.report.cases[i].status != Status::Pass
            || (self.previous.is_some() && self.review["cases"][i]["change"] == "resolved")
    }

    fn page(&self, out: &mut Value, items: &[Value], total: usize, before: usize, selection: &str) {
        let remaining = total - before - items.len();
        let after = items
            .last()
            .and_then(|v| v["sample"].as_u64())
            .filter(|_| remaining > 0);
        let mut focus = json!({"selection":selection,"total":total,"before":before,
            "returned":items.len(),"remaining":remaining,"next_after":after,"items":items});
        if let Some(n) = after {
            if self.history() == "UNVERIFIED" {
                // The verified union can include earlier resolutions. Restart
                // with the previous report instead of mixing two focus sets.
                focus["restart_with_previous"] = json!(true);
                focus["next_after"] = Value::Null;
            } else {
                focus["next_argv"] = self.lookup("--after", n as usize);
            }
        }
        out["focus"] = focus;
    }

    pub fn project(&self, query: Query) -> Result<Value> {
        let n = self.report.cases.len();
        let mut out = self.header(&query);
        let focus: Vec<usize> = (0..n).filter(|&i| self.focused(i)).collect();
        out["focus_count"] = json!(focus.len());
        if let Some(sample) = query.sample {
            if !(1..=n).contains(&sample) {
                return Err("SAMPLE_RANGE");
            }
            self.page(&mut out, &[self.row(sample - 1)], 1, 0, "sample");
        } else if query.all {
            let mut rows = Vec::with_capacity(n);
            let mut size = 0;
            for i in 0..n {
                let row = self.row(i);
                size += encoded(&row)?;
                if size > MAX_JSON {
                    return Err("OUTPUT_LIMIT");
                }
                rows.push(row);
            }
            self.page(&mut out, &rows, n, 0, "all");
        } else {
            let mut before = 0;
            if let Some(after) = query.after {
                if !query.pinned {
                    return Err("INVALID_ARGUMENT");
                }
                if self.history() == "UNVERIFIED" {
                    return Err("HISTORY_REQUIRED");
                }
                before = focus
                    .binary_search(&after.checked_sub(1).ok_or("CURSOR_RANGE")?)
                    .map_err(|_| "CURSOR_RANGE")?
                    + 1;
                if before >= focus.len() {
                    return Err("CURSOR_RANGE");
                }
            }
            let mut rows = vec![];
            for &i in focus.iter().skip(before).take(MAX_ROWS) {
                rows.push(self.row(i));
                self.page(&mut out, &rows, focus.len(), before, "focus");
                if encoded(&out)? > PAGE_BYTES {
                    let row = rows.pop().unwrap();
                    if rows.is_empty() {
                        let omitted: Vec<_> = row
                            .as_object()
                            .unwrap()
                            .keys()
                            .filter(|k| k.as_str() != "sample")
                            .collect();
                        rows.push(json!({"sample":i+1,"index_only":true,"omitted":omitted,
                            "status":self.report.cases[i].status, "sample_argv":self.lookup("--sample",i+1)}));
                    }
                    break;
                }
            }
            self.page(&mut out, &rows, focus.len(), before, "focus");
            if encoded(&out)? > PAGE_BYTES {
                return Err("OUTPUT_LIMIT");
            }
            return Ok(out);
        }
        if encoded(&out)? > MAX_JSON {
            return Err("OUTPUT_LIMIT");
        }
        Ok(out)
    }
}

fn encoded(v: &Value) -> Result<usize> {
    serde_json::to_vec(v)
        .map(|b| b.len() + 1)
        .map_err(|_| "OUTPUT_WRITE")
}
