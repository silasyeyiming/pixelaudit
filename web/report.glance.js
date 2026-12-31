// Read the model-input row even when the first issue is upstream. A paired
// numeric result, individual rule checks and evidence gaps are independent.
const arrayBoundary = "Arrays only. Source identity, intended color order and root cause are unverified.";
function nextCheck(c) {
  if (!quick && report.errors.length) return "Verify the suite, sample sets and original directory before accepting this batch.";
  if (!c) return "Check the sample records and policy.";
  const d = c.stages.model_input;
  if (c.jpeg && c.errors?.includes("ORIGINAL_INVALID"))
    return "Recover the original JPEG and verify its dimensions, EXIF orientation and captures.";
  if (d.quantization && [d.quantization.ref_status, d.quantization.cand_status].some(s => ["MISSING", "MISMATCH", "UNEXPECTED"].includes(s)))
    return "Check scale and zero_point on each input. Do not infer missing parameters from the other side.";
  if (c.status === "INCOMPLETE") return "Restore missing or invalid evidence for this sample. Recheck under the same policy.";
  if (d.codes.includes("NONFINITE")) return "Find the source of NaN or infinity, then recapture both inputs.";
  if (d.codes.includes("RANGE")) return "Verify the model's normalization contract and both capture points.";
  if (c.first_diff === "resized") return "Check actual resize dimensions and how each side rounded the target.";
  if (d.codes.some(k => ["SHAPE", "ABI"].includes(k))) return "Verify physical shapes, data types, layouts and channel declarations.";
  if (c.status === "PASS") return "Check each side against an independent known answer before validating model outputs.";
  return "Check source identity and the first affected stage. Capture the same original on both sides.";
}
function updateGlance(c, n) {
  const d = c.stages.model_input, m = d.metrics;
  const original = quick ? null : stageRow(c)?.current.stages.model_input;
  const relation = original?.numeric.relation ?? (quick ? view.agent.numeric : checksOf(c).model_input.numeric);
  const state = {
    EQUAL: L("数值完全相同", "Exactly equal"),
    WITHIN_TOLERANCE: L("数值不同，在容差内", "Different, within tolerance"),
    OVER_TOLERANCE: L("数值超差", "Values over tolerance"),
    DIFF: L("数值超差", "Values over tolerance"),
  };
  const numbers = m ? state[relation] : null;
  const range = interval(inputRule(report).value_range);
  const both = d.ref_codes.includes("RANGE") && d.cand_codes.includes("RANGE");
  const rules = both ? [L("双侧超出 ", "Both sides outside ") + range + " (RANGE)"] : [];
  if (!quick && report.policy.schema === 2) rules.unshift(policyLabel(report));
  const missing = [];
  if (d.quantization)
    rules.push(L("量化 · 参考 ", "Quantization · Reference ") + d.quantization.ref_status +
      L(" · 候选 ", " · Candidate ") + d.quantization.cand_status);
  if (c.jpeg) missing.push(jpegSummary(c.jpeg) + L("（套件）", " (suite)"));
  if ((quick ? report.ref_dtype === "|i1" && report.cand_dtype === "|i1" :
       d.observed_dtypes?.every(k => k === "|i1")))
    rules.push(L("INT8 原码精确比较", "Exact signed INT8 codes"));
  for (const side of ["ref", "cand"]) {
    const ref = side === "ref", name = ref ? L("参考端", "Reference") : L("候选端", "Candidate");
    const codes = d[side + "_codes"];
    const gaps = codes.filter(k => !["RANGE", "NONFINITE", "ABI", "SHAPE", "GEOMETRY", "VALUE"].includes(k));
    const violations = codes.filter(k => ["ABI", "SHAPE", "GEOMETRY"].includes(k));
    if (codes.includes("NONFINITE"))
      rules.push(ref ? L("参考端含非有限值", "Nonfinite reference") : L("候选端含非有限值", "Nonfinite candidate"));
    if (!both && codes.includes("RANGE")) rules.push(name + L("超出 ", " outside ") + range + " (RANGE)");
    if (violations.length) rules.push(name + " " + violations.join(" · "));
    if (gaps.length) {
      const absent = d.quantization?.[side + "_status"] === "MISSING" && d[side + "_shape"];
      missing.push(name + (absent ? L("缺量化参数 ", " missing quantization ") : L("缺证 ", " evidence missing ")) + gaps.join(" · "));
    }
    if (!quick && !codes.length) {
      const ok = original ? original.rules[side].status === "COMPLIANT" :
        checksOf(c).model_input[side].state === "VERIFIED";
      rules.push(name + (ok ? L("符合输入规则", " compliant") : L("未核", " unchecked")));
    }
  }
  if (quick) {
    if (d.codes.length && !m) rules.push(d.codes.join(" · "));
    if (!rules.length) rules.push(L("未应用批次规则", "No batch policy applied"));
    missing.push(L("未核原件、色序或策略值域", "Source, color order and policy range unchecked"));
  } else {
    for (const key of keyOrder) {
      if (key === "model_input") continue;
      const stage = c.stages[key];
      if (stage.status === "INCOMPLETE") missing.push(stageName[key] + " " + stage.codes.join(" · "));
    }
    if (d.status === "INCOMPLETE" && !missing.length) missing.push(d.codes.join(" · "));
    if (report.errors.length) missing.push(report.errors.join(" · "));
    if (report.mode === "input") missing.push(L("未核上游阶段", "Upstream unchecked"));
    else if (c.stages.resized.status === "SKIP") missing.push(L("未查可选缩放阶段", "Optional resize skipped"));
    if (!report.originals && !view.live) missing.push(L("未另核原件", "Originals not audited separately"));
    missing.push(L("模型效果未测", "Model effects untested"));
  }
  const card = (label, text, hint) => div("glance-part", small(label), dom("strong", "", text), small(hint));
  const values = card((quick ? "" : "#" + n + " · ") + L("输入数值", "Input values"),
    numbers || L("无法逐点比较", "Values unavailable"),
    L("超差像素 ", "Pixels over tolerance ") + (m ? count(m.different_pixels) : L("未知", "unknown")) +
    (m ? L(" · 最大绝对差 ", " · Max error ") + fmt(m.max_abs) : " · " + d.codes.join(" / ")));
  const policy = card(L("各端规则", "Rules by side"),
    rules.join(" · ") || L("未核", "Unchecked"),
    quick ? L("仅检查原始数组", "Arrays only") : d.codes.includes("RANGE") ?
      L("请核对模型归一化规则和采集位置", "Check normalization rules and capture points") :
      L("输入判定 ", "Input verdict ") + c.final_input);
  const coverage = card(L("缺口与未测项", "Missing or unchecked"), missing.join(" · "),
    L("整批", "Batch") + " · " + report.status + " / " + report.exit_code);
  if (quick) coverage.lastElementChild.textContent = report.status + " / " + report.exit_code;
  if (m?.max_at_xyc) {
    const peak = m.max_at_xyc;
    const link = btn(L("定位峰值 ", "Locate peak ") + coordinate(peak), () => {
      const entry = view.preview.items[c.id + "/model_input"];
      if (entry?.pixels) inspect("model_input", true);
      else jump("model_input");
    });
    link.id = "glance-peak";
    values.append(link);
  }
  $("glance").replaceChildren(values, policy, coverage);
}

