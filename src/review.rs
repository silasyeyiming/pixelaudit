//! A compact, reproducible projection of the final verdict and its evidence.
//! The same projection runs when handing off and when reading. No image
//! bytes, identifiers, paths, original colours or free-text input enter it.
use crate::{
    agent,
    analysis::Counts,
    audit::{self, Audit},
    error::{Code, Result, require},
    format::{Kind, MAX_JSON, STAGES, Stage},
    report::{CaseResult, Report, Status},
};
use serde_json::{Value, json};

pub const FORMAT: &str = "pixelaudit.review/1";
pub const KINDS: [&str; 5] = ["resolved", "persistent", "new", "unchanged", "unverified"];

pub struct Sources<'a> {
    pub report_sha256: &'a str,
    pub audit: &'a Audit,
    pub trials: Option<(&'a Value, &'a str)>,
    pub changes: Option<(&'a Value, &'a str)>,
}

fn roles(c: &CaseResult) -> &'static str {
    let mut sides = [false; 2];
    for key in STAGES {
        let d = c.stages.get(key);
        for (i, side) in [&d.ref_codes, &d.cand_codes].iter().enumerate() {
            sides[i] |= side.iter().any(|code| code.evidence());
        }
    }
    match sides {
        [true, false] => "参考端采集人",
        [false, true] => "候选端采集人",
        [true, true] => "两端采集人",
        _ => "两端工程师",
    }
}

fn next(r: &Report, i: usize, s: &Sources<'_>) -> String {
    let c = &r.cases[i];
    if let Some(a) = &r.originals
        && !a.cases[i].file_ok()
    {
        use crate::originals::Reason::*;
        let what = match a.cases[i].reason {
            Some(Alias) => "消除同名、大小写或硬链接歧义",
            Some(SizeMismatch) => "按套件核对原图宽高",
            Some(HashMismatch) => "按套件摘要找回未经重编码的原图",
            Some(UnsafePath) if c.jpeg.is_some() => "改用常规 JPEG 文件，拒绝链接",
            Some(UnsafePath) => "改用常规 PNG 文件，拒绝链接",
            Some(InvalidPng) => "找回可完整解码的静态 RGB8 PNG",
            Some(InvalidJpeg) => "找回完整的 8 位三通道基线或渐进 JPEG",
            Some(JpegMismatch) => "按套件核对 JPEG 编码、尺寸与 EXIF 方向",
            Some(Limit) => "检查文件和像素数量是否超限",
            _ if c.jpeg.is_some() => "按套件 ID 找回缺失或不可读的 JPEG",
            _ => "按套件 ID 找回缺失或不可读的 PNG",
        };
        return format!("请原件保管人{what}，再核两端来源。该例已隔离。");
    }
    if c.status == Status::Diff
        && c.first_diff == Some(Stage::Letterbox)
        && let Some((doc, _)) = s.trials
        && doc["cases"][i]["padding"]["status"] == "CONTENT_DIFF"
    {
        return "请两端工程师核对画布内容区的首个差异，单查边带不足以解释全部差异。".into();
    }
    let step = agent::case_step(c, r.mode);
    if c.status == Status::Pass {
        return step.into();
    }
    format!("请{}{step}", roles(c))
}

pub(crate) fn action_index(r: &Report) -> Option<usize> {
    let has = |code| r.cases.iter().position(|c| c.errors.contains(&code));
    has(Code::SourceMismatch)
        .or_else(|| has(Code::OriginalInvalid))
        .or_else(|| r.cases.iter().position(|c| c.status == Status::Incomplete))
        .or_else(|| r.cases.iter().position(|c| c.status == Status::Diff))
}

fn action(r: &Report, s: &Sources<'_>) -> (Option<usize>, String) {
    if r.originals.as_ref().is_some_and(|o| o.extra != 0) {
        return (
            None,
            "请原件保管人核查 originals 中的额外项并单独隔离，按套件清单重新核验。".into(),
        );
    }
    if let Some(i) = action_index(r) {
        return (Some(i), next(r, i, s));
    }
    if !r.errors.is_empty() {
        return (
            None,
            "请两端采集人核对批次清单，查明新增或缺失的记录。".into(),
        );
    }
    (
        None,
        if r.originals.is_none() && r.cases.iter().any(|c| c.jpeg.is_some()) {
            "请原件保管人按套件提供未改动的 JPEG 或 PNG，需核实物时用 --originals 重新比较。"
        } else if r.originals.is_none() {
            "请原件保管人提供 PNG，需核实物时用 --originals 重新比较。"
        } else {
            "请交付人保留原件、策略与两端快照，另存交接索引摘要。"
        }
        .into(),
    )
}

