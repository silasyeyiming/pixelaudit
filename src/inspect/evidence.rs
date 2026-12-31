//! Verify the new local lookup in addition to the legacy review projection.
//! Never follow a path from the index. This is not a re-read of live inputs.
use super::{
    Audit, Read, Report, Root, Value, absent, bytes, ensure, read_table, storage, trials,
    valid_hash,
};
use std::collections::BTreeSet;

const BAD: &str = "EVIDENCE_MISMATCH";
const OLD: &str = "PACKED_PREVIOUS";

fn no_history_files(root: &Root) -> bool {
    absent(root, "previous-attachments.json") && absent(root, "previous-explain.json")
}

pub(super) struct Checked {
    pub doc: Value,
    pub digest: String,
    pub prior: Option<crate::evidence::Prior>,
}

pub(super) fn validate(
    root: &Root,
    index: &mut Value,
    report: &Report,
    changes: Option<&Value>,
    audit: &Audit,
    trial: Option<&Value>,
) -> Read<Option<Checked>> {
    let pin = index.as_object_mut().ok_or(BAD)?.remove("evidence_sha256");

    let Some(pin) = pin else {
        // Historical packets can predate the supplement. Extended policies
        // require the physical declarations even when the caller requests a
        // human view and a forged index drops the entire digest field.
        ensure(
            !crate::machine::extended(report)
                && absent(root, "evidence.json")
                && no_history_files(root),
            BAD,
        )?;
        return Ok(None);
    };
    let n = report.cases.len();
    let (e, digest) = read_table(root, "evidence.json", &pin, n, BAD)?;
    let prior = validate_packet(root, index, report, changes, audit, trial, &e)?;
    Ok(Some(Checked {
        doc: e,
        digest,
        prior,
    }))
}