// Source identity and decoder behavior are separate observations. A JPEG
// metadata match does not imply equal captured BGR bytes.
function jpegSummary(j) {
  const coding = j.coding === "progressive" ? L("渐进式", "progressive") : L("基线", "baseline");
  return "JPEG " + coding + " · " + dims(j.encoded_wh) + " · EXIF " +
    (j.exif_orientation ?? L("无方向标签", "orientation absent"));
}
function jpegNote(c, original) {
  if (!c.jpeg && !original?.jpeg) return "";
  const facts = [];
  if (c.jpeg) facts.push(L("套件声明 ", "Suite declares ") + jpegSummary(c.jpeg));
  if (original?.jpeg) {
    facts.push(L("原件实测 ", "Observed original ") + jpegSummary(original.jpeg));
    facts.push("JPEG " + (original.jpeg_match ? "MATCH" : "MISMATCH"));
  } else {
    facts.push(L("未另核 JPEG 标签", "JPEG metadata not independently verified"));
  }
  facts.push(L("按编码尺寸读取 RGB8，不自动旋转 EXIF 或应用 ICC。两端实际 BGR 像素见解码阶段。",
    "Original check uses encoded RGB8 dimensions, without EXIF rotation or ICC transforms. Inspect decoded captures for the actual BGR pixels."));
  return " · " + facts.join(" · ");
}
function scaleLabel(meta) {
  return meta ? "scale " + meta.scale + " · zero_point " + meta.zero_point : L("未声明", "Not supplied");
}
function typedEvidence(c) {
  const d = c.stages.model_input;
  const types = quick ? [report.ref_dtype, report.cand_dtype] : d.observed_dtypes;
  if (!types && !d.quantization || quick && !types.some(k => ["<f2", "|i1"].includes(k))) return [];
  const names = (types || [null, null]).map(t => t ? rgbaName(t) + " (" + t + ")" : L("未知", "Unknown"));
  const info = [
    dom("strong", "", L("原始类型", "Recorded dtypes")),
    div("", L("参考端 ", "Reference ") + names[0] + L(" · 候选端 ", " · Candidate ") + names[1]),
  ];
  if (types?.every(t => t === "<f2"))
    info.push(small(L("原生小端 FP16，逐值提升精度计算误差。FP16 往返试算独立于原始测量。",
      "Native little-endian FP16. Errors use promoted values. A round-trip trial is separate from this measurement.")));
  if (types?.every(t => t === "|i1"))
    info.push(small(L("INT8 原码为 −128 至 127，逐值精确比较。正式结论还取决于各端规则和证据。",
      "Signed INT8 codes from −128 to 127 are compared exactly. Side rules and evidence also determine the verdict.")));
  if (types?.[0] && types?.[1] && types[0] !== types[1])
    info.push(small(L("原始类型不同，未作跨类型数值比较。", "Different dtypes. Cross-type values were not compared.")));
  const q = d.quantization;
  if (q) {
    info.push(dom("strong", "", L("每张量量化", "Per-tensor quantization")));
    info.push(div("", L("策略 ", "Policy ") + scaleLabel(q.expected)));
    for (const side of ["ref","cand"]) {
      info.push(div("", sides[side] + " · " + q[side+"_status"] + " · " + scaleLabel(q[side])));
    }
    const maximum = q.dequantized_max_abs;
    info.push(small(maximum == null ?
      L("反量化试算不可用。请分别核对已采集的参数及原码。", "No dequantization result. Check each recorded scale, zero point and raw code.") :
      L("反量化最大绝对差 ", "Dequantized max error ") + maximum +
      L(" · 仅供诊断，原码判定不变。", " · Diagnostic only. The raw-code verdict is unchanged.")));
  }
  return info;
}