fn reason(c: &CaseResult, legacy: bool) -> String {
    let mut terms = vec![];
    if c.errors.contains(&Code::OriginalInvalid) {
        terms.push("原件核验失败");
    }
    if c.errors.contains(&Code::SourceMismatch) {
        terms.push("来源不符");
    }
    if legacy && !terms.is_empty() {
        return terms[0].into();
    }
    if terms.is_empty() && c.status == Status::Incomplete {
        terms.push("缺证");
    }
    for (code, label) in [
        (Code::Abi, "输入约定违规"),
        (Code::Shape, "形状违规"),
        (Code::Geometry, "几何违规"),
        (Code::Range, "范围违规"),
        (Code::Nonfinite, "非有限值"),
        (Code::Value, "数值超差"),
    ] {
        if STAGES
            .iter()
            .any(|&k| c.stages.get(k).codes.contains(&code))
        {
            terms.push(
                if code == Code::Abi && !c.stages.model_input.codes.contains(&code) {
                    "图像接口违规"
                } else {
                    label
                },
            );
        }
    }
    terms.join("、")
}

fn ticket(
    r: &Report,
    counts: &Counts,
    index: Option<usize>,
    step: &str,
    legacy: bool,
) -> (String, usize, Vec<usize>) {
    let scope = if r.scope == Kind::Synthetic {
        "合成练习"
    } else {
        "采集快照"
    };
    let decision = if r.status != Status::Pass {
        "整批不可交付"
    } else if r.scope == Kind::Synthetic {
        "合成通过，仅供练习"
    } else {
        "本范围内通过"
    };
    let verification = if let Some(a) = &r.originals {
        format!(
            "原件通过 {}/{}，额外 {} 项",
            a.cases.iter().filter(|o| o.verified()).count(),
            counts.total,
            a.extra
        )
    } else {
        "未核原件".into()
    };
    let mut names = Vec::new();
    let mut samples = vec![];
    let first = index.map(|i| format!("#{} ", i + 1)).unwrap_or_default();
    for i in index
        .into_iter()
        .chain(
            (0..r.cases.len()).filter(|&i| Some(i) != index && r.cases[i].status != Status::Pass),
        )
        .take(3)
    {
        let c = &r.cases[i];
        samples.push(i + 1);
        names.push(format!(
            "#{} {} · 末端 {}",
            i + 1,
            reason(c, legacy),
            c.final_input.name()
        ));
    }
    let omitted = counts.total - counts.passed - names.len();
    let overview = if names.is_empty() {
        "无单例异常".into()
    } else {
        names.join(" / ")
    };
    (
        format!(
            "PixelAudit · {scope} · {decision}（{}，退出 {}）\n共 {} 例，通过 {}，缺证 {}，已确认违规 {}，两者交集 {}，批次错误 {}。{verification}。\n下一步 {first}{step}\n{overview}。省略 {omitted} 项异常。首差不证明根因，未核实当前构建。",
            r.status.name(),
            r.exit_code,
            counts.total,
            counts.passed,
            counts.incomplete,
            counts.confirmed_diff,
            counts.incomplete_with_diff,
            r.errors.len()
        ),
        omitted,
        samples,
    )
}

// Older 5.2 projections stopped at the first source error. Only accept that
// exact old wording on read. Rebuild and display all independent violations.
pub fn legacy_ticket(r: &Report, current: &Value) -> String {
    let index = current["action"]["sample"].as_u64().map(|n| n as usize - 1);
    let step = current["action"]["next_step"].as_str().unwrap();
    ticket(r, &Counts::from_report(r), index, step, true).0
}

pub(crate) fn trial(row: &Value) -> Value {
    let p = &row["padding"];
    let mut padding = json!({"status":p["status"],"reason":p["reason"]});
    if p["regions"].is_object() {
        for name in ["content", "top", "bottom", "left", "right"] {
            let region = &p["regions"][name];
            padding["regions"][name] = json!({"area_pixels":region["area_pixels"],
                "different_pixels":region["different_pixels"],"different_elements":region["different_elements"],
                "max_abs":region["max_abs"],"max_at_xyc":region["max_at_xyc"],"first_at_xyc":region["first_at_xyc"]});
        }
    }
    let mut v = json!({"padding":padding,"fp16":row["fp16"]});
    if let Some(aligned) = row.get("layout_trial") {
        v["layout_trial"] = aligned.clone();
    }
    v
}