fn validate_packet(
    root: &Root,
    index: &Value,
    report: &Report,
    changes: Option<&Value>,
    audit: &Audit,
    trial: Option<&Value>,
    e: &Value,
) -> Read<Option<crate::evidence::Prior>> {
    let n = report.cases.len();
    let current = &e["current"];
    let history = &e["history"];
    let src = &current["sources"];
    let live = current["mode"] == "LIVE_PAIR";
    let extended = crate::machine::extended(report);
    ensure(
        closed(e, 10 + usize::from(extended))
            && e.get("input_documents").is_some() == extended
            && e["lookup"] == crate::evidence::lookup()
            && closed(current, 6)
            && current.get("explain_sha256").is_some()
            && closed(src, 4)
            && e.get("changes_sha256").is_some()
            && e["format"] == crate::evidence::FORMAT
            && e["engine_version"] == report.engine_version
            && e["archive_read"] == false
            && e["build_verified"] == false
            && e["within_side_continuity"] == "NOT_CHECKED"
            && (current["mode"] == "RECORDS_READ" || (live && changes.is_none()))
            && current["report_sha256"] == index["report_sha256"]
            && current["attachments_sha256"] == index["attachments_sha256"]
            && current["explain_sha256"] == index["explain_sha256"]
            && current["originals_read"] == report.originals.is_some()
            && e["changes_sha256"] == index["changes_sha256"]
            && src["suite_sha256"] == report.suite_sha256
            && src["policy_sha256"] == report.policy_sha256
            && src["ref"]["run_sha256"] == report.ref_sha256
            && src["ref"]["run_id"] == report.ref_id
            && src["cand"]["run_sha256"] == report.cand_sha256
            && src["cand"]["run_id"] == report.cand_id,
        BAD,
    )?;
    if extended {
        check_inputs(e, report, live)?;
    }
    if live {
        check_receipts(src, report)?;
    }
    for side in ["ref", "cand"] {
        ensure(closed(&src[side], if live { 5 } else { 2 }), BAD)?;
        for field in ["capture_sha256", "program_sha256"] {
            ensure(
                if live {
                    src[side][field].as_str().is_some_and(valid_hash)
                } else {
                    src[side].get(field).is_none()
                },
                BAD,
            )?;
        }
    }
    let rebuilt = history["mode"] == "RECOMPUTED";
    validate_facts(e, "current", report, audit, trial)?;
    for key in ["suite", "ref", "cand", "previous"] {
        let mut seen = BTreeSet::new();
        for (i, case) in report.cases.iter().enumerate() {
            let row = &e["cases"][i];
            ensure(
                row["id"] == case.id
                    && row.get(key).is_some()
                    && closed(row, if rebuilt { 9 } else { 8 })
                    && row.get("prior").is_some() == rebuilt,
                BAD,
            )?;
            if key == "previous" && !rebuilt {
                ensure(row[key].is_null(), BAD)?;
                continue;
            }
            if matches!(key, "ref" | "cand") {
                let missing = crate::format::STAGES.iter().any(|&stage| {
                    let fact = case.stages.get(stage);
                    let codes = if key == "ref" {
                        &fact.ref_codes
                    } else {
                        &fact.cand_codes
                    };
                    codes.contains(&crate::error::Code::CaseSet)
                });
                ensure(row[key].is_null() == missing, BAD)?;
                if missing {
                    continue;
                }
            }
            let pos = row[key].as_u64().ok_or(BAD)?;
            let limit = if key == "suite" || key == "previous" || report.errors.is_empty() {
                n as u64
            } else {
                1000
            };
            ensure(pos < limit && seen.insert(pos), BAD)?;
        }
    }
    let Some(changes) = changes else {
        ensure(
            closed(history, 1)
                && history["mode"] == "NONE"
                && absent(root, "previous.json")
                && no_history_files(root),
            BAD,
        )?;
        return Ok(None);
    };
    let raw = bytes(root, "previous.json").map_err(|_| OLD)?;
    let hash = storage::sha(&raw);
    ensure(
        history["report_sha256"] == hash && index["previous_sha256"] == hash,
        OLD,
    )?;
    let old = storage::parse::<Report>(&raw).map_err(|_| OLD)?;
    ensure(history["run_sha256"] == old.cand_sha256, OLD)?;
    let expected = report
        .changes_from(
            &old,
            hash.clone(),
            index["report_sha256"].as_str().ok_or(BAD)?.into(),
        )
        .map_err(|_| OLD)?;
    ensure(*changes == serde_json::json!(expected), "CHANGES_MISMATCH")?;
    for (i, case) in old.cases.iter().enumerate() {
        let wh: Wh = serde_json::from_value(e["cases"][i]["source_wh"].clone()).map_err(|_| BAD)?;
        case.validate_source_wh(wh).map_err(|_| OLD)?;
    }
    if !rebuilt {
        ensure(
            closed(history, 4)
                && history["mode"] == "REPORT_ONLY"
                && history["originals_reread"] == false
                && no_history_files(root)
                && history.get("attachments_sha256").is_none()
                && history.get("explain_sha256").is_none(),
            BAD,
        )?;
        return Ok(None);
    }
    ensure(
        closed(history, 6) && history["originals_reread"] == old.originals.is_some(),
        BAD,
    )?;
    let (files, digest) = read_table(
        root,
        "previous-attachments.json",
        &history["attachments_sha256"],
        n,
        "PACKED_ATTACHMENTS",
    )?;
    let prior = Audit::restore(&files, digest, &old, &hash).map_err(|_| "PACKED_ATTACHMENTS")?;
    let (trial, _) = read_table(
        root,
        "previous-explain.json",
        &history["explain_sha256"],
        n,
        "PACKED_EXPLAIN",
    )?;
    ensure(trials::valid(&trial, &old, &hash, &files), "PACKED_EXPLAIN")?;
    validate_facts(e, "prior", &old, &prior, Some(&trial))?;
    Ok(Some(crate::evidence::Prior {
        trials: trial,
        attachments: prior.summary(),
    }))
}

fn closed(doc: &Value, n: usize) -> bool {
    doc.as_object().is_some_and(|m| m.len() == n)
}

