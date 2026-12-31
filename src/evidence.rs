//! Local lookup for the physical rows consumed by the engine. The records are
//! indexed BEFORE sorting by ID. Never reopen run.json or recalculate metrics here.
use crate::{
    analysis::Index,
    capture::Record,
    error::{Code, Result, require},
    history::Baseline,
    report::Report,
    storage,
};
use base64::{Engine, engine::general_purpose::STANDARD};
use serde_json::{Value, json};
use std::collections::BTreeMap;

#[derive(Default)]
pub struct Locations {
    pub suite: BTreeMap<String, usize>,
    pub reference: BTreeMap<String, usize>,
    pub candidate: BTreeMap<String, usize>,
    // Original manifest order, whitespace and number spelling are part of
    // their SHA-256 identities. These bytes stay in the local archive only.
    pub inputs: Option<[Vec<u8>; 2]>,
}

pub struct Prior {
    pub trials: Value,
    pub attachments: Value,
}

pub const FORMAT: &str = "pixelaudit.evidence/2";

fn source(hash: &str, id: &str, capture: Option<&Record>) -> Result<Value> {
    let mut entry = json!({"run_sha256":hash,"run_id":id});
    if let Some(rec) = capture {
        require(
            rec.run_sha256 == hash && rec.identity.run_id()? == id && rec.identity.job.is_none(),
            Code::Hash,
            "现场采集与核查记录不一致",
        )?;
        entry["capture_sha256"] = json!(storage::sha(&storage::json(rec)?));
        entry["program_sha256"] = json!(rec.identity.program_sha256);
        entry["identity"] = json!(rec.identity);
    }
    Ok(entry)
}

impl Locations {
    pub fn encode(
        &self,
        r: &Report,
        raw: &[u8],
        analysis: &Index<'_>,
        previous: Option<&Baseline>,
        live: Option<&[Record; 2]>,
    ) -> Result<Value> {
        let rebuilt = previous.and_then(|p| p.recomputed.as_ref());
        let mut history = json!({"mode":"NONE"});
        if let Some(old) = previous {
            history = json!({"mode":"REPORT_ONLY","report_sha256":old.digest,"run_sha256":old.report.cand_sha256,"originals_reread":false});
            if let Some(prior) = rebuilt {
                // Equal hashes are also required by changes_from. Match each
                // logical position as a guard against later changes to joining.
                require(
                    self.reference == prior.locations.reference
                        && self.suite == prior.locations.suite,
                    Code::BaselineChanged,
                    "历史参考或套件位置不符",
                )?;
                history["mode"] = json!("RECOMPUTED");
                history["attachments_sha256"] = json!(prior.attachments_sha256);
                history["explain_sha256"] = json!(prior.explain_sha256);
                history["originals_reread"] = json!(old.report.originals.is_some());
            }
        }
        let cases: Vec<Value> = r
            .cases
            .iter()
            .enumerate()
            .map(|(i, c)| {
                let mut row = json!({"sample":i+1,"id":c.id,"suite":self.suite.get(&c.id),
                "ref":self.reference.get(&c.id),"cand":self.candidate.get(&c.id),
                "previous":rebuilt.and_then(|p|p.locations.candidate.get(&c.id)),
                "source_wh":analysis.audit.source_wh[i],"current":analysis.audit.facts[i]});
                // changes_from already proved that both reports are in the
                // same canonical ID order. The physical positions need not be.
                if let Some(prior) = rebuilt {
                    row["prior"] = json!(prior.facts[i]);
                }
                row
            })
            .collect();
        let sources = json!({
            "suite_sha256":r.suite_sha256,"policy_sha256":r.policy_sha256,
            "ref":source(&r.ref_sha256,&r.ref_id,live.map(|a|&a[0]))?,
            "cand":source(&r.cand_sha256,&r.cand_id,live.map(|a|&a[1]))?
        });
        let mut doc = json!({"format":FORMAT,"engine_version":r.engine_version,
            "current":{"mode":if live.is_some(){"LIVE_PAIR"}else{"RECORDS_READ"},"sources":sources,
                "report_sha256":storage::sha(raw),"attachments_sha256":analysis.audit.digest,
                "explain_sha256":analysis.trials.digest,"originals_read":r.originals.is_some()},
            "history":history,"changes_sha256":analysis.changes_sha256,
            "build_verified":false,"within_side_continuity":"NOT_CHECKED","archive_read":false,
            "lookup":lookup(),
            "cases":cases});
        if crate::machine::extended(r) {
            let [suite, policy] = self
                .inputs
                .as_ref()
                .ok_or_else(|| Code::Schema.err("扩展归档缺少套件或策略原文"))?;
            // Check the unencoded size first. encode() enforces the same
            // 8 MiB cap on the entire packet after the lookup is included.
            require(
                suite.len() + policy.len() <= crate::format::MAX_JSON / 4 * 3,
                Code::Limit,
                "套件和策略原文编码后超过证据上限 8 MiB",
            )?;
            doc["input_documents"] = json!({
                "suite_base64": STANDARD.encode(suite),
                "policy_base64": STANDARD.encode(policy)
            });
        }
        Ok(doc)
    }
}

pub fn encode(doc: &Value) -> Result<Vec<u8>> {
    let mut bytes = serde_json::to_vec(doc).map_err(|_| Code::Schema.err("无法编码证据"))?;
    bytes.push(b'\n');
    require(
        bytes.len() <= crate::format::MAX_JSON,
        Code::Limit,
        "证据超过 8 MiB",
    )?;
    Ok(bytes)
}

pub fn lookup() -> Value {
    json!({
       "order":"report.json cases[n-1] for sample n; join physical manifest positions by id. All indexes except sample are zero based. null means absent or not read.",
       "input":"Use the exact suite.json and each side's run.json matching the recorded SHA-256. cases[index].stages[stage] holds file, sha256, dtype, shape, layout, channels. Verify the id. A declaration is not a verified attachment.",
       "current":"report.json cases[n-1].stages[stage].metrics (max_abs, max_at_xyc, different_pixels, different_elements), ref_geometry, cand_geometry; attachments.json cases[n-1].stages[stage].{ref,cand}.",
       "trials":"When an explain digest is present, explain.json cases[n-1].{padding,fp16} are hypotheses only.",
       "history":"For a recheck: previous.json and changes.json cases[n-1]. Only RECOMPUTED includes previous-attachments.json, previous-explain.json; REPORT_ONLY did not reopen old evidence.",
       "pair":"Only LIVE_PAIR: ../ref and ../cand under the new pair directory contain capture.json and run.json. No deployment build attestation."
    })
}