fn facts(r: &Report, i: usize, s: &Sources<'_>) -> Value {
    let c = &r.cases[i];
    let mut stages = json!({});
    for key in STAGES {
        let d = c.stages.get(key);
        let mut row = json!({"status":d.status,"numeric":audit::numeric(d),"codes":d.codes,
            "ref_codes":d.ref_codes,"cand_codes":d.cand_codes});
        if let Some(m) = &d.metrics {
            row["metrics"] = json!(m);
        }
        if d.codes.contains(&Code::Shape) || d.codes.contains(&Code::Abi) {
            row["ref_shape"] = json!(d.ref_shape);
            row["cand_shape"] = json!(d.cand_shape);
        }
        if let Some(types) = d.observed_dtypes {
            row["observed_dtypes"] = json!(types);
        }
        if let Some(q) = d.quantization {
            row["quantization"] = json!(q);
        }
        stages[key.name()] = row;
    }
    let mut v = json!({"sample":i+1,"status":c.status,"first_diff":c.first_diff,
        "last_match_before":c.last_match_before,"final_input":c.final_input,"errors":c.errors,
        "stages":stages,"attachments":s.audit.ledger(i),
        "original":r.originals.as_ref().map(|a|agent::original(&a.cases[i])),
        "next_step":next(r,i,s)});
    if let Some(jpeg) = c.jpeg {
        v["jpeg"] = json!(jpeg);
    }
    if let Some((trials, _)) = s.trials {
        v["explain"] = trial(&trials["cases"][i]);
    }
    if let Some((changes, _)) = s.changes {
        v["change"] = changes["cases"][i]["change"].clone();
    }
    if c.stages
        .get(Stage::Letterbox)
        .codes
        .iter()
        .any(|code| matches!(code, Code::Geometry | Code::GeometryInvalid))
    {
        v["geometry"] = json!({"ref":c.ref_geometry,"cand":c.cand_geometry});
    }
    v
}

pub fn project(r: &Report, s: Sources<'_>) -> Value {
    let counts = Counts::from_report(r);
    let (index, step) = action(r, &s);
    let (ticket, omitted, samples) = ticket(r, &counts, index, &step, false);
    let mut doc = json!({
        "format":FORMAT,"engine_version":r.engine_version,"command":if s.changes.is_some(){"recheck"}else{"compare"},
        "report_sha256":s.report_sha256,"attachments_sha256":s.audit.digest,
        "scope":r.scope,"mode":r.mode,"status":r.status,"exit_code":r.exit_code,
        "build_bound":false,"target_wh":r.policy.target_wh,"atol":r.policy.atol,"rtol":r.policy.rtol,
        "errors":r.errors,"summary":counts,"originals":agent::originals(r),
        "attachments":s.audit.summary(),"error_counts":s.audit.errors(&r.cases),
        "action":{"sample":index.map(|i|i+1),"next_step":step},
        "ticket":ticket,"ticket_omitted":omitted,"ticket_samples":samples,
        "trials":if s.trials.is_some(){"EXECUTED"}else{"NOT_RUN"},
        "limits":"首差仅为已有证据中的最早差异，跳过项未判定。试算相容不证明真实路径、责任端或模型精度。超差计数差不是修复率。快照不能为当前构建放行。",
        "convention":"模型输入 FP32 按 |C−R| > atol + rtol × |R|，试算仍用原参考 R。uint8 精确比较。[x,y,c] 从 0 起，并列峰按 y、x、c 先后取首个。"
    });
    if let Some(input) = r.policy.model_input {
        doc["model_input"] = json!(input);
    }
    if crate::machine::extended(r) {
        doc["convention"] = json!(
            "FP32 与 FP16 按 |C−R| > atol + rtol × |R| 判定。uint8 与 INT8 原码精确比较，反量化仅供诊断。[x,y,c] 从 0 起，并列峰按 y、x、c 先后取首个。"
        );
    }
    if let Some((_, hash)) = s.trials {
        doc["explain_sha256"] = json!(hash);
    }
    if let Some((changes, hash)) = s.changes {
        doc["changes_sha256"] = json!(hash);
        doc["previous_sha256"] = changes["previous_sha256"].clone();
        doc["environment_change_count"] =
            json!(changes["environment_changes"].as_array().map(Vec::len));
        for kind in KINDS {
            doc["changes"][kind] = json!(
                (0..r.cases.len())
                    .filter(|&i| changes["cases"][i]["change"] == kind)
                    .count()
            );
        }
    }
    doc["cases"] = Value::Array((0..r.cases.len()).map(|i| facts(r, i, &s)).collect());
    doc
}

pub fn encode(
    r: &Report,
    report_sha256: &str,
    index: &crate::analysis::Index<'_>,
    changes: Option<&crate::report::Changes>,
    evidence_sha256: Option<&str>,
) -> Result<(Value, Vec<u8>)> {
    let changes = changes.map(|c| json!(c));
    let mut value = project(
        r,
        Sources {
            report_sha256,
            audit: &index.audit,
            trials: index
                .trials
                .doc
                .as_ref()
                .zip(index.trials.digest.as_deref()),
            changes: changes.as_ref().zip(index.changes_sha256.as_deref()),
        },
    );
    if let Some(pin) = evidence_sha256 {
        value["evidence_sha256"] = json!(pin);
    }
    let mut raw = serde_json::to_vec(&value).map_err(|_| Code::Schema.err("交接索引编码失败"))?;
    raw.push(b'\n');
    require(
        raw.len() <= MAX_JSON,
        Code::Limit,
        "交接索引超出 8 MiB，请拆分套件",
    )?;
    Ok((value, raw))
}