// A linked report digest alone cannot catch a changed range, suite
// permutation or source extent after the outer links have been rewritten.
// Decode only the two local manifests. Never open a path from the packet.
fn check_inputs(e: &Value, report: &Report, live: bool) -> Read<()> {
    use crate::format::{MAX_JSON, Policy, Suite};
    use base64::{Engine, engine::general_purpose::STANDARD};
    let docs = &e["input_documents"];
    ensure(closed(docs, 2), BAD)?;
    let decode = |key: &str, expected: &str| -> Read<Vec<u8>> {
        let text = docs[key].as_str().ok_or(BAD)?;
        ensure(!text.is_empty() && text.len() <= MAX_JSON, BAD)?;
        let bytes = STANDARD.decode(text).map_err(|_| BAD)?;
        ensure(storage::sha(&bytes) == expected, BAD)?;
        Ok(bytes)
    };
    let suite: Suite =
        storage::parse(&decode("suite_base64", &report.suite_sha256)?).map_err(|_| BAD)?;
    let policy: Policy =
        storage::parse(&decode("policy_base64", &report.policy_sha256)?).map_err(|_| BAD)?;
    suite.validate().map_err(|_| BAD)?;
    policy.needs_capacity_proof(&suite).map_err(|_| BAD)?;
    ensure(
        policy == report.policy
            && suite.kind == report.scope
            && suite.cases.len() == report.cases.len(),
        BAD,
    )?;
    for (index, case) in report.cases.iter().enumerate() {
        let row = &e["cases"][index];
        let position = usize::try_from(row["suite"].as_u64().ok_or(BAD)?).map_err(|_| BAD)?;
        let sample = suite.cases.get(position).ok_or(BAD)?;
        ensure(
            sample.id == case.id
                && sample.jpeg == case.jpeg
                && row["source_wh"] == json!(sample.wh),
            BAD,
        )?;
        if let Some(originals) = &report.originals {
            let original = &originals.cases[index];
            ensure(
                original.suite_match
                    == original
                        .sha256
                        .as_ref()
                        .map(|actual| *actual == sample.source_sha256),
                BAD,
            )?;
        }
        if live {
            for side in ["ref", "cand"] {
                ensure(
                    e["current"]["sources"][side]["identity"]["cases"][index]["source_sha256"]
                        == sample.source_sha256,
                    BAD,
                )?;
            }
        }
    }
    Ok(())
}

// Record digests bind the original producer identities. Verification is
// local consistency only: an archive cannot establish a new live build.
fn check_receipts(src: &Value, r: &Report) -> Read<()> {
    use crate::capture::{Identity, Record};
    ensure(
        r.scope == crate::format::Kind::Captured && r.originals.is_none(),
        BAD,
    )?;
    let mut challenges = BTreeSet::new();
    for side in ["ref", "cand"] {
        let item = &src[side];
        let identity: Identity =
            serde_json::from_value(item["identity"].clone()).map_err(|_| BAD)?;
        ensure(
            json!(identity) == item["identity"]
                && identity.job.is_none()
                && identity.suite_sha256 == r.suite_sha256
                && item["program_sha256"] == identity.program_sha256
                && identity.cases.len() == r.cases.len()
                && item["run_id"] == identity.run_id().map_err(|_| BAD)?,
            BAD,
        )?;
        for (i, (receipt, case)) in identity.cases.iter().zip(&r.cases).enumerate() {
            ensure(
                receipt.id == case.id
                    && valid_hash(&receipt.model_input_sha256)
                    && valid_hash(&receipt.source_sha256)
                    && valid_hash(&receipt.challenge)
                    && challenges.insert(receipt.challenge.clone())
                    && src["ref"]["identity"]["cases"][i]["source_sha256"] == receipt.source_sha256,
                BAD,
            )?;
        }
        for check in identity
            .resident_check
            .iter()
            .chain(&identity.resident_replays)
        {
            ensure(challenges.insert(check.challenge.clone()), BAD)?;
        }
        let record = Record {
            identity,
            run_sha256: item["run_sha256"].as_str().ok_or(BAD)?.to_owned(),
        };
        ensure(
            item["capture_sha256"] == storage::sha(&storage::json(&record).map_err(|_| BAD)?),
            BAD,
        )?;
    }
    Ok(())
}
use crate::{
    audit::{Mark, StageFacts},
    error::Code,
    format::{Dtype, Evidence, STAGES, Stage, Wh, valid_wh},
    report::StageResult,
};
use serde_json::json;

