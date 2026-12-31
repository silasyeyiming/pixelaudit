//! A portable, read-back checked alternative to the local HTML/profile directory.
//! Render only typed projections, never customer names, paths, colours or log text.
use crate::{
    error::{Code, Result, require},
    format::{MAX_JSON, STAGES},
    inspect::Inspect,
    storage::{self, Output},
};
use serde_json::Value;
use std::fmt::Write;

pub const BRIEF: &str = "PixelAudit.md";

fn text(v: &Value) -> &str {
    v.as_str().unwrap_or("—")
}

fn peak(v: &Value) -> String {
    let mut result = v["max_abs"].to_string();
    if !v["max_at_xyc"].is_null() {
        write!(result, " @ {}", v["max_at_xyc"]).unwrap();
    }
    result
}

fn issues(row: &Value) -> String {
    let mut items = Vec::new();
    for key in STAGES {
        let stage = key.name();
        let d = &row["stages"][stage];
        if d["status"] == "SKIP" {
            items.push(format!("{stage} 跳过"));
        }
        for (side, label) in [("ref", "参考"), ("cand", "候选")] {
            let mut codes = Vec::new();
            if let Some(side_codes) = d[format!("{side}_codes")].as_array() {
                codes.extend(side_codes.iter().map(text));
            }
            if let Some(gap) = row["attachments"][side]["gaps"][stage]["reason"].as_str()
                && !codes.contains(&gap)
            {
                codes.push(gap);
            }
            codes.retain(|&code| {
                if matches!(code, "SOURCE_MISMATCH" | "ORIGINAL_INVALID") {
                    let message = format!("{label} {code}");
                    if !items.contains(&message) {
                        items.push(message);
                    }
                    return false;
                }
                true
            });
            if !codes.is_empty() {
                items.push(format!("{label} {stage} {}", codes.join("/")));
            }
        }
        for code in ["GEOMETRY", "SHAPE", "VALUE"] {
            if d["codes"]
                .as_array()
                .is_some_and(|a| a.iter().any(|v| v == code))
            {
                items.push(format!("{stage} {code}"));
            }
        }
    }
    items.join("，")
}

fn trial(row: &Value) -> String {
    let trial = &row["explain"];
    if trial.is_null() {
        return "未执行".into();
    }
    let pad = &trial["padding"];
    let fp = &trial["fp16"];
    let mut parts = vec![];
    if pad["status"] != "UNCHANGED" {
        let mut label = text(&pad["status"]).to_owned();
        if let Some(regions) = pad["regions"].as_object() {
            let pixels = ["content", "top", "bottom", "left", "right"]
                .map(|k| regions[k]["different_pixels"].to_string());
            write!(label, " {}", pixels.join("/")).unwrap();
        } else if let Some(reason) = pad["reason"].as_str() {
            write!(label, " ({reason})").unwrap();
        }
        parts.push(label);
    }
    // A hypothetical conversion can introduce a new error in a passing input.
    // Keep it in the full trial data, outside the actual incident summary.
    if row["final_input"] == "PASS" {
        return parts.join(" · ");
    }
    if let Some(aligned) = trial.get("layout_trial") {
        parts.push(format!(
            "布局对齐试算 {}，不同 {}，超差 {}，峰 {}。不改变原接口判定",
            text(&aligned["status"]),
            aligned["nonzero_elements"],
            aligned["different_elements"],
            peak(aligned)
        ));
    }
    if fp["informative"] == true {
        parts.push(format!(
            "FP16 {} {}/{}，峰 {}",
            text(&fp["status"]),
            fp["unequal_elements"],
            fp["different_elements"],
            peak(fp)
        ));
    } else {
        parts.push(format!("FP16 无区分力或不可用（{}）", text(&fp["reason"])));
    }
    parts.join(" · ")
}