fn validate_facts(
    e: &Value,
    round: &str,
    r: &Report,
    audit: &Audit,
    trial: Option<&Value>,
) -> Read<()> {
    for (i, c) in r.cases.iter().enumerate() {
        let row = &e["cases"][i];
        let wh: Wh = serde_json::from_value(row["source_wh"].clone()).map_err(|_| BAD)?;
        ensure(
            valid_wh(wh)
                && closed(&row[round], STAGES.len())
                && c.jpeg.is_none_or(|j| j.encoded_wh == wh),
            BAD,
        )?;
        if let Some(originals) = &r.originals {
            let original = &originals.cases[i];
            if let Some(size) = original.wh {
                ensure(original.size_match == Some(size == wh), BAD)?;
            }
        }
        // Match the producer's geometry check even when one of the
        // optional arrays is absent or an attachment was unreadable.
        let mut resized = [None; 2];
        let mut canvas = [None; 2];
        for stage in STAGES {
            let value = &row[round][stage.name()];
            let facts: StageFacts = serde_json::from_value(value.clone()).map_err(|_| BAD)?;
            ensure(json!(facts) == *value, BAD)?;
            if round == "prior" {
                ensure(value["ref"] == row["current"][stage.name()]["ref"], BAD)?;
            }
            let d = c.stages.get(stage);
            let declarations = [facts.reference.as_ref(), facts.cand.as_ref()];
            let types = declarations.map(|entry| entry.map(|m| m.dtype));
            let claims = declarations.map(|entry| entry.and_then(|m| m.quantization));
            ensure(
                StageResult::typed_claims(r.policy.abi(stage).0, types) == d.observed_dtypes
                    && d.quantization
                        .map(|q| [q.reference, q.cand])
                        .unwrap_or_default()
                        == claims,
                BAD,
            )?;
            let active = stage.active(r.mode)
                && !(stage == Stage::Resized && (d.ref_shape.is_none() || d.cand_shape.is_none()));
            let expected_wh = match stage {
                Stage::Decoded => Some(wh),
                Stage::Resized => None,
                _ => Some(r.policy.target_wh),
            };
            for (j, mark) in audit.pair(i, stage).iter().enumerate() {
                let (claim, shape, codes) = if j == 0 {
                    (&facts.reference, &d.ref_shape, &d.ref_codes)
                } else {
                    (&facts.cand, &d.cand_shape, &d.cand_codes)
                };
                ensure(claim.as_ref().map(|v| &v.shape) == shape.as_ref(), BAD)?;
                let Some(m) = claim else { continue };
                ensure(crate::npy::byte_count(&m.shape, m.dtype).is_ok(), BAD)?;
                let extent = m.layout.wh(&m.shape);
                match stage {
                    Stage::Resized => resized[j] = extent,
                    Stage::Letterbox => canvas[j] = extent,
                    _ => (),
                }
                if !matches!(mark, Mark::Verified) {
                    ensure(
                        !codes.contains(&Code::Abi) && !codes.contains(&Code::Shape),
                        BAD,
                    )?;
                    continue;
                }
                let actual = extent.ok_or(BAD)?;
                let authorized = active && !codes.contains(&Code::SourceMismatch);
                let expected = r.policy.abi(stage);
                ensure(
                    (authorized
                        && ((m.dtype, m.layout, m.channels) != expected
                            || m.quantization.is_some()
                                && m.quantization != r.policy.input().quantization))
                        == codes.contains(&Code::Abi)
                        && (!authorized
                            || (d.quantization_missing(j) == codes.contains(&Code::Missing)
                                || stage == Stage::Letterbox))
                        && (authorized && expected_wh.is_some_and(|size| size != actual))
                            == codes.contains(&Code::Shape)
                        && (m.dtype.is_float() || !codes.contains(&Code::Nonfinite))
                        && (m.dtype != Dtype::U8 || !codes.contains(&Code::Range)),
                    BAD,
                )?;
            }
            let available = active
                && audit
                    .pair(i, stage)
                    .iter()
                    .all(|m| matches!(m, Mark::Verified))
                && !d.codes.iter().any(|k| {
                    matches!(
                        k,
                        Code::SourceMismatch | Code::OriginalInvalid | Code::Nonfinite
                    )
                })
                && facts
                    .reference
                    .as_ref()
                    .zip(facts.cand.as_ref())
                    .is_some_and(|(a, b)| {
                        a.dtype == b.dtype && a.layout == b.layout && a.shape == b.shape
                    });
            ensure(available == d.metrics.is_some(), BAD)?;
            let t = trial.map(|doc| &doc["cases"][i]);
            if stage == Stage::ModelInput
                && let Some(row) = t
            {
                ensure(
                    crate::diagnostics::layout::bound(row, &facts, d, &r.policy),
                    BAD,
                )?;
            }
            validate_counts(&facts, d, r, stage, t)?;
        }
        let lb = &c.stages.letterbox;
        for (j, (geometry, codes)) in [
            (c.ref_geometry, &lb.ref_codes),
            (c.cand_geometry, &lb.cand_codes),
        ]
        .into_iter()
        .enumerate()
        {
            let invalid = geometry.is_some_and(|g| {
                g.evidence != Evidence::Derived && !g.agrees_with(resized[j], canvas[j])
            });
            ensure(invalid == codes.contains(&Code::GeometryInvalid), BAD)?;
        }
    }
    Ok(())
}

// A digest alone does not make contradictory counts or coordinates true.
// Compare only facts already validated in the packet, never source files.
fn validate_counts(
    f: &StageFacts,
    d: &StageResult,
    r: &Report,
    stage: Stage,
    trial: Option<&Value>,
) -> Read<()> {
    let Some(m) = &d.metrics else {
        return ensure(
            f.nonzero_elements.is_none() && f.first_over_xyc.is_none(),
            BAD,
        );
    };
    let a = f.reference.as_ref().ok_or(BAD)?;
    let b = f.cand.as_ref().ok_or(BAD)?;
    ensure(
        a.dtype == b.dtype && a.layout == b.layout && a.shape == b.shape,
        BAD,
    )?;
    let [w, h] = a.layout.wh(&a.shape).ok_or(BAD)?;
    let n = w * h * 3;
    // The report alone cannot infer dtype when *both* sides violate ABI.
    // The declarations in the bound supplement remove that ambiguity.
    ensure(a.dtype.admits_peak(m.max_abs), BAD)?;
    if !a.dtype.is_float() {
        ensure(crate::report::valid_byte_metrics(m, [w, h]), BAD)?;
    } else {
        ensure(m.different_elements == 0 || m.max_abs > r.policy.atol, BAD)?;
        if stage == Stage::ModelInput
            && a.dtype == r.policy.input().dtype
            && !d.codes.contains(&Code::Range)
        {
            ensure(m.max_abs <= r.policy.input().max_span(), BAD)?;
        }
    }
    let within = |[x, y, c]: [usize; 3]| x < w && y < h && c < 3;
    ensure(m.max_at_xyc.is_none_or(within), BAD)?;
    let nz = f.nonzero_elements.ok_or(BAD)?;
    let excess = m.different_elements;
    let exact = !a.dtype.is_float() || (r.policy.atol == 0. && r.policy.rtol == 0.);
    let slack = (n as f64 + 8.) * f64::EPSILON;
    ensure(
        m.different_pixels <= w * h
            && excess <= nz
            && nz <= n
            && (nz == 0) == (m.max_abs == 0.)
            && (!exact || excess == nz)
            && m.mean_abs * n as f64 <= m.max_abs * nz as f64 * (1. + slack)
            && (excess != 0) == f.first_over_xyc.is_some()
            && f.first_over_xyc.is_none_or(within),
        BAD,
    )?;
    if stage == Stage::ModelInput && a.dtype.is_float() {
        // An out-of-range reference cannot use a unit bound. Reuse the
        // report validator's bound while still validating every recorded count.
        let small = m
            .max_abs
            .min(crate::report::input_error_bound(d, m, &r.policy));
        let upper = m.max_abs * excess as f64 + small * (nz - excess) as f64;
        ensure(m.mean_abs * n as f64 <= upper * (1. + slack), BAD)?;
    }
    if let Some([x, y, c]) = f.first_over_xyc {
        let first = (y * w + x) * 3 + c;
        let [px, py, pc] = m.max_at_xyc.ok_or(BAD)?;
        let peak = (py * w + px) * 3 + pc;
        let peak_over = exact
            || nz == excess
            || (stage == Stage::ModelInput
                && m.max_abs > crate::report::input_error_bound(d, m, &r.policy))
            || (r.policy.rtol == 0. && m.max_abs > r.policy.atol);
        ensure(
            first <= n - excess
                && first / 3 <= w * h - m.different_pixels
                && excess + c <= m.different_pixels * 3
                && (a.dtype.is_float()
                    || (m.mean_abs * n as f64).round() < m.max_abs * excess as f64
                    || first == peak)
                && (!peak_over
                    || (first <= peak
                        && (excess != 1 || peak == first)
                        && (m.different_pixels != 1 || first / 3 == peak / 3))),
            BAD,
        )?;
    }
    if let Some(v) = trial {
        if stage == Stage::ModelInput {
            let fp = &v["fp16"];
            if let (Some(changed), Some(residual)) = (
                fp["converted_elements"].as_u64(),
                fp["unequal_elements"].as_u64(),
            ) {
                ensure(
                    (changed.abs_diff(residual)..=changed + residual).contains(&(nz as u64))
                        && (changed != 0 || fp["first_at_xyc"] == json!(f.first_over_xyc)),
                    BAD,
                )?;
            }
        }
        if stage == Stage::Letterbox
            && let Some(regions) = v["padding"]["regions"].as_object()
        {
            let first = regions
                .values()
                .filter_map(|p| {
                    serde_json::from_value::<[usize; 3]>(p["first_at_xyc"].clone()).ok()
                })
                .min_by_key(|[x, y, c]| [*y, *x, *c]);
            ensure(first == f.first_over_xyc, BAD)?;
        }
    }
    Ok(())
}