/// Both sender and receiver derive this document from independently checked facts.
pub fn render(
    doc: &Value,
    rows: &[Value],
    report: &crate::report::Report,
    previous: Option<&crate::report::Report>,
    evidence: &Value,
) -> String {
    let mut out = String::from("# PixelAudit 交接记录\n\n");
    let scope = if report.scope == crate::format::Kind::Synthetic {
        "合成记录，仅供演示"
    } else {
        "采集记录"
    };
    writeln!(
        out,
        "{scope}。同端连续性、跨阶段传播与模型效果均未核。首差不证明根因。\n"
    )
    .unwrap();
    for line in text(&doc["ticket"]).lines() {
        let line = line
            .replace("。省略 0 项异常。", "。")
            .replace("。省略 ", "。摘要未列 ")
            .replace(" 项异常。", " 个异常样本，详见下表。");
        writeln!(out, "{line}\n").unwrap();
    }
    if doc["errors"].as_array().is_some_and(|v| !v.is_empty()) {
        writeln!(out, "批次错误 `{}`\n", doc["errors"]).unwrap();
    }
    if let Some(ch) = doc.get("changes") {
        writeln!(
            out,
            "本轮恢复 {}，持续异常 {}，新增 {}，保持通过 {}，无法复验 {}。候选环境变化 {} 项。恢复仅表示该例在同一参考与策略下本轮通过。持续异常不证明根因相同。\n",
            ch["resolved"],
            ch["persistent"],
            ch["new"],
            ch["unchanged"],
            ch["unverified"],
            doc["environment_change_count"]
        )
        .unwrap();
    }
    writeln!(
        out,
        "目标宽高 {}，atol={}，rtol={}。\n",
        doc["target_wh"], doc["atol"], doc["rtol"]
    )
    .unwrap();
    if crate::machine::extended(report) {
        let rule = serde_json::json!(report.policy.input());
        writeln!(out, "输入规范为 `{}`。\n", rule).unwrap();
    }
    if report.cases.iter().any(|c| c.jpeg.is_some()) {
        out.push_str("JPEG 以编码宽高为准。原件核验不按 EXIF 旋转，不应用 ICC 色彩管理。解码阶段比较采集端实际提交的三通道像素，原件摘要一致不能证明解码结果一致。\n\n");
    }
    let by_side = &doc["attachments"]["by_side"];
    out.push_str("## 逐例核查\n\n");
    for (key, label) in [("ref", "参考"), ("cand", "候选")] {
        let totals = ["verified", "failed", "absent", "unchecked"].map(|k| {
            STAGES
                .iter()
                .filter_map(|s| by_side[key][s.name()][k].as_u64())
                .sum::<u64>()
        });
        writeln!(
            out,
            "{label}附件核实 {}，失败 {}，未声明 {}，未核 {}。",
            totals[0], totals[1], totals[2], totals[3]
        )
        .unwrap();
    }
    out.push_str("\n编号按正式报告顺序。输入列给出超差标量数、最大差与峰位，无法比较不填零。\n\n");
    out.push_str("| 样本 | 判定 | 原件 | 首差 | 最终输入 | 核查与缺口 |\n| --- | --- | --- | --- | --- | --- |\n");
    for row in rows {
        let mut input = text(&row["final_input"]).to_owned();
        let model = &row["stages"]["model_input"];
        if let Some(m) = model.get("metrics") {
            if model["codes"]
                .as_array()
                .is_some_and(|a| a.iter().any(|v| v == "ABI"))
                && m["max_abs"].as_f64() == Some(0.0)
            {
                input.push_str(" · 数值一致，接口不合规");
            } else {
                write!(input, " · {}，{}", m["different_elements"], peak(m)).unwrap();
            }
        }
        if let Some(q) = model.get("quantization") {
            write!(
                input,
                " · 量化 参考 {}，候选 {}",
                text(&q["ref_status"]),
                text(&q["cand_status"])
            )
            .unwrap();
            if !q["dequantized_max_abs"].is_null() {
                write!(
                    input,
                    " · 反量化峰值 {}（仅诊断）",
                    q["dequantized_max_abs"]
                )
                .unwrap();
            }
        }
        let mut decision = text(&row["status"]).to_owned();
        if let Some(old) = row["previous_status"].as_str() {
            decision = format!("{old} → {decision} ({})", text(&row["change"]));
        }
        let orig = &row["original"];
        let original = if orig.is_null() {
            "未核"
        } else if orig["verified"] == true {
            "通过"
        } else {
            text(&orig["reason"])
        };
        let mut original = original.to_owned();
        if let Some(jpeg) = row.get("jpeg") {
            let orientation = jpeg["exif_orientation"]
                .as_u64()
                .map(|v| v.to_string())
                .unwrap_or_else(|| "未声明".into());
            write!(
                original,
                " · JPEG {} {}×{}，EXIF 方向 {}",
                text(&jpeg["coding"]),
                jpeg["encoded_wh"][0],
                jpeg["encoded_wh"][1],
                orientation
            )
            .unwrap();
        }
        writeln!(
            out,
            "| #{} | {} | {} | {} | {} | {} |",
            row["sample"],
            decision,
            original,
            text(&row["first_diff"]),
            input,
            issues(row)
        )
        .unwrap();
    }
    out.push_str(
        "\n## 数值、规范和最终输入\n\n零起始坐标 [x,y,c]。原位相等不能证明声明或业务结果正确。",
    );
    if previous.is_some() {
        if evidence["history"]["mode"] == "RECOMPUTED" {
            out.push_str("原比较时同引擎重算旧候选。");
        } else {
            out.push_str("仅核旧报告。未保存的旧声明、非零数及首次超差位置未知。");
        }
        out.push_str("PERSISTENT 表示两轮均观察到，NEW 表示新观察到，NO_LONGER_OBSERVED 表示本轮未再观察到，UNVERIFIED 表示不可核验。均不证明根因或修复方法。");
    }
    out.push_str("\n\n");
    for (i, item) in rows.iter().enumerate() {
        writeln!(
            out,
            "- **#{}** {}。",
            i + 1,
            crate::answer3::note(report, previous, evidence, &item["attachments"], i)
        )
        .unwrap();
    }
    out.push_str("\n## 试算与下一步\n\n补边依次为内容、上、下、左、右的差异像素数。仅 FILL_ONLY 支持统一换色解释，BORDER_DIFF 只表示差异局限于边带。\n\nFP16 试算将参考 R 经半精度往返得到 Q，候选 C 保持不变。依次列出不等、仍超差的标量数及残差峰值。判据为 `|C−Q| > atol + rtol × |R|`。输入已通过时，此项只在 explain.json 展示。\n\n");
    for row in rows {
        let detail = trial(row);
        write!(out, "- **#{}** ", row["sample"]).unwrap();
        if !detail.is_empty() {
            write!(out, "{detail}。").unwrap();
        }
        writeln!(out, "{}", text(&row["next_step"])).unwrap();
    }
    writeln!(
        out,
        "\n{}\n\n{}\n",
        text(&doc["convention"]),
        text(&doc["limits"])
    )
    .unwrap();
    out.push_str("## 接手复核\n\n在本目录用支持 --handoff 的可信程序执行以下命令。用独立渠道收到的索引摘要替换 SHA256。只检查记录的一致性，未重读原件。若有冲突，请回查原始快照及策略。\n\n");
    let previous = if doc["command"] == "recheck" {
        " --previous previous.json"
    } else {
        ""
    };
    if crate::machine::extended(report) {
        writeln!(
            out,
            "`pixelaudit inspect .{previous} --expect SHA256 --all --json=2`\n"
        )
        .unwrap();
        out.push_str("确认 operation_status=OK、read_status=OK、checks.archive=VERIFIED、expectation=MATCH、brief_status=MATCH。");
        if !previous.is_empty() {
            writeln!(
                out,
                "复验另须 checks.history={}。",
                text(&evidence["history"]["mode"])
            )
            .unwrap();
        }
        out.push_str("缺字段请升级核验程序。退出码 1 或 2 可表示原批次有差异或缺证，不能据此认定读取失败。整目录含敏感明细，仅供授权交接。\n\n");
    } else {
        writeln!(
            out,
            "`pixelaudit inspect .{previous} --expect SHA256 --all --agent`\n"
        )
        .unwrap();
        out.push_str("确认 read_status=OK、integrity=MATCH、expectation=MATCH、brief_status=MATCH。复验另须 history=VERIFIED。缺字段请升级核验程序。退出码 1 或 2 可表示原批次有差异或缺证，不能据此认定读取失败。整目录含敏感明细，仅供授权交接。\n\n");
    }
    for (label, key) in [
        ("套件", "suite"),
        ("策略", "policy"),
        ("参考", "ref"),
        ("旧候选", "previous_cand"),
        ("候选", "cand"),
    ] {
        if let Some(digest) = doc["source_hashes"][key].as_str() {
            writeln!(out, "- {label} `{digest}`").unwrap();
        }
    }
    for key in [
        "previous_sha256",
        "report_sha256",
        "changes_sha256",
        "review_sha256",
    ] {
        if let Some(pin) = doc[key].as_str() {
            writeln!(out, "- {key} `{pin}`").unwrap();
        }
    }
    out
}

pub fn finish(out: &Output, review: &[u8], history: bool, code: u8) -> Result<String> {
    let check = Inspect {
        json: None,
        summary: false,
        cursor: None,
        answer: None,
        after: None,
        dir: out.path().to_owned(),
        all: true,
        sample: None,
        agent: false,
        previous: history.then(|| out.path().join("previous.json")),
        expect: Some(storage::sha(review)),
    };
    let mut note = String::new();
    let (_, gate) = check
        .read(Some(&mut note))
        .map_err(|e| Code::Schema.err(format!("交接自检失败 {e}")))?;
    require(gate == code, Code::Schema, "交接判定不一致")?;
    require(
        note.len() <= MAX_JSON,
        Code::Limit,
        "班报超出预算，请拆分批次",
    )?;
    out.write(BRIEF, note.as_bytes())?;
    let saved = storage::bounded(storage::open_file(&out.path().join(BRIEF))?, MAX_JSON)?;
    require(
        saved == note.as_bytes(),
        Code::Schema,
        "保存的班报与生成内容不符",
    )?;
    Ok(note)
}
