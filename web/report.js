"use strict";
// A large finite float may become a bare integer in JSON.stringify. Readers
// with arbitrary-precision integers can then see a different mathematical
// value. Only touch complete numeric tokens, including scalar array entries.
// The fallback uses the line structure of indented JSON. A literal newline
// within a string is escaped by JSON.stringify and cannot create a line.
function handoffJson(data) {
  if (typeof JSON.rawJSON === "function")
    return JSON.stringify(
      data,
      (_, n) =>
        typeof n === "number" && Math.abs(n) > Number.MAX_SAFE_INTEGER ? JSON.rawJSON(n.toExponential()) : n,
      2,
    );
  return JSON.stringify(data, null, 2)
    .split("\n")
    .map((line) =>
      line.replace(/^(\s*(?:"\w+": )?)(-?\d{16,21})(,?)$/, (original, prefix, digits, comma) =>
        Number.isSafeInteger(Number(digits)) ? original : prefix + Number(digits).toExponential() + comma,
      ),
    )
    .join("\n");
}
(async () => {
  const $ = (id) => document.getElementById(id);
  const dom = (tag, cls, ...items) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...items);
    return n;
  };
  const div = (cls, ...items) => dom("div", cls, ...items);
  const small = (t) => dom("small", "", t);
  const mono = (t) => dom("code", "", t);
  const btn = (text, onClick) => {
    const b = dom("button", "", text);
    b.onclick = onClick;
    return b;
  };
  const choices = (s, items) => {
    s.replaceChildren(...items.map(([k, v]) => new Option(v, k)));
  };
  const keyOrder = ["decoded", "resized", "letterbox", "model_input"];
  const stageName = { decoded: "解码后", resized: "缩放后", letterbox: "补边后", model_input: "模型输入" };
  const labels = {
    PASS: "通过",
    DIFF: "有差异",
    INCOMPLETE: "证据不足",
    SKIP: "跳过",
    resolved: "差异消失",
    persistent: "仍有差异",
    new: "新增差异",
    unverified: "无法复验",
    unchanged: "持续通过",
  };
  const symbols = { PASS: "✓", DIFF: "△", INCOMPLETE: "!", SKIP: "–" };
  const rank = { INCOMPLETE: 0, DIFF: 1, PASS: 2 };
  const inputDiff = (c) =>
    c.stages.model_input.codes.some((k) => ["SHAPE", "ABI", "NONFINITE", "RANGE", "VALUE"].includes(k));
  const matches = (c, s) =>
    !s || (s === "ANOMALY" ? c.status !== "PASS" : s === "DIFF" ? !!c.first_diff :
           s === "INPUT_DIFF" ? inputDiff(c) : s === c.status || s === changeFor(c));
  const caseLabel = (c) => {
    if (!c.first_diff) return labels[c.status];
    const codes = c.stages[c.first_diff].codes;
    const prefix = c.status === "INCOMPLETE" ? "证据不足 + " : "";
    if (codes.includes("ABI")) return prefix + (c.first_diff === "model_input" ? "输入约定违规" : "接口约定违规");
    if (codes.includes("GEOMETRY")) return prefix + "几何约定违规";
    if (codes.includes("SHAPE")) return prefix + (view.answer3 ? "形状不符" : "超差（尺寸约定）");
    if (codes.includes("NONFINITE")) return prefix + "含非有限值";
    if (codes.includes("RANGE")) return prefix + "值域违规";
    return prefix + "数值超差";
  };
  const statusLabel = (s) => {
    if (!quick && s === "DIFF") return "未通过";
    if (!quick && s === "persistent") return "样本仍未通过";
    return (s === "resolved" && !view.job ? "快照" : "") + labels[s];
  };
  const badge = (s, big = false) =>
    dom("span", "tag " + s + (big ? " big" : ""), [symbols[s], statusLabel(s)].filter(Boolean).join(" "));
  const count = (n) => n.toLocaleString("en-US");
  const fmt = (n) => (n === 0 ? "0" : Number(n.toPrecision(6)).toString());
  const dims = (a) => (a ? a.join(" × ") : "未采集");
  const point = (a) => (a ? "(" + a.join(", ") + ")" : "—");
  const coordinate = (a) => "[" + a.join(", ") + "]";
  const modeLabel = (m) => (m === "input" ? "仅查输入" : "完整诊断");
  const list = JSON.parse($("payload").textContent);
  async function inflate(data) {
    const compressed = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
    const stream = new Blob([compressed]).stream().pipeThrough(new DecompressionStream("deflate"));
    return new Response(stream).arrayBuffer();
  }
  try {
    const decoder = new TextDecoder("utf-8", { fatal: true });
    for (const v of list)
      for (const key of ["raw", "handoffs", "explain", "review", "answer2", "answer3", "groups"]) {
        const packed = key + "_zlib";
        if (!(packed in v)) continue;
        const raw = decoder.decode(await inflate(v[packed]));
        // Keep the original report string byte-for-byte for JSON export.
        if (key === "review") v.review_raw = raw;
        else v[key] = key === "raw" ? raw : JSON.parse(raw);
        delete v[packed];
      }
  } catch {
    $("overview").replaceChildren(
      div(
        "warning",
        "无法解压报告。请确认 HTML 完整，并使用支持 DecompressionStream 的现代浏览器，或直接阅读配套的 JSON 文件。",
      ),
    );
    $("download").disabled = true;
    $("detail").hidden = true;
    $("evidence").hidden = true;
    return;
  }
  // A summary can be sparse and any numbered projection can arrive in a
  // different order. Only the original report defines the ordinal.
  function numbered(rows, size, field = "sample", complete = true) {
    const index = new Map();
    for (const row of rows) {
      const n = row[field];
      if (!Number.isInteger(n) || n < 1 || n > size || index.has(n)) throw Error("sample");
      index.set(n, row);
    }
    if (complete && index.size !== size) throw Error("incomplete index");
    return index;
  }
  // The complete projection is written by the engine. Never infer an old
  // declaration from a fault code, a sample position from an input ID, or a
  // verdict from pixels. This consistency check does not authenticate HTML.
  function indexAnswer(v, r) {
    const a = v.answer2;
    const history = a.checks.history;
    const counts = v.agent.summary;
    if (!v.review || a.format !== "pixelaudit.answer/2" ||
        a.status !== r.status || a.exit_code !== r.exit_code || a.scope !== r.scope ||
        a.report_sha256 !== v.review.report_sha256 || a.evidence_sha256 !== v.review.evidence_sha256 ||
        a.previous_sha256 !== v.review.previous_sha256 || a.changes_sha256 !== v.review.changes_sha256 ||
        Object.keys(counts).some(k => a.summary[k] !== counts[k]) ||
        a.focus.returned !== counts.total || a.focus.remaining !== 0 ||
        !(v.changes ? ["REPORT_ONLY", "RECOMPUTED"].includes(history) : history === "NONE"))
      throw Error("inconsistent batch evidence");
    const rows = numbered(a.focus.items, counts.total);
    const changes = v.changes && new Map(v.changes.cases.map(c => [c.id, c.change]));
    for (const [n, row] of rows) {
      const original = r.cases[n - 1], m = original.stages.model_input.metrics;
      const now = row.current, input = now.model_input;
      if (row.change !== changes?.get(original.id) || !!row.previous !== !!changes ||
          now.status !== original.status || now.first_diff !== original.first_diff ||
          now.final_input !== original.final_input || !Array.isArray(row.gaps) || !Array.isArray(row.contracts))
        throw Error("inconsistent sample evidence");
      const invalid = original.stages.model_input.codes.some(code => ["RANGE", "NONFINITE"].includes(code));
      if (m && !invalid && (m.max_abs !== input.max_abs || m.different_elements !== input.over_tolerance_elements ||
                m.different_pixels !== input.over_tolerance_pixels ||
                JSON.stringify(input.max_at_xyc) !== JSON.stringify(m.max_at_xyc)))
        throw Error("inconsistent input metrics");
      if ((!m || invalid) && [input.nonzero_elements, input.over_tolerance_elements, input.max_abs].some(v => v != null))
        throw Error("unavailable input metrics");
      if (history === "REPORT_ONLY" &&
          (row.previous.model_input.nonzero_elements != null ||
           row.contracts.some(d => d.field !== "shape" && d.previous !== "UNKNOWN")))
        throw Error("unrecorded history");
    }
    v.answers = rows;
  }
  // Only the closed vocabulary of answer/3 focus.items is copyable. Exclude
  // free text, optional local trials, identifiers and paths. This is a privacy
  // guard, not an authenticity check. For that use inspect with a trusted pin.
  const factKeys = new Set(`sample current previous change gaps issues status first_diff first_numeric first_contract
    final_input geometry stages decoded resized letterbox model_input relation ref cand evidence origin
    pad_ltrb resized_wh valid_xyxy_exclusive codes ref_codes cand_codes coverage numeric rules semantics
    max_abs max_at_xyc mean_abs nonzero_elements nonzero_reason nonzero_source first_over_reason first_over_xyc
    over_tolerance_elements over_tolerance_pixels reason source expected value_range wh wh_source declared
    channels dtype layout range shape stage code side field observed_current observed_previous`.split(/\s+/));
  const factTokens = new Set(`<f4 |u1 BGR RGB HWC NCHW NHWC ABI AGREE BASELINE_CHANGED CASE_SET COMPARABLE
    COMPLIANT CONFLICT DERIVED DIFF EQUAL EVIDENCE_GAP GEOMETRY GEOMETRY_INVALID GEOMETRY_MISSING HASH INCOMPLETE
    IO LIMIT MISSING NEW NONFINITE NOT_APPLICABLE NOT_CHECKED NOT_COMPARABLE NOT_DECLARED NOT_RECORDED
    NO_LONGER_OBSERVED NO_RECORD OBSERVED OPTIONAL_CHECKED OPTIONAL_MISSING OPTIONAL_SKIPPED ORIGINAL_INVALID
    OUT_OF_SCOPE OVER_TOLERANCE PASS PERSISTENT PHYSICAL_ABI_MISMATCH POLICY PREVIOUS_REPORT RANGE REPORT
    REPORT_ONLY REQUIRED_CHECKED REQUIRED_MISSING SCAN SCHEMA SHAPE SHAPE_MISMATCH SIDE_REPORTED SKIP SKIPPED
    SOURCE_MISMATCH SUITE UNAVAILABLE UNKNOWN UNSAFE_PATH UNVERIFIED VALUE WITHIN_TOLERANCE ZERO_MAXIMUM
    cand channels decoded derived dtype layout letterbox model_input new observed pair persistent ref
    resized resolved synthetic unchanged unverified`.split(/\s+/));
  function safeStageRow(x) {
    if (x === null || typeof x === "boolean") return true;
    if (typeof x === "number") return Number.isFinite(x);
    if (typeof x === "string") return factTokens.has(x);
    if (Array.isArray(x)) return x.every(safeStageRow);
    return Object.keys(x).every(k => factKeys.has(k) && safeStageRow(x[k]));
  }
  // Match the two redacted projections to the same report and sample numbers.
  // The browser does not re-run comparisons, infer missing history or open files.
  function indexStages(v, r) {
    const a = v.answer3, old = v.answer2;
    const eq = (x, y) => JSON.stringify(x) === JSON.stringify(y);
    const differs = (x, y, keys) => keys.some(k => !eq(x[k], y[k]));
    if (!old || a.format !== "pixelaudit.answer/3" || a.redacted !== true ||
        a.operation_status !== "OK" || a.focus.selection !== "all" ||
        a.focus.remaining !== 0 || a.focus.returned !== r.cases.length || a.focus.total !== r.cases.length ||
        differs(a, old, ["status", "command", "scope", "exit_code", "mode", "engine_version",
          "decision", "summary", "atol", "rtol", "target_wh", "comparable", "skipped", "changes",
          "review_sha256", "report_sha256", "evidence_sha256", "previous_sha256", "changes_sha256"]) ||
        differs(a.checks, old.checks, ["current", "history", "archive", "build"]) ||
        ["within_side_continuity", "model_effect", "propagation"].some(k => a.checks[k] !== "NOT_CHECKED"))
      throw Error("inconsistent stage projection");
    const rows = numbered(a.focus.items, r.cases.length);
    for (const [n, row] of rows) {
      const from = v.answers.get(n);
      if (!safeStageRow(row) || differs(row, from, ["gaps", "change"]) || !!row.previous !== !!from.previous ||
          !Array.isArray(row.issues)) throw Error("inconsistent issues");
      for (const round of row.previous ? ["current", "previous"] : ["current"]) {
        const item = row[round], prior = round === "previous";
        if (differs(item, from[round], ["status", "first_diff", "final_input"]) ||
            !item.geometry || ![item.first_numeric, item.first_contract].every(k => k === null || keyOrder.includes(k)))
          throw Error("inconsistent round");
        for (const key of keyOrder) {
          const stage = item.stages[key], m = stage.numeric;
          if (!stage.rules.expected || !stage.rules.ref || !stage.rules.cand ||
              m.source !== (prior ? "PREVIOUS_REPORT" : "REPORT") ||
              !Array.isArray(stage.codes) || !Array.isArray(stage.ref_codes) || !Array.isArray(stage.cand_codes))
            throw Error("missing rules");
          const older = key === "model_input" ? from[round].model_input : from[round].stages?.[key];
          if (older && ["max_abs", "max_at_xyc", "nonzero_elements", "over_tolerance_elements",
              "over_tolerance_pixels", "first_over_xyc"].some(k => older[k] != null && !eq(older[k], m[k])))
            throw Error("inconsistent stage record");
          if (prior) {
            if (a.checks.history === "REPORT_ONLY" && (stage.rules.ref.declared !== null ||
                stage.rules.cand.declared !== null || m.nonzero_elements !== null || m.first_over_xyc !== null))
              throw Error("unrecorded previous facts");
            continue;
          }
          const raw = r.cases[n - 1].stages[key], metrics = raw.metrics;
          const original = v.reviewRows.get(n).stages[key].numeric;
          const equivalent = { DIFF: "OVER_TOLERANCE", SKIP: "UNAVAILABLE" }[original] || original;
          if (differs(stage, raw, ["status", "codes", "ref_codes", "cand_codes"]) ||
              m.relation !== equivalent || m.mean_abs !== (metrics?.mean_abs ?? null) ||
              m.max_abs !== (metrics?.max_abs ?? null) || !eq(m.max_at_xyc, metrics?.max_at_xyc ?? null) ||
              m.over_tolerance_elements !== (metrics?.different_elements ?? null) ||
              m.over_tolerance_pixels !== (metrics?.different_pixels ?? null))
            throw Error("inconsistent stage metrics");
        }
      }
    }
    v.stageRows = rows;
  }
  // The Rust comparison supplied these groups. Reject a stale projection,
  // including an overlap at a range boundary, before enabling any shortcuts.
  function indexGroups(v, r) {
    if (!v.stageRows || !Array.isArray(v.groups) || !v.groups.length || v.groups.length > r.cases.length)
      throw Error("group index missing");
    const seen = new Set();
    const equal = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    // These checks only use facts actually embedded in the HTML. A prior
    // report, raw inputs and signatures still need an independent reader.
    const sameObservation = n => {
      const row = v.stageRows.get(n), saved = v.reviewRows.get(n);
      const shapes = keyOrder.map(k => {
        const f = r.cases[n - 1].stages[k];
        return [f.ref_shape, f.cand_shape];
      });
      return JSON.stringify([row, shapes, saved.original, saved.attachments],
        (key, value) => ["sample", "mean_abs", "max_abs"].includes(key) ? undefined : value);
    };
    const accumulate = (peaks, k, n, value) => {
      if (value == null) return;
      if (!Number.isFinite(value)) throw Error("invalid peak");
      const p = peaks[k] ||= { min: value, max: value, min_sample: n, max_sample: n };
      if (value < p.min) { p.min = value; p.min_sample = n; }
      if (value > p.max) { p.max = value; p.max_sample = n; }
    };
    const verify = (actual, expected) => {
      if (expected == null ? actual !== null :
          !actual || Object.keys(expected).some(k => actual[k] !== expected[k]))
        throw Error("inconsistent group extrema");
    };
    for (const g of v.groups) {
      let end = 0, sum = 0, observation;
      const current = {}, previous = {};
      if (!!g.previous_max_abs !== !!v.changes) throw Error("inconsistent group history");
      if (!Array.isArray(g.members) || !g.members.length ||
          g.members[0][0] !== g.representative || g.members.length > r.cases.length)
        throw Error("invalid representative");
      for (const pair of g.members) {
        if (!Array.isArray(pair) || pair.length !== 2 || !pair.every(Number.isInteger))
          throw Error("invalid interval");
        const [lo, hi] = pair;
        if (lo <= end || lo > hi || hi > r.cases.length) throw Error("invalid interval bounds");
        end = hi;
        for (let n = lo; n <= hi; ++n) {
          const row = v.stageRows.get(n);
          if (seen.has(n) || !row || (row.change ?? null) !== g.change ||
              !equal(row.gaps, g.gaps) || !equal(row.issues, g.issues) ||
              ["status", "first_diff", "first_numeric", "first_contract", "final_input"]
                .some(k => row.current[k] !== g[k])) throw Error("different observation");
          seen.add(n);
          ++sum;
          for (const k of keyOrder) {
            const f = row.current.stages[k], s = g.stages[k];
            if (["status", "semantics", "coverage"].some(key => s[key] !== f[key]) ||
                ["relation", "reason", "over_tolerance_pixels", "over_tolerance_elements",
                  "nonzero_elements", "first_over_xyc", "max_at_xyc"].some(key => !equal(s[key], f.numeric[key])))
              throw Error("different metric");
            const raw = r.cases[n - 1].stages[k];
            for (const side of ["ref_shape", "cand_shape"]) {
              if (!equal(s[side], raw.codes.includes("SHAPE") ? raw[side] : undefined))
                throw Error("inconsistent group shape");
            }
            accumulate(current, k, n, f.numeric.max_abs);
            if (row.previous) accumulate(previous, k, n, row.previous.stages[k].numeric.max_abs);
          }
          if (g.count > 1) {
            const key = sameObservation(n);
            if (sum === 1) observation = key;
            if (observation !== key) throw Error("mixed observations");
          }
        }
      }
      for (const k of keyOrder) {
        verify(g.stages[k].max_abs, current[k]);
        if (v.changes) verify(g.previous_max_abs[k], previous[k]);
      }
      if (sum !== g.count) throw Error("wrong group count");
    }
    if (seen.size !== r.cases.length) throw Error("missing sample");
  }
  function indexView(v) {
    const r = JSON.parse(v.raw);
    if (r.format) return; // A bare NPY pair has no sample ordinals.
    const total = r.cases.length;
    v.bySample = numbered(v.handoffs, total, "selected_sample");
    if (v.explain) v.trials = numbered(v.explain.cases, total);
    const summary = numbered(v.agent.cases, total, "sample", false);
    if (r.originals) v.originals = numbered(r.originals.cases, total);
    if (v.review_raw !== undefined) {
      const review = JSON.parse(v.review_raw);
      if (
        review.format !== "pixelaudit.review/1" ||
        review.report_sha256 !== v.agent.report_sha256 ||
        review.attachments_sha256 !== v.agent.attachments_sha256 ||
        review.previous_sha256 !== v.agent.previous_sha256 ||
        review.changes_sha256 !== v.agent.changes_sha256 ||
        review.explain_sha256 !== (v.agent.explain_sha256 || v.bySample.get(1)?.explain_sha256) ||
        review.status !== r.status ||
        review.exit_code !== r.exit_code ||
        review.originals.requested !== !!r.originals ||
        typeof review.ticket !== "string" ||
        Object.keys(v.agent.summary).some((k) => review.summary[k] !== v.agent.summary[k])
      ) throw Error("inconsistent review");
      v.review = review;
      v.reviewRows = numbered(review.cases, total);
      if (review.action.sample !== null && !v.reviewRows.has(review.action.sample)) throw Error("action");
      const shown = new Set(review.ticket_samples);
      if (
        shown.size !== review.ticket_samples.length ||
        review.ticket_samples.some((n) => !v.reviewRows.has(n) || v.reviewRows.get(n).status === "PASS") ||
        review.ticket_omitted !== total - review.summary.passed - shown.size
      ) throw Error("ticket ordinals");
    }
    if (v.answer2 !== undefined) indexAnswer(v, r);
    if (v.answer3 !== undefined) indexStages(v, r);
    if (v.groups !== undefined) {
      // An older report without the detailed projection cannot support
      // group links, even if a partial export retained a groups member.
      if (v.answer3 === undefined) delete v.groups;
      else indexGroups(v, r);
    }
    for (const [n, patch] of v.bySample) {
      const original = r.cases[n - 1], row = patch.cases[0];
      if (patch.cases.length !== 1 || row.sample !== n) throw Error("handoff");
      const trial = v.trials?.get(n);
      const projected = [row];
      if (summary.has(n)) projected.push(summary.get(n));
      if (v.reviewRows) {
        const reviewCase = v.reviewRows.get(n);
        projected.push(reviewCase);
      }
      for (const item of projected) {
        if (item.status !== original.status || item.first_diff !== original.first_diff ||
            item.final_input !== original.final_input) throw Error("different case");
        const png = v.originals?.get(n);
        for (const k of ["reason", "decoded", "size_match", "suite_match", "ref_match", "cand_match"]) {
          if (item.original?.[k] !== png?.[k]) throw Error("original association");
        }
        if (item.explain && (item.explain.padding.status !== trial?.padding.status ||
            item.explain.fp16.status !== trial?.fp16.status)) throw Error("different trial");
      }
    }
  }
  try {
    list.forEach(indexView);
  } catch {
    $("overview").replaceChildren(
      div("warning", "报告样本序号缺失、重复或明细不匹配。请从可信来源取回完整结果目录并核对原报告。"),
    );
    $("download").disabled = true;
    $("detail").hidden = true;
    $("evidence").hidden = true;
    return;
  }
  const isDemo = list.length > 1;
  const titleOf = (v) => {
    const r = JSON.parse(v.raw);
    if (v.changes) return v.job ? "构建复验" : "快照复验";
    if (r.mode === "input") return "仅查输入";
    if (r.status === "INCOMPLETE") return r.cases.some((c) => c.first_diff) ? "缺项与超差" : "缺少证据";
    return "完整诊断";
  };
  let view,
    report,
    records,
    filtered,
    quick,
    selected,
    active,
    scene,
    generation = 0;
  let byId = new Map(),
    serials = new Map();
  const changeFor = (c) => byId.get(c.id);
  // Keep the report index stable across sorting, filters and copied handoffs.
  const sampleOf = (c) => serials.get(c);
  const stageRow = (c) => view.stageRows?.get(sampleOf(c));
  const handoff = (c) => view.bySample.get(sampleOf(c));
  const checksOf = (c) => handoff(c).cases[0].checks;
  const rgbaName = (x) => (x === "|u1" ? "uint8" : "float32");
  const keys = () => (quick ? ["model_input"] : keyOrder);
  const initialStage = (c) =>
    isDemo ? "model_input" : c.first_diff || keys().find((k) => c.stages[k].status === "INCOMPLETE") || "model_input";
  const contextOf = (c) => view.preview.context[c.id];
  const declaration = (c, key, side) => contextOf(c)?.declared[key]?.[side === "ref" ? 0 : 1];
  function describeDeclaration(c, key, side) {
    const meta = declaration(c, key, side);
    if (!meta) return "";
    return [rgbaName(meta.dtype), meta.layout, meta.channels].join(" · ");
  }
  function dimensions(s, key, side, c = selected) {
    if (!s) return null;
    const layout = quick ? report[side + "_layout"] : declaration(c, key, side)?.layout;
    if (layout === "NCHW" && s.length === 4 && s[1] === 3) return [s[3], s[2]];
    if (layout === "NHWC" && s.length === 4 && s[3] === 3) return [s[2], s[1]];
    if (layout === "HWC" && s.length === 3 && s[2] === 3) return [s[1], s[0]];
    return null;
  }
  function describeDifference(c) {
    if (!c.first_diff) return c.status === "PASS" ? "在当前策略下通过" : "证据不足，无法完成检查";
    const k = c.first_diff;
    const d = c.stages[k];
    const a = dimensions(d.ref_shape, k, "ref", c),
      b = dimensions(d.cand_shape, k, "cand", c);
    if (a && b && d.codes.includes("SHAPE") && !d.codes.includes("ABI")) {
      const changes = ["宽度", "高度"]
        .map((v, i) => (a[i] !== b[i] ? v + "相差 " + Math.abs(a[i] - b[i]) + " px" : ""))
        .filter(Boolean);
      if (changes.length) return stageName[k] + "，" + changes.join("，");
      return stageName[k] + "，两端尺寸均不符合约定";
    }
    return stageName[k] + " · " + caseLabel(c);
  }
  const originalOf = (c) => view.originals?.get(sampleOf(c));
  const reviewOf = (c) => view.reviewRows?.get(sampleOf(c));
  const originalReasons = {
    MISSING: "缺少 PNG 原件",
    ALIAS: "原件文件名或别名有歧义",
    UNSAFE_PATH: "原件路径不安全",
    IO: "原件读取失败",
    LIMIT: "原件超出读取限制",
    INVALID_PNG: "原件无法按 RGB8 PNG 解码",
    SIZE_MISMATCH: "原件尺寸与套件不符",
    HASH_MISMATCH: "原件摘要与套件不符",
    SOURCE_MISMATCH: "原件与采集声明未能对应",
  };
  const liveScope = "现场已按套件读取 PNG 并核对采集绑定，未另做 --originals 目录核验。";
  function sourceLine(c) {
    const original = originalOf(c);
    if (!original && view.live) return liveScope;
    if (!original) return "未核原件 · 只核对套件和两端声明，未读取 PNG 实物";
    const claims = {
      MATCH: "相符", MISMATCH: "不符", UNCHECKED: "未核", INVALID: "无效", NO_RECORD: "缺记录",
    };
    const result = (b) => b == null ? "未核" : b ? "相符" : "不符";
    return [
      original.reason ? originalReasons[original.reason] || original.reason : "原件已核",
      "解码" + (original.decoded == null ? "未核" : original.decoded ? "成功" : "失败"),
      "尺寸" + result(original.size_match),
      "套件摘要" + result(original.suite_match),
      "参考声明" + claims[original.ref_match],
      "候选声明" + claims[original.cand_match],
    ].join(" · ");
  }
  function sampleLink(n, title) {
    const link = btn(title, () => {
      $("status").value = "";
      $("query").value = "#" + n;
      filter();
      $("brief").focus({ preventScroll: true });
      $("brief").scrollIntoView({ block: "start" });
    });
    link.setAttribute("aria-label", "查看原报告样本 #" + n);
    return link;
  }
  function reviewPanel(review, actions) {
    const source = review.originals;
    const scope = source.requested
      ? "PNG 与两端声明 · 通过 " + source.verified + " / " + review.summary.total +
        " · 未通过 " + source.failed + (source.extra ? " · 额外项 " + source.extra : "")
      : view.live ? "双端现场采集 · 网页仅展示当时的记录" : "未核原件 · 仅核对套件与两端声明";
    const heading = div("row", dom("strong", "", "整批交接"), small(scope));
    const ticket = div("ticket");
    ticket.id = "ticket-text";
    // The archived ticket covers the comparison, not the enclosing pair.
    // Clarify the scope in the human view only. Never change review.json.
    const ticketText = view.live ? review.ticket.replace("未核原件。", liveScope) : review.ticket;
    const shown = new Set(review.ticket_samples);
    for (const part of ticketText.split(/(#[1-9]\d*)/g)) {
      const n = Number(part.slice(1));
      ticket.append(/^#[1-9]\d*$/.test(part) && shown.has(n) ? sampleLink(n, part) : part);
    }
    const main = div("review-main", heading, ticket);
    if (review.ticket_omitted) {
      const other = div("other-cases", small("说明外的异常"));
      // Preserve the formal order even if the projection has been permuted.
      const rows = report.cases.map((c) => view.reviewRows.get(sampleOf(c)))
        .filter((row) => row.status !== "PASS" && !shown.has(row.sample));
      for (const row of rows.slice(0, 3)) {
        const stage = stageName[row.first_diff] || labels[row.status];
        const detail = row.explain?.padding.status === "CONTENT_DIFF" ? " · 内容区仍有差异" : "";
        other.append(sampleLink(row.sample, "#" + row.sample + " " + stage + detail));
      }
      if (rows.length > 3) other.append(small("其余 " + (rows.length - 3) + " 例见全表"));
      main.append(other);
    }
    const feedback = small("");
    feedback.setAttribute("role", "status");
    const copy = btn("复制交接说明", async () => {
      try {
        await navigator.clipboard.writeText(ticketText);
        feedback.textContent = "已复制整批说明";
      } catch {
        previewCopy("整批交接说明", "剪贴板不可用，已全选。请手动复制。", ticketText);
        field.focus();
        field.select();
      }
    });
    copy.id = "copy-ticket";
    const download = btn("下载全表 JSON", () => downloadJson("review.json", view.review_raw));
    download.id = "download-review";
    const tools = div("review-actions", copy, download);
    if (view.answer2) {
      const answer = view.answer3 || view.answer2;
      const note = btn("复制整批结论", () => {
        const changes = answer.changes
          ? Object.entries(answer.changes).map(([key, n]) => statusLabel(key) + " " + n).join(" · ") + "\n"
          : "";
        const rows = answer.focus.items.filter(row => row.current.status !== "PASS" || row.change === "resolved");
        const details = rows.slice(0, 8).map(row => {
          const m = row.current.stages?.model_input?.numeric || row.current.model_input;
          const desc = ["#" + row.sample, row.change ? statusLabel(row.change) : "", row.current.status,
            ...(view.answer3 ? [
              "首次数值超差 " + firstStage(row.current.first_numeric),
              "首次规范冲突 " + firstStage(row.current.first_contract),
              "输入原位数值 " + relation(m), ...row.issues.map(issueText),
            ] : ["首个确认差异 " + (stageName[row.current.first_diff] || "未确认")]), gapsIn(row),
            "最终输入 " + row.current.final_input];
          if (m.over_tolerance_elements != null)
            desc.push("非零 " + known(m.nonzero_elements) + "，超差 " + m.over_tolerance_elements + " 个元素");
          if (m.max_abs != null)
            desc.push("峰值 " + m.max_abs + (m.max_at_xyc ? " " + coordinate(m.max_at_xyc) : ""));
          return desc.filter(Boolean).join(" · ");
        });
        if (rows.length > details.length) details.push("另有 " + (rows.length - details.length) + " 例未展开。");
        const provenance = "review.json SHA-256  " + answer.review_sha256 + "（请另向可信来源核对）";
        previewCopy("整批结论", "列出本次异常和已核验恢复项，最多展开 8 例。", [
          ticketText, view.answer3 && scopeLimit(), skippedLine(), historyLabel[answer.checks.history],
          changes + details.join("\n"), provenance,
        ].filter(Boolean).join("\n"));
      });
      note.id = "copy-batch-note";
      note.setAttribute("aria-haspopup", "dialog");
      actions.append(note);
    }
    if (!view.job && report.status !== "INCOMPLETE") {
      const repeat = btn("复制复验命令", recheckCommand);
      repeat.id = "copy-command";
      repeat.setAttribute("aria-haspopup", "dialog");
      (actions || tools).append(repeat);
    }
    tools.append(feedback);
    const limits = dom(
      "details",
      "",
      dom("summary", "", "离线交接需要带什么？"),
      div("small", "只看结论可携带单个 HTML。核对材料请带完整结果目录和独立取得的可信摘要，复验另需旧报告。"),
      div("small", "重算还需原套件、策略和双端快照。核过原件的批次另需原始 PNG。网页不会重新核实材料或当前构建。"),
      div("small", "请按敏感资料保管整份目录。说明可省略异常明细，下载的 review.json 需与整套文件一起核对。"),
    );
    if (records.length > 1) {
      const filters = div("row", limits);
      for (const [label, value] of [["只看异常", "ANOMALY"], ["查看全部", ""]]) {
        const shortcut = btn(label, () => {
          $("query").value = "";
          $("status").value = value;
          filter();
          $("sample").focus();
        });
        shortcut.className = "review-filter";
        shortcut.dataset.filter = value;
        (actions || filters).append(shortcut);
      }
      main.append(filters);
    } else main.append(limits);
    const panel = div("review-panel", main, tools);
    panel.id = "review";
    return panel;
  }
  function overview() {
    const r = report,
      box = $("overview"),
      single = records.length === 1,
      c = records[0];
    let title = quick
      ? r.status === "PASS"
        ? "两份数组在当前容差内一致"
        : r.result.codes.includes("SHAPE")
          ? "数组形状不同"
          : r.result.codes.includes("ABI")
            ? "类型或布局不同"
            : r.result.codes.includes("NONFINITE")
              ? "数组中存在非有限值"
              : "两份数组的数值超差"
      : r.errors.length
        ? view.review?.originals.extra ? "原件目录有额外项" : "样本集合与套件不一致"
        : r.status === "INCOMPLETE"
          ? "证据不足" + (records.some((c) => c.first_diff) ? "，仍有已确认的差异" : "")
          : view.changes && r.status === "PASS"
            ? view.job
              ? "构建复验通过，当前样本均符合策略"
              : "快照复验通过，未核验本次构建"
            : r.status === "PASS"
              ? r.mode === "input"
                ? "最终输入在容差内一致"
                : "全部已检查阶段通过"
              : single
                ? describeDifference(c)
                : "发现 " + view.agent.summary.confirmed_diff + " 个已确认差异的样本";
    const answer = view.answer3 || view.answer2;
    const priority = answer && view.review.action.sample;
    if (priority && r.status === "INCOMPLETE" && !r.errors.length)
      title = "暂缓交付，先核对第 " + priority + " 例";
    const scope = quick
      ? "快速检查  /  NPY 数组"
      : (r.scope === "synthetic" ? "合成示例" : view.live ? "双端现场采集" : "实测采集") +
        "  /  " +
        modeLabel(r.mode) +
        (view.changes && !answer ? "  /  历史复验" : "");
    const main = div(
      "",
      div(
        "kicker",
        scope + (view.answer3 ? "   ·   执行 " + answer.operation_status + "   ·   判定 " + answer.status : "") +
          "   ·   EXIT " + r.exit_code + (!quick && r.exit_code ? "   ·   本批暂不放行" : ""),
      ),
      div("row", dom("h1", "", title), badge(r.status, true)),
    );
    const top = div("topline", main);
    if (answer) main.prepend(dom("strong", "decision " + r.status, answer.decision));
    if (quick) {
      const m = view.agent.metrics;
      const totals = div("totals arrays");
      for (const [name, value] of [
        ["超差像素", m?.different_pixels],
        ["超差标量", m?.different_elements],
      ]) {
        totals.append(div("total " + r.status, dom("span", "count", m ? count(value) : "未知"), name));
      }
      top.append(totals);
    } else {
      const summary = view.agent.summary;
      const totals = div("totals");
      for (const [status, label, n] of [
        ["", "总计", summary.total],
        ["INCOMPLETE", "证据不足", summary.incomplete],
        ["DIFF", "已确认差异", summary.confirmed_diff],
        ["INPUT_DIFF", "输入违规", summary.input_diff],
        ["PASS", "通过", summary.passed],
      ]) {
        const total = single
          ? div("")
          : btn("", () => {
              $("query").value = "";
              $("status").value = status;
              filter();
            });
        total.className = "total " + (status === "INPUT_DIFF" ? "DIFF" : status);
        total.dataset.filter = status;
        total.setAttribute("aria-label", label + " " + n);
        total.append(dom("span", "count", String(n)), label);
        totals.append(total);
      }
      top.append(totals);
    }
    const policy = view.agent;
    const meta = div("meta");
    const parts = quick
      ? [
          "参考  " + rgbaName(r.ref_dtype) + " · " + r.ref_layout,
          "候选  " + rgbaName(r.cand_dtype) + " · " + r.cand_layout,
          "未核验原件、色序和语义值域",
        ]
      : [
          "参考  " + r.ref_id + " · " + r.ref_producer.name + " " + r.ref_producer.version,
          "候选  " + r.cand_id + " · " + r.cand_producer.name + " " + r.cand_producer.version,
          r.policy.policy_id + " · " + dims(policy.target_wh),
        ];
    for (const text of parts) meta.append(dom("span", "", text));
    meta.append(
      mono(
        "atol " +
          policy.atol +
          "  ·  rtol " +
          policy.rtol +
          (quick && r.ref_dtype === "|u1" && r.cand_dtype === "|u1" ? "  ·  uint8 精确比较" : ""),
      ),
    );
    if (view.job) meta.append(mono("本次构建 · " + view.job.revision.slice(0, 12) + " · " + view.job.job_id));
    else if (!quick && r.scope === "captured") meta.append(dom("span", "", view.live ?
      "现场记录 · 未验证本次构建" : "仅核对快照 · 未验证本次构建"));
    if (!quick && answer) meta.append(dom("span", "", "未核同一端各阶段间的内容连续性"));
    box.replaceChildren(top);
    $("transfer").hidden = !answer;
    $("transfer").replaceChildren();
    box.classList.toggle("batch-view", !!answer);
    if (answer) {
      const action = div("action-line");
      const gap = priority && gapsIn((view.stageRows || view.answers).get(priority));
      if (gap)
        action.append(dom("strong", "", "缺证 "), sampleLink(priority, "#" + priority), " ", gap, "。");
      action.append(priority ? view.review.action.next_step : answer.next_step);
      const skipped = skippedLine();
      if (skipped) action.append(div("skipped-line", skipped));
      const boundary = small(scopeLimit());
      boundary.className = "scope-limit";
      const actions = div("row");
      const transfer = reviewPanel(view.review, actions);
      box.append(div("batch-action", div("", action, boundary), actions));
      if (!view.answer3)
        box.append(div("hint legacy-note", "当前页面仅附 answer/2。缺失的阶段与问题变化未知，请用原始记录重算。"));
      $("transfer").append(transfer);
      const provenance = dom("details", "batch-scope", dom("summary", "", "记录来源、策略与容差"), meta);
      box.append(provenance);
      $("brief").append(document.querySelector(".handoff"));
    } else {
      if (!quick) {
        const limit = view.job
          ? "生成时已关联构建。同端连续性、跨阶段传播、模型效果均未核。网页不能放行新构建。"
          : scopeLimit();
        box.append(dom("small", "scope-limit", limit));
        if (view.changes)
          box.append(div("hint legacy-note", "此页仅有样本级变化。逐项变化未知，请用原始记录重算。"));
      }
      if (view.review) box.append(reviewPanel(view.review));
      box.append(meta);
      $("brief").querySelector(".identity").append(document.querySelector(".handoff"));
    }
    const overlap = view.agent.summary?.incomplete_with_diff;
    if (overlap)
      box.append(
        div("overlap", overlap + " 个样本同时缺证且有已确认差异。输入违规计入已确认差异，各项可能重叠。"),
      );
    if (!quick && r.errors.length)
      box.append(div("warning", r.errors.join(" · ") +
        (view.review?.originals.extra
          ? "  请核对原件目录额外项及两端记录。即使单例均通过，整批也不能放行。"
          : "  请核对双方 ID 和样本数量。以下仅列出套件内样本。")));
    if (!quick) box.append(batchAudit(view.agent));
    const focusNumber = view.preview.focus && report.cases?.findIndex(c => c.id === view.preview.focus) + 1;
    if (view.preview.local)
      box.append(
        div(
          "warning",
          "本地预览已开启，HTML 可能包含原始数据，请勿直接分享。" +
            (focusNumber > 0 ? "仅预览样本 #" + focusNumber + "。" : "") +
            (view.preview.omitted
              ? "完整预览预算 " +
                view.preview.budget / 1048576 +
                " MiB，优先显示异常输入。另有 " +
                view.preview.omitted +
                " 处未嵌入整图。"
              : ""),
        ),
      );
    if (!quick && view.explain)
      box.append(div("hint", answer ? "仅供本地核查 · 试算与明细可能包含实测边带色值。" :
        "仅限本地核查。即使未嵌入整图，试算和详细交接 JSON 也可能含敏感的实测边带色值。"));
    $("privacy").textContent = view.preview.local ? "含本地像素" : "离线 · 未嵌整图";
    $("privacy").className = view.preview.local ? "local" : "";
    $("version").textContent = "v" + r.engine_version;
    $("browser").hidden = single;
    const history = $("history");
    history.hidden = !view.changes;
    history.replaceChildren();
    $("status").querySelectorAll("[data-change]").forEach(el => el.remove());
    if (view.changes) {
      const summary = div("row", dom("strong", "", view.job ? "构建复验" : "快照复验"));
      if (view.answer2)
        summary.append(mono(view.answer2.checks.history === "RECOMPUTED" ? "旧候选重算" : "仅旧报告，旧声明未知"));
      for (const key of ["resolved", "persistent", "new", "unverified", "unchanged"]) {
        const n = view.changes.cases.filter((c) => c.change === key).length;
        if (!n) continue;
        const text = statusLabel(key) + "  " + n;
        if (answer && !single) {
          const option = new Option(statusLabel(key), key);
          option.dataset.change = key;
          $("status").append(option);
          const filterByChange = btn(text, () => {
            $("query").value = "";
            $("status").value = $("status").value === key ? "" : key;
            filter();
          });
          filterByChange.className = "tag " + key;
          filterByChange.dataset.filter = key;
          summary.append(filterByChange);
        } else summary.append(dom("span", "tag " + key, text));
      }
      history.append(summary);
      const settings = div("small", "候选配置变化  ", mono(view.changes.environment_changes.join("  ·  ") || "无变化"));
      const hashes = dom("details", "digests", dom("summary", "", "复验关联 · SHA-256"));
      if (answer && !view.changes.environment_changes.length) hashes.append(settings);
      else history.append(settings);
      for (const [label, digest] of reportDigests(view.agent)) hashes.append(div("", label, mono(digest)));
      history.append(hashes);
    }
  }
  function patternMetric(group) {
    const stage = group.stages.model_input;
    const pixels = stage.over_tolerance_pixels;
    if (pixels == null)
      return "输入不可数值比较 · " + coverageText[stage.coverage];
    return "输入超差 " + count(pixels) + " 像素 · " +
      count(stage.over_tolerance_elements) + " 标量";
  }
  function patternShape(group) {
    const size = shape => shape?.join("×") || "未知";
    return keyOrder.filter(k => "ref_shape" in group.stages[k]).map(k => {
      const s = group.stages[k];
      return k + " SHAPE · 参考 " + size(s.ref_shape) + "，候选 " + size(s.cand_shape);
    }).join("；");
  }
  function patternNote(group) {
    const answer = view.answer3, n = group.representative, m = group.stages.model_input;
    const summary = answer.summary, old = answer.previous_sha256;
    const position = m.first_over_xyc ? coordinate(m.first_over_xyc) : "未记录";
    const issues = group.gaps.length ? "缺证  " + gapsIn(group) : "";
    const gaps = group.gaps
      .filter(g => keyOrder.includes(g.stage) && ["ref", "cand"].includes(g.side))
      .map(g => "/stages/" + g.stage + "/" + g.side);
    const pointer = "/cases/" + (n - 1) + "/stages/model_input" +
      (m.over_tolerance_pixels == null ? "/status" : "/metrics/different_pixels");
    return [
      answer.decision + "  ·  " + answer.status + "  ·  " + modeLabel(answer.mode),
      "全批 " + summary.total + " 例，通过 " + summary.passed + "，缺证 " + summary.incomplete +
        "，确认差异 " + summary.confirmed_diff + "，交集 " + summary.incomplete_with_diff + "。",
      report.errors.length && "批次阻断  " + report.errors.join("、") + "  ·  report.json /errors",
      "同组 " + group.count + " 例，代表 #" + n + "  ·  " + group.status + "  ·  " + patternMetric(group),
      patternShape(group),
      patternShape(group) && "物理形状  report.json /cases/" + (n - 1) + "/stages 各阶段的 ref_shape 与 cand_shape",
      issues, "输入首超差  " + position + "（零基 [x,y,c]）",
      "仅表示所核观测相同，不能推出相同分布或根因。", scopeLimit(), historyLabel[answer.checks.history],
      "report.json  " + pointer, "SHA-256  " + answer.report_sha256,
      "evidence.json  按 sample=" + n + " 查 /current/model_input/first_over_xyc",
      "SHA-256  " + answer.evidence_sha256,
      "attachments.json  按 sample=" + n + " 查 " + (gaps.join("、") || "/stages"),
      "SHA-256  " + view.agent.attachments_sha256,
      old && "previous.json  SHA-256  " + old,
      old && "changes.json  按 report.json /cases/" + (n - 1) + "/id 匹配，查 /change",
      old && "SHA-256  " + view.agent.changes_sha256,
      "review.json  SHA-256  " + answer.review_sha256,
      "从结果目录用可信同版程序查证。索引摘要请向独立来源核实。",
      "pixelaudit inspect . --summary --sample " + n + " --expect " + answer.review_sha256 +
        (old ? " --previous previous.json" : ""),
    ].filter(Boolean).join("\n");
  }
  function patterns() {
    const host = $("patterns");
    host.replaceChildren();
    host.hidden = !view.groups;
    if (host.hidden) return;
    const area = div("pattern-list"), pages = div("pattern-pages");
    const label = dom("span", "pattern-offset");
    label.setAttribute("aria-live", "polite");
    const reveal = btn("显示本地 ID", () => {
      const visible = !view.showIds;
      const id = selected?.id;
      view.showIds = visible;
      reveal.textContent = visible ? "隐藏本地 ID" : "显示本地 ID";
      reveal.setAttribute("aria-pressed", String(visible));
      filter(id, active);
    });
    reveal.setAttribute("aria-pressed", "false");
    if (records.length === 1) {
      host.append(div("pattern-single", small("默认隐藏样本 ID，原始文件仍含敏感资料。"), reveal));
      return;
    }
    const title = dom("h2", "", "批次分组", small(view.groups.length + " 组  /  " + records.length + " 例"));
    host.append(div("pattern-top", title, reveal),
      dom("p", "pattern-limit", "每例只入一组。组内观测相同，不能据此推断分布或根因相同。"),
      area, pages);
    let start = 0;
    const back = btn("上一页", () => fill(start - 4));
    const next = btn("下一页", () => fill(start + 4));
    pages.hidden = view.groups.length <= 4;
    pages.append(label, back, next);
    function fill(at) {
      const list = view.groups;
      start = at;
      area.replaceChildren();
      for (const g of list.slice(at, at + 4)) {
        const n = g.representative, m = g.stages.model_input;
        const heading = div("pattern-lead", badge(g.status), dom("strong", "", count(g.count) + " 例"));
        const summary = dom("strong", "pattern-stat", patternMetric(g));
        const reason = g.gaps.length ? gapsIn(g) :
          g.first_diff ? "首差在" + stageName[g.first_diff] : "本组未确认差异";
        const first = m.first_over_xyc ? " · 输入首超差 " + coordinate(m.first_over_xyc) : "";
        const proof = div("pattern-facts", summary, small(reason + first));
        const shape = patternShape(g);
        if (shape) proof.append(small(shape));
        const viewMember = sampleLink(n, "查看 #" + n);
        const copy = btn("复制依据", () => previewCopy(
          "分组依据", "先看全批结论，再核对代表样本。坐标从零开始。", patternNote(g),
        ));
        copy.setAttribute("aria-haspopup", "dialog");
        copy.setAttribute("aria-label", "复制代表 #" + n + " 的分组依据");
        const row = div("pattern-row", heading, proof, div("pattern-actions", viewMember, copy));
        row.dataset.representative = n;
        if (g.count > 1) {
          const menu = dom("details", "pattern-members", dom("summary", "", "组内序号"));
          const picker = dom("select");
          picker.setAttribute("aria-label", "选择组内原报告序号");
          menu.ontoggle = () => {
            if (!menu.open || picker.options.length) return;
            for (const [left, right] of g.members)
              for (let i = left; i <= right; ++i) picker.add(new Option("#" + i, String(i)));
          };
          const jump = btn("查看所选", () => {
            if (picker.value) {
              $("status").value = "";
              $("query").value = "#" + picker.value;
              filter();
              $("brief").focus();
              $("brief").scrollIntoView({block:"start"});
            }
          });
          menu.append(div("pattern-actions", picker, jump));
          proof.append(menu);
        }
        area.append(row);
      }
      back.disabled = start === 0;
      next.disabled = start + 4 >= list.length;
      label.textContent = "显示第 " + (start + 1) + "–" + Math.min(start + 4, list.length) + " 组，共 " + list.length + " 组";
    }
    fill(0);
  }
  function sceneAt(i, anchor = {}) {
    generation++;
    scene = i;
    view = list[scene];
    report = JSON.parse(view.raw);
    quick = !!report.format;
    byId = new Map((view.changes?.cases || []).map((x) => [x.id, x.change]));
    serials = new Map((report.cases || []).map((c, i) => [c, i + 1]));
    records = quick
      ? [
          {
            id: "array",
            status: report.status,
            final_input: report.status,
            first_diff: report.status === "DIFF" ? "model_input" : null,
            stages: { model_input: report.result },
          },
        ]
      : [...report.cases].sort(
          (a, b) => rank[a.status] - rank[b.status] || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
        );
    $("query").value = "";
    $("status").value = "";
    [...$("scenes").children].forEach((el, k) => el.setAttribute("aria-pressed", String(k === i)));
    overview();
    view.showIds = !view.groups;
    patterns();
    evidence();
    const priority = view.review?.action.sample;
    const marked = view.answers?.has(+anchor.sample) ? report.cases[anchor.sample - 1].id : anchor.id;
    filter(marked || view.preview.focus || (priority ? report.cases[priority - 1].id : null), anchor.stage);
  }
  function filter(id, stage) {
    const q = $("query").value.trim().toLowerCase(),
      numbered = /^#\d+$/.test(q),
      s = $("status").value;
    filtered = records.filter(
      (c) => matches(c, s) && (numbered ? "#" + sampleOf(c) === q : c.id.toLowerCase().includes(q)),
    );
    for (const b of document.querySelectorAll("button.total,button.review-filter,#history button.tag"))
      b.setAttribute("aria-pressed", String(b.dataset.filter === s && (!b.classList.contains("review-filter") || !q)));
    choices(
      $("sample"),
      filtered.map((c) => [c.id, "#" + sampleOf(c) + " · " + (view.showIds ? c.id + " · " : "") + caseLabel(c)]),
    );
    $("detail").hidden = !filtered.length;
    $("empty").hidden = !!filtered.length;
    if (filtered.length) {
      if (view.answers) view.navigator = caseNavigator();
      select(filtered.find((c) => c.id === id) || filtered[0], stage);
    }
    else {
      activePlot?.abort();
      $("share").close();
      $("previous").disabled = $("next").disabled = true;
      $("position").textContent = "0 / 0";
    }
  }
  function select(c, stage) {
    selected = c;
    const idx = filtered.indexOf(c);
    $("sample").value = c.id;
    $("previous").disabled = idx === 0;
    $("next").disabled = idx === filtered.length - 1;
    $("position").textContent = idx + 1 + " / " + filtered.length;
    const sample = sampleOf(c);
    $("caseid").replaceChildren(
      ...(quick
        ? [dom("strong", "", "检查范围"), view.agent.scope_note]
        : [small("样本 #" + sample), ...(view.showIds ? [mono(c.id)] : []), badge(c.status)]),
    );
    const change = changeFor(c);
    const prior = view.answers?.get(sample)?.previous?.status ||
      (change === "resolved" || change === "persistent" ? "DIFF" : change === "unverified" ? null : "PASS");
    $("casechange").replaceChildren(
      ...(change ? [small((prior || "历史") + " → " + c.status), badge(change)] : []),
    );
    const source = $("source-check");
    source.hidden = !view.review;
    if (view.review) {
      source.textContent = sourceLine(c);
      source.className = originalOf(c)?.reason ? "source-failed" : "";
    }
    brief(c, sample);
    comparison(sample);
    $("steps").hidden = quick;
    $("steps").replaceChildren();
    if (!quick)
      keyOrder.forEach((key, i) => {
        const d = c.stages[key],
          b = btn("", () => inspect(key));
        b.className = "step" + (d.status === "SKIP" ? " skip" : "");
        b.append(
          div(
            "row",
            dom("strong", "", dom("span", "ordinal", "0" + (i + 1)), stageName[key]),
            badge(d.status),
          ),
          small(key + (stageRow(c) ?
            (key === stageRow(c).current.first_numeric ? " · 首次数值超差" : "") +
            (key === stageRow(c).current.first_contract ? " · 首次规范冲突" : "") :
            key === c.first_diff ? "  ·  首差" : "")),
        );
        $("steps").append(b);
      });
    inspect(
      keys().includes(stage) ? stage : $("status").value === "INPUT_DIFF" ? "model_input" : initialStage(c),
    );
  }
  const issueLabels = {
    MISSING: "缺少证据",
    SOURCE_MISMATCH: "原件不符",
    ORIGINAL_INVALID: "原件核验失败",
    CASE_SET: "样本缺失",
    VALUE: "数值超差",
    ABI: "接口约定违规",
    SHAPE: "形状不符",
    RANGE: "超出值域",
    NONFINITE: "含非有限值",
    GEOMETRY: "几何约定违规",
    GEOMETRY_INVALID: "几何记录冲突",
    HASH: "摘要不符",
    SCHEMA: "格式无效",
    IO: "读取失败",
    LIMIT: "超限",
    UNSAFE_PATH: "路径无效",
    NOT_DECLARED: "未声明",
    GEOMETRY_MISSING: "缺实测几何",
    NOT_RECORDED: "未记录",
    NOT_CHECKED: "未核",
    EVIDENCE_GAP: "缺证",
    SHAPE_MISMATCH: "形状不同",
    PHYSICAL_ABI_MISMATCH: "物理布局或类型不符",
    REPORT_ONLY: "旧报告未记录声明",
    NOT_COMPARABLE: "不可比",
    SKIPPED: "跳过",
    NO_RECORD: "缺少记录",
    NO_AUDIT: "缺少核验结果",
  };
  const sides = { ref: "参考", cand: "候选", pair: "两端" };
  const reason = (code) => issueLabels[code] || code;
  const historyLabel = {
    RECOMPUTED: "生成时已重算旧候选。两轮均读取了记录，声明不证明运行时做过相应转换。",
    REPORT_ONLY: "仅引用同版旧报告。旧通道、布局、类型与非零数未知，无法从接口违规码还原具体字段。",
    NONE: "本次比较没有历史基线。",
  };
  const fields = { channels: "通道", layout: "布局", dtype: "类型", shape: "形状" };
  const known = (v) =>
    Array.isArray(v) ? coordinate(v) :
      v == null || v === "UNKNOWN" ? "未知" : v === "NOT_DECLARED" ? "未声明" : String(v);
  const gapsIn = (row) =>
    row.gaps.map(g => (sides[g.side] || g.side) + " " + g.stage + " · " + reason(g.reason)).join("，");
  const scopeLimit = () =>
    (report.scope === "synthetic" ? "合成记录，仅限演示" : view.live ? "生成时现场采集" : "生成时核对记录") +
    "。同端连续性、跨阶段传播、模型效果均未核。网页未重读实物，未验证部署构建。";
  function skippedLine() {
    const a = view.answer3;
    if (!a) return "";
    return keyOrder.filter(k => a.skipped[k] > 0).map(k =>
      stageName[k] + " " + k + " · 整批可比 " + a.comparable[k] + " · 跳过 " + a.skipped[k]).join("，");
  }
  const coverageText = {
    REQUIRED_CHECKED: "必需已核", REQUIRED_MISSING: "必需缺失", OPTIONAL_CHECKED: "可选已核",
    OPTIONAL_MISSING: "可选缺失", OPTIONAL_SKIPPED: "可选跳过", OUT_OF_SCOPE: "范围外",
  };
  const semanticsText = { COMPARABLE: "语义可比", NOT_COMPARABLE: "语义不可比", UNKNOWN: "语义未知" };
  const ruleText = { COMPLIANT: "符合", CONFLICT: "冲突", UNKNOWN: "未知", NOT_APPLICABLE: "不适用" };
  const changeText = {
    OBSERVED: "本次观察到", NEW: "新出现", PERSISTENT: "仍观察到",
    NO_LONGER_OBSERVED: "未再观察到", UNVERIFIED: "不可核验",
  };
  const firstStage = k => stageName[k] || "未观察到";
  const relation = m => ({
    EQUAL: "逐值相等", WITHIN_TOLERANCE: "非零但在容差内", OVER_TOLERANCE: "超差",
    UNAVAILABLE: "不可计算" + (m.reason ? " · " + reason(m.reason) : ""),
  })[m.relation];
  const issueName = i => [stageName[i.stage], sides[i.side], i.code,
    i.field ? fields[i.field] : reason(i.code)].join(" · ");
  const issueText = i => issueName(i) + " · " + changeText[i.change];
  const issueLimit = "同码不证明根因相同，旧项未再观察到不证明修复有效。";
  const sideRule = (stage, side) => {
    const r = stage.rules[side], codes = stage[side + "_codes"];
    return [ruleText[r.status], ...codes, r.reason && reason(r.reason)].filter(Boolean).join(" · ");
  };
  function metricText(m, key) {
    if (m[key] != null) return known(m[key]);
    if (key === "nonzero_elements" && m.nonzero_reason) return "未知 · " + reason(m.nonzero_reason);
    if (key === "first_over_xyc" && m.first_over_reason) return "未知 · " + reason(m.first_over_reason);
    if (m.nonzero_reason === "NOT_RECORDED" && key === "first_over_xyc") return "未记录";
    if (m.max_abs != null && key.endsWith("_xyc")) return "—";
    return "未知";
  }
  function evidenceRows(row, contracts) {
    const rows = [];
    const pair = (name, read) => rows.push([name, ...(row.previous ? [read(row.previous)] : []), read(row.current)]);
    const input = r => view.answer3 ? r.stages.model_input.numeric : r.model_input;
    pair("样本判定", r => r.status);
    if (view.answer3) {
      pair("首次数值超差", r => firstStage(r.first_numeric));
      pair("首次规范冲突", r => firstStage(r.first_contract));
    } else pair("最早确认差异", r => stageName[r.first_diff] || (r.status === "PASS" ? "未见差异" : "未确认"));
    pair("最终输入", r => r.final_input);
    if (view.answer3) {
      pair("输入原位数值", r => relation(input(r)) + " · " + semanticsText[r.stages.model_input.semantics]);
      for (const side of ["ref", "cand"])
        pair("输入规范 · " + sides[side], r => sideRule(r.stages.model_input, side));
    }
    for (const d of contracts) {
      const caption = stageName[d.stage] + " · " + sides[d.side] + (fields[d.field] || d.field);
      const source = d.field !== "shape" ? "约定" :
        { decoded: "套件", resized: "本次端侧自报", letterbox: "策略", model_input: "策略" }[d.stage];
      rows.push([caption + "声明（" + source + " " + known(d.expected) + "）",
        ...(row.previous ? [known(d.previous)] : []), known(d.current)]);
      if (d.field === "shape")
        rows.push([caption + "实测", ...(row.previous ? [known(d.measured_previous)] : []), known(d.measured_current)]);
    }
    pair("输入非零 / 超差元素", r =>
      metricText(input(r), "nonzero_elements") + " / " + metricText(input(r), "over_tolerance_elements"));
    pair("输入超差像素", r => metricText(input(r), "over_tolerance_pixels"));
    pair("首次超差位置", r => metricText(input(r), "first_over_xyc"));
    pair("最大绝对差", r => metricText(input(r), "max_abs"));
    pair("峰值位置", r => metricText(input(r), "max_at_xyc"));
    return rows;
  }
  function selectedNote(row, rows) {
    const a = view.answer3 || view.answer2;
    const prefix = row.previous ? "上次 → 本次" : "本次";
    const lines = [
      "PixelAudit · 整批 " + a.decision + " · " + a.status + " · 退出 " + a.exit_code,
      "#" + row.sample + (row.change ? " " + statusLabel(row.change) : "") + " · " + prefix,
      historyLabel[a.checks.history],
      ...rows.map(([label, ...numbers]) => label + "  " + numbers.join(" → ")),
    ];
    if (row.gaps.length) lines.push("本次缺证  " + gapsIn(row));
    if (view.answer3) {
      lines.push(...row.issues.map(issueText), ...stageLines(row.current));
      const skipped = skippedLine();
      if (skipped) lines.push(skipped);
      if (row.previous) lines.push(issueLimit);
    }
    lines.push(
      "容差  atol=" + a.atol + " · rtol=" + a.rtol + "。坐标 [x,y,c] 从 0 起。",
      "下一步  " + sampleStep(row.sample),
      scopeLimit(),
      "report.json  /cases/" + (row.sample - 1) + "  ·  evidence.json 与 attachments.json 按 sample=" + row.sample + " 定位",
      "review.json SHA-256  " + a.review_sha256 + "（请另向可信来源核对）",
    );
    return lines.join("\n");
  }
  // Rebuild the list only when the filter changes. A single tab stop and
  // arrow navigation also work when the report contains 1,000 samples.
  function caseNavigator() {
    if (records.length < 2) return null;
    const heading = dom("h2", "", "报告原序号", small("↑ ↓ 切换"));
    const nav = div("case-nav");
    const rows = [...filtered].sort((a,b) => sampleOf(a) - sampleOf(b));
    for (const item of rows) {
      const num = sampleOf(item), facts = view.answers.get(num);
      const topic = facts.change ? statusLabel(facts.change) : caseLabel(item);
      const button = btn("", () => {
        select(item);
        button.focus({preventScroll: true});
      });
      button.dataset.number = num;
      button.tabIndex = -1;
      button.setAttribute("aria-pressed", "false");
      button.onkeydown = e => {
        if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
        e.preventDefault();
        const neighbor = e.key === "ArrowUp" ? button.previousElementSibling : button.nextElementSibling;
        neighbor?.click();
      };
      button.append(mono("#" + num), dom("span", "case-topic", topic), badge(item.status));
      nav.append(button);
    }
    return div("case-list", heading, nav);
  }
  function stageNumbers(m) {
    if (m.relation === "UNAVAILABLE") return "数值指标未知";
    const parts = ["最大差 " + known(m.max_abs) + (m.max_at_xyc ? " @ " + coordinate(m.max_at_xyc) : ""),
      "非零 " + metricText(m, "nonzero_elements"), "超差 " + known(m.over_tolerance_elements) +
      " 元素 / " + known(m.over_tolerance_pixels) + " 像素"];
    if (m.first_over_xyc || m.first_over_reason) parts.push("首个超差 " + metricText(m, "first_over_xyc"));
    return parts.join(" · ");
  }
  function validArea(g) {
    if (!g?.valid_xyxy_exclusive) return "未知";
    const [x, y, x2, y2] = g.valid_xyxy_exclusive;
    return "x [" + x + ", " + x2 + ")  y [" + y + ", " + y2 + ")";
  }
  function geometryLines(round) {
    const geo = round.geometry;
    if (geo.relation === "NOT_APPLICABLE") return [];
    const relation = { AGREE: "一致", CONFLICT: "冲突", UNKNOWN: "未知" }[geo.relation];
    const target = round.stages.letterbox.rules.expected.wh;
    const lines = ["策略目标 " + dims(target) + " px · 双侧几何" + relation];
    for (const side of ["ref", "cand"]) {
      const g = geo[side];
      const origin = g?.origin === "DERIVED" ? "推导" : g?.evidence === "synthetic" ? "自报（合成）" : "自报";
      lines.push(sides[side] + (g ? origin + "  " + dims(g.resized_wh) + " · 左上右下 " +
        coordinate(g.pad_ltrb) + " · 有效区域 " + validArea(g) : "几何未知"));
    }
    return lines;
  }
  function stageLines(round) {
    return [...keyOrder.map(k => {
      const s = round.stages[k];
      return [k, s.status, coverageText[s.coverage], relation(s.numeric), semanticsText[s.semantics],
        stageNumbers(s.numeric), "参考 " + sideRule(s, "ref"), "候选 " + sideRule(s, "cand")].join(" · ");
    }), ...geometryLines(round)];
  }
  function stagePanel(round, previous = false) {
    const box = div("stage-panel");
    const a = previous ? view.answer3.baseline : view.answer3;
    const origin = previous ? "previous.json" : "report.json";
    box.append(div("stage-caption", dom("h3", "", previous ? "上次阶段核对" : "本次阶段核对"),
      small("展开查看规范与声明 · " + origin)));
    for (const k of keyOrder) {
      const s = round.stages[k], m = s.numeric, expected = s.rules.expected;
      const headline = dom("summary", "",
        div("stage-info",
          div("", dom("strong", "", stageName[k]), small(coverageText[s.coverage])),
          div("", dom("strong", "relation " + m.relation, relation(m)), small(semanticsText[s.semantics])),
          div("stage-numbers", stageNumbers(m),
            ...(s.coverage === "OPTIONAL_SKIPPED" ? [small("整批可比 " + a.comparable[k] +
              " · 跳过 " + a.skipped[k])] : []))));
      const detail = dom("details", "stage-record " + s.status, headline);
      detail.dataset.key = k;
      const source = { SUITE: "套件原图", POLICY: "策略目标", NOT_APPLICABLE: "无外部尺寸约定" };
      const requirement = [rgbaName(expected.dtype), expected.layout, expected.channels,
        source[expected.wh_source] + (expected.wh ? " " + dims(expected.wh) : ""),
        expected.value_range && "值域 " + coordinate(expected.value_range)].filter(Boolean);
      detail.append(div("rule-line", dom("strong", "", k + " · " + s.status + "  "), requirement.join(" · ")));
      for (const side of ["ref", "cand"]) {
        const r = s.rules[side], d = r.declared;
        const meta = d ? [rgbaName(d.dtype), d.layout, d.channels, coordinate(d.shape)].join(" · ") : "未知";
        const fieldsLine = Object.entries({...fields, range: "值域", geometry: "几何"})
          .map(([field, label]) => dom("span", r[field], label + ruleText[r[field]]));
        detail.append(div("rule-line", dom("strong", "", sides[side] + "  " + sideRule(s, side)),
          " · 声明 " + meta, div("rule-fields", ...fieldsLine)));
      }
      const sources = { SCAN: "扫描", ZERO_MAXIMUM: "由零峰值确定" };
      detail.append(small("整批 " + k + " 可比 " + a.comparable[k] + " · 跳过 " + a.skipped[k] +
        (m.nonzero_source ? " · 非零数来源为" + sources[m.nonzero_source] : "")));
      box.append(detail);
    }
    const lines = geometryLines(round);
    if (lines.length) box.append(div("valid-area", ...lines.map(line => div("", line)),
      small("几何依据端侧记录。有效区域以像素为单位，右、下边界不含在内。")));
    return box;
  }
  function issueList(row) {
    const box = div("issue-list", dom("h3", "", row.previous ? "问题变化" : "本次问题"));
    for (const i of row.issues)
      box.append(div("issue-line", dom("strong", i.change, changeText[i.change]), dom("span", "", issueName(i))));
    if (row.previous) box.append(small(issueLimit));
    return box;
  }
  function comparison(n) {
    const box = $("comparison"), legacy = view.answers?.get(n), full = view.stageRows?.get(n), row = full || legacy;
    box.hidden = !row;
    if (!row) { box.replaceChildren(); return; }
    const a = view.answer3 || view.answer2, rows = evidenceRows(row, legacy.contracts);
    const header = ["证据 · #" + n, ...(row.previous ? ["上次"] : []), "本次"];
    const body = dom("tbody", "");
    for (const [label, ...values] of rows) {
      const name = dom("th", "", label);
      name.scope = "row";
      body.append(dom("tr", "", name, ...values.map(v => dom("td", "", v))));
    }
    const table = dom("table", "case-table", dom("thead", "", dom("tr", "",
      ...header.map(label => dom("th", "", label)))), body);
    const content = div("case-body", table);
    if (full?.issues.length) content.prepend(issueList(full));
    if (row.gaps.length) content.prepend(div("case-gap", dom("strong", "", "本次缺证  "), gapsIn(row)));
    content.append(small("坐标 [x, y, c] 从 0 起。非零包含容差内的变化，超差仅计严格越过阈值的元素。"));
    if (full) {
      content.append(stagePanel(full.current));
      if (full.previous) content.append(dom("details", "previous-stages",
        dom("summary", "", "查看上次阶段与几何"), stagePanel(full.previous, true)));
    }
    const fragment = dom("pre", "case-json", handoffJson(legacy));
    const notes = btn("结论", () => show(false)), json = btn(full ? "JSON /2" : "JSON", () => show(true));
    const copy = btn("复制本例结论", () => {
      if (content.hidden)
        previewCopy("样本 #" + n + " · answer/2 片段", "仅此样本。整批 " + a.status + "，退出 " + a.exit_code +
          "。" + historyLabel[a.checks.history] + " 单例不能替代完整结论。", fragment.textContent);
      else previewCopy("样本 #" + n + " · 判定与证据", "保留整批判定与核验范围。", selectedNote(row, rows));
    });
    copy.id = "copy-case";
    copy.setAttribute("aria-haspopup", "dialog");
    function show(machine) {
      content.hidden = machine;
      fragment.hidden = !machine;
      notes.setAttribute("aria-pressed", String(!machine));
      json.setAttribute("aria-pressed", String(machine));
      copy.textContent = machine ? "复制本例 JSON 片段" : "复制本例结论";
    }
    show(false);
    const switcher = div("seg", notes, json);
    switcher.setAttribute("role", "group");
    switcher.setAttribute("aria-label", "查看样本结论或原始字段");
    const top = div("case-top", dom("h2", "", row.previous ? "两轮对照" : "本次证据"), switcher, copy);
    if (full) {
      const copyStages = btn("复制阶段 JSON /3", () => previewCopy(
        "样本 #" + n + " · answer/3 片段", "仅复制该样本的 focus.items 记录。整批 " + a.decision +
        " · " + a.status + " · 退出 " + a.exit_code + "。" + historyLabel[a.checks.history] +
        " " + scopeLimit(), handoffJson(full)));
      copyStages.id = "copy-case-v3";
      copyStages.setAttribute("aria-haspopup", "dialog");
      top.append(copyStages);
    }
    const sheet = div("case-sheet", top, content, fragment);
    sheet.append(div("case-source", historyLabel[a.checks.history],
      full?.previous ? " 只读验包须保留完整目录并核对可信摘要。未指定旧报告时只核本轮。" : ""));
    if (view.navigator && view.navigator === box.firstElementChild) box.lastElementChild.replaceWith(sheet);
    else if (view.navigator) box.replaceChildren(view.navigator, sheet);
    else box.replaceChildren(sheet);
    const prior = box.querySelector('.case-nav button[aria-pressed="true"]');
    if (prior) {
      prior.tabIndex = -1;
      prior.setAttribute("aria-pressed", "false");
    }
    const active = box.querySelector('[data-number="' + n + '"]');
    if (active) {
      active.tabIndex = 0;
      active.setAttribute("aria-pressed", "true");
      const nav = active.parentElement;
      if (active.offsetTop < nav.scrollTop || active.offsetTop + active.offsetHeight > nav.scrollTop + nav.clientHeight)
        nav.scrollTop = active.offsetTop - nav.clientHeight / 2;
    }
  }
  const issues = (counts) =>
    Object.entries(counts)
      .map(([code, n]) => reason(code) + " " + count(n))
      .join(" · ");
  const coverageLine = (a) =>
    [
      "已核 " + count(a.verified) + " / 声明 " + count(a.declared),
      "失败 " + count(a.failed),
      "未核 " + count(a.unchecked),
      "未声明 " + count(a.absent),
    ].join(" · ");
  // A label and its quantity must not wrap onto different lines.
  const units = (text) =>
    text.split(" · ").map((part, i) => dom("span", "audit-unit", (i ? " · " : "") + part));
  function batchAudit(a) {
    const audit = a.attachments,
      errors = issues(a.error_counts),
      heading = dom("summary", "", "整批附件  ", ...units(coverageLine(audit)));
    if (errors) heading.append(dom("small", "", "按样本计  ", ...units(errors)));
    const body = dom("tbody", "");
    for (const k of keyOrder) {
      const row = dom("tr", "", dom("th", "", stageName[k]));
      for (const side of ["ref", "cand"]) {
        const stat = audit.by_side[side][k],
          note = issues(stat.reasons),
          cell = dom("td", "", ...units(coverageLine(stat)));
        if (note) cell.append(dom("br", ""), dom("small", "", ...units(note)));
        row.append(cell);
      }
      body.append(row);
    }
    const head = dom("tr", "", ...["阶段", "参考附件", "候选附件"].map((t) => dom("th", "", t)));
    return dom(
      "details",
      "batch-audit",
      heading,
      dom("table", "", dom("thead", "", head), body),
      div(
        "small",
        "已核表示附件摘要、类型和形状与声明一致。错源记录即使附件已核，也不跨端比较。未声明项可包含非必需阶段。",
      ),
      div("small", "附件核验 SHA-256  ", mono(a.attachments_sha256)),
    );
  }
  const reportDigests = (a) =>
    a.previous_sha256
      ? [
          ["历史报告", a.previous_sha256],
          ["当前报告", a.current_sha256],
          ["变化记录", a.changes_sha256],
        ]
      : [["报告", a.report_sha256]];
  const numericLabel = {
    EQUAL: "逐值相等",
    WITHIN_TOLERANCE: "有残差，在容差内",
    DIFF: "超差",
    UNAVAILABLE: "无可比数值",
    SKIP: "未参与比较",
  };
  function attachment(state) {
    const label = { VERIFIED: "已核", FAILED: "失败", UNCHECKED: "未核", ABSENT: "未声明" }[state.state];
    return state.reason && state.reason !== "NOT_DECLARED"
      ? label + "（" + reason(state.reason) + "）"
      : label;
  }
  const attachmentsAt = (check) => "参考" + attachment(check.ref) + " · 候选" + attachment(check.cand);
  function contractIssues(c, k, check) {
    const items = [];
    for (const [side, name] of Object.entries(sides)) {
      for (const code of check.contract[side]) {
        if (code === "ABI" && side !== "pair") {
          const expected = k === "model_input" ? "float32 · NCHW · RGB" : "uint8 · HWC · BGR";
          const meta = check.declared?.[side];
          const actual = meta
            ? [rgbaName(meta.dtype), meta.layout, meta.channels].join(" · ")
            : describeDeclaration(c, k, side);
          items.push(name + "端声明 " + actual + "，要求 " + expected);
        } else items.push((side === "pair" ? name : name + "端") + reason(code));
      }
    }
    return items;
  }
  // A verified file may still belong to the wrong original. Its declaration
  // is not evidence about the requested sample or usable for a comparison.
  function unverified(c, key, side) {
    if (quick) return false;
    const check = checksOf(c)[key];
    return (
      c.errors.includes("ORIGINAL_INVALID") ||
      check[side].state !== "VERIFIED" ||
      check.evidence[side].some((code) => code === "SOURCE_MISMATCH" || code === "CASE_SET")
    );
  }
  function missingGeometry(c, key, side) {
    // Input-only policies deliberately omit geometry from the report. A
    // declared attachment can be missing independently of that omission.
    if (key !== "letterbox" || report.mode !== "full") return false;
    const geo = c[side + "_geometry"];
    return (!geo || geo.evidence === "derived") && c.stages[key][side + "_codes"].includes("MISSING");
  }
  function gaps(c, checks) {
    const items = [],
      sampleProblems = new Set();
    for (const k of keyOrder) {
      const d = c.stages[k],
        check = checks[k];
      if (d.status === "SKIP" && report.mode === "full") {
        const side = !d.ref_shape && !d.cand_shape ? "两端" : !d.ref_shape ? "参考" : "候选";
        items.push([stageName[k] + " · " + side + "未采集，可选跳过", k]);
      }
      for (const [side, name] of Object.entries(sides)) {
        for (const code of check.evidence[side]) {
          if (code === "ORIGINAL_INVALID") {
            sampleProblems.add(originalReasons[originalOf(c)?.reason] || reason(code));
          } else if (code === "SOURCE_MISMATCH" || code === "CASE_SET") {
            const label = name + reason(code);
            sampleProblems.add(label);
          } else if (code === "MISSING" && side !== "pair") {
            if (check[side].state !== "VERIFIED") items.push([stageName[k] + " · " + name + "缺件", k]);
            if (missingGeometry(c, k, side))
              items.push([name + "缺实测几何，补边附件" + attachment(check[side]), k]);
          } else items.push([stageName[k] + " · " + name + reason(code), k]);
        }
      }
    }
    if (sampleProblems.size) {
      const remaining = keyOrder.filter((stage) => !items.some(([, key]) => key === stage));
      items.unshift([[...sampleProblems].join("、") + "，禁止作差", remaining]);
    }
    const skipped = keyOrder.find((k) => c.stages[k].status === "SKIP");
    if (report.mode === "input")
      items.push([skipped ? "仅查输入，上游数值按策略跳过" : "仅查输入，未核验上游结果", skipped]);
    return items.length ? items : [["当前范围内无缺项"]];
  }
  function facts(c) {
    const a = view.agent;
    if (quick) {
      if (!a.comparable)
        return [
          ["逐项比较", [["不可比 · " + a.codes.join(" / "), "model_input"]]],
          ["差异位置", [["无可用坐标"]]],
        ];
      return [
        ["首次超差 [x, y, c]", [[a.first_at_xyc ? coordinate(a.first_at_xyc) : "未见超差", "model_input"]]],
        [
          "最大绝对误差",
          [
            [
              fmt(a.metrics.max_abs) + (a.metrics.max_at_xyc ? " · " + coordinate(a.metrics.max_at_xyc) : ""),
              "model_input",
            ],
          ],
        ],
      ];
    }
    const full = stageRow(c)?.current;
    const k = c.first_diff;
    const m = c.stages.model_input.metrics;
    let first = k ? stageName[k] : c.status === "INCOMPLETE" ? "尚未确认" : "未见超差";
    const checks = checksOf(c);
    const contract = keyOrder.flatMap((stage) =>
      contractIssues(c, stage, checks[stage]).map((text) => [stageName[stage] + " · " + text, stage]),
    );
    if (
      k &&
      c.stages[k].status !== "INCOMPLETE" &&
      c.stages[k].codes.includes("SHAPE") &&
      !c.stages[k].codes.includes("ABI")
    ) {
      const d = c.stages[k],
        left = dimensions(d.ref_shape, k, "ref"),
        right = dimensions(d.cand_shape, k, "cand");
      if (left && right && dims(left) !== dims(right)) {
        const diff = ["宽", "高"].flatMap((label, i) =>
          left[i] === right[i] ? [] : [label + " " + left[i] + " → " + right[i] + " px"],
        );
        first += " · " + diff.join("，");
      }
    }
    const model = full?.stages.model_input;
    let final = model ? relation(model.numeric) + " · " + semanticsText[model.semantics] :
      numericLabel[checks.model_input.numeric];
    if (m?.different_pixels) {
      final += " · " + count(m.different_pixels) + " 像素";
      const firstAt = model ? model.numeric.first_over_xyc : view.preview.items[c.id + "/model_input"]?.first;
      if (firstAt) final += " · 首次超差 y=" + firstAt[1];
    }
    return [
      ...(full ? [
        ["首次数值超差", [[full.first_numeric ? firstStage(full.first_numeric) :
          full.status === "PASS" ? "未见超差" : "未观察到", full.first_numeric]]],
        ["首次规范冲突", [[firstStage(full.first_contract), full.first_contract]]],
      ] : [["最早有证据的差异", [[first, k]]]]),
      ["最终输入 · 数值" + (full ? " · " + full.final_input : ""), [[final, "model_input"]]],
      [
        "接口与几何约定",
        contract.length
          ? contract
          : [
              [
                c.errors.some((code) => ["SOURCE_MISMATCH", "ORIGINAL_INVALID", "CASE_SET"].includes(code))
                  ? "无法确认两端一致"
                  : "已核项未见违规",
              ],
            ],
      ],
      ["证据覆盖与跳过", gaps(c, checks)],
    ];
  }
  function jump(key) {
    inspect(key);
    $("inspect").focus({ preventScroll: true });
    $("inspect").scrollIntoView({ block: "start" });
  }
  // These descriptions are shared by the report and the human handoff.
  // Only the Rust trial can classify a difference or decide applicability.
  const regionNames = { content: "有效内容", top: "上边", bottom: "下边", left: "左边", right: "右边" };
  const locationText = (point) => (point ? coordinate(point) : "—");
  const fillText = (value) => (value ? coordinate(value) : "无统一常量");
  const roundingProbe =
    "限 640 × 640 画布、居中等比、无裁剪且关闭 auto。运行 pixelaudit probe rounding -o probe.png，按每张指定探针的实测内容高度继续。不能填入普通图高度或补边后高度。";
  const fp16Rule =
    "参考 FP32 → FP16 → FP32，舍入到最近值，中点取偶，保留次正规数。非有限输入或半精度溢出时不作结论。";
  function unavailable(c, trial, key) {
    const png = originalOf(c);
    if (png?.reason && png.reason !== "SOURCE_MISMATCH")
      return { result: "不可验证 · " + originalReasons[png.reason], lines: [], next: reviewOf(c).next_step };
    const geometry = trial.reason === "GEOMETRY_MISMATCH";
    const causes = {
      SOURCE_MISMATCH: ["原件不符", "先找回同一原件的两端记录。禁止跨源试算。"],
      SKIP: ["本策略跳过该阶段", "若要定位补边，需用完整策略核验同源的分阶段记录。"],
      MISSING: ["缺少可用记录", "按上方证据缺口补齐该阶段的记录，再按原策略核验。"],
      GEOMETRY_INVALID: ["几何记录与画布冲突", "核对实际缩放尺寸、四边距及补边后的画布，不按边缘颜色推断。"],
      GEOMETRY_MISSING: ["缺少实测几何", "补录缩放尺寸与四边距，不按边缘颜色推断。"],
      GEOMETRY_MISMATCH: ["两端有效区域未对齐", "先核对缩放尺寸与四边位置。"],
      INCOMPATIBLE:
        key === "padding"
          ? ["补边记录不可比", "核对画布形状、通道和采集位置。"]
          : ["缺少可比的 FP32 输入", "核对两端原始类型、形状、布局和通道约定。"],
      NONFINITE: ["输入含非有限值", "先查清非有限值的来源。"],
      OVERFLOW: ["转为 FP16 时溢出", "核查参考值域及部署精度。"],
    };
    const [message, next] = causes[trial.reason] || [reason(trial.reason), "核对上方记录及其适用条件。"];
    const lines = [];
    if (geometry) {
      for (const side of ["ref", "cand"]) {
        const g = c[side + "_geometry"];
        if (g)
          lines.push(sides[side] + "缩放 " + dims(g.resized_wh) + " · 左上右下 " + coordinate(g.pad_ltrb));
      }
    }
    const probe = geometry && dims(c.ref_geometry.resized_wh) !== dims(c.cand_geometry.resized_wh);
    return {
      result: "不可验证 · " + message,
      lines,
      next: probe ? next + "若要另测取整，" + roundingProbe : next,
    };
  }
  function paddingTrial(c, p) {
    if (p.status === "UNAVAILABLE") return unavailable(c, p, "padding");
    if (p.status === "NOT_APPLICABLE")
      return { result: "不适用 · 两端均无补边", lines: ["有效内容覆盖整个画布。"] };
    const [result, next] = {
      FILL_ONLY: ["仅填充值差异", "核对两端实际传入的填充值和训练规范。现有证据无法裁定应采用哪个值。"],
      CONTENT_DIFF: ["有效内容仍有差异", "先核对内容区首差，再检查缩放结果和画布内的放置位置。"],
      BORDER_DIFF: ["差异在边带，未形成统一填充值", "逐边核对写入范围和实际填充方式。"],
      UNCHANGED: ["内容与各边均相同", "该阶段未见差异。"],
    }[p.status];
    const g = c.ref_geometry,
      m = c.stages.letterbox.metrics,
      inside = p.regions.content;
    const lines = [
      "两端缩放 " +
        dims(g.resized_wh) +
        " · 画布 " +
        dims(report.policy.target_wh) +
        " · 左上右下 " +
        coordinate(g.pad_ltrb),
    ];
    // Keep observed colours out of the shared, human-readable lines.
    const localFill = p.ref_fill_bgr || p.cand_fill_bgr
      ? "填充 BGR · 参考 " + fillText(p.ref_fill_bgr) + " · 候选 " + fillText(p.cand_fill_bgr)
      : null;
    if (inside.first_at_xyc)
      lines.push("内容区首差 " + coordinate(inside.first_at_xyc) + " · 最大绝对差 " + inside.max_abs);
    return {
      result,
      next,
      lines,
      localFill,
      regions: p.regions,
      stats: [
        ["画布差异像素", m.different_pixels],
        ["画布差异标量", m.different_elements],
        ["内容区差异像素", inside.different_pixels],
        ["内容区差异标量", inside.different_elements],
      ],
    };
  }
  function halfTrial(c, f) {
    if (f.status === "UNAVAILABLE") return unavailable(c, f, "fp16");
    const original = quick ? view.agent.numeric : checksOf(c).model_input.numeric;
    const title = {
      EXACT: "试算后逐值相等",
      WITHIN_TOLERANCE: "试算后不等，仅在原容差内",
      RESIDUAL: f.original_different_elements ? "仍有超差残差" : "试算引入超差",
    }[f.status];
    const limit =
      original === "EQUAL" ? "试算偏差不计入原始异常。" : !f.informative ? "转换未改变任何参考值。" : "";
    const lines = [
      "共 " + count(f.total_elements) + " 个标量，转换改变参考值 " + count(f.converted_elements) + " 个。",
      "最大绝对残差 " + f.max_abs + (f.max_at_xyc ? " · " + coordinate(f.max_at_xyc) : ""),
    ];
    if (f.first_unequal_at_xyc)
      lines.push(
        "首次不等 " +
          coordinate(f.first_unequal_at_xyc) +
          (f.first_at_xyc ? " · 首次超差 " + coordinate(f.first_at_xyc) : ""),
      );
    return {
      result: original === "EQUAL" ? "原本逐值相等 · " + title : title,
      stats: [
        ["原始超差标量", f.original_different_elements],
        ["试算后不等", f.unequal_elements],
        ["试算后超差", f.different_elements],
      ],
      lines,
      next: limit
        ? limit + "本例无法辨别是否经过 FP16。"
        : (f.status === "EXACT" ? "这种转换可解释所见差异，" : "仅凭数值关系") +
          "不能证明实际经过 FP16。请在疑似转换前后分别采集张量，核对类型与残差。",
    };
  }
  function trialReport(c, sample) {
    const data = view.explain;
    if (!data) return null;
    const item = quick ? data : view.trials.get(sample);
    const cards = [];
    if (!quick) cards.push({ name: "补边后 · 分区核对", ...paddingTrial(c, item.padding) });
    cards.push({ name: (quick ? "数组" : "最终输入") + " · FP16 往返", ...halfTrial(c, item.fp16) });
    const scope =
      (data.scope === "synthetic" ? "合成示例 · " : "") +
      (quick ? "仅核验数组，不能定位补边阶段" : "样本 #" + sample + " · 仅验证对应阶段") +
      " · 原判定保持 " +
      c.status;
    const rules = ["位置从 0 起，按 [x, y, c] 读取。"];
    if (item.padding?.regions) rules.push("补边按两端几何划分，上下边含四角，左右边只计内容高度。");
    if (item.fp16.status === "UNAVAILABLE")
      rules.push("FP16 试算不可用，未比较残差。不能据此判断实际转换路径或责任端。");
    else
      rules.push(
        fp16Rule,
        data.note,
        "按原规则比较残差，阈值为 " + data.atol + " + " + data.rtol + " × |原始参考值|。",
      );
    return {
      cards,
      scope,
      rules,
      digest: view.agent.explain_sha256 || (quick ? view.handoffs[0] : handoff(c)).explain_sha256,
    };
  }
  // Keep each coordinate, channel triple and decimal on a single line
  // without changing the plain text used by the handoff.
  function trialLine(text) {
    return text
      .split(/(\[[\d, ]+\]|\d+\.\d+(?:e[+-]?\d+)?)/)
      .map((fragment, i) => (i % 2 ? dom("span", "trial-unit", fragment) : fragment));
  }
  function regionBreakdown(regions) {
    const details = dom("details", "partitions", dom("summary", "", "核对内容与四边 · [x, y, c]"));
    for (const [key, name] of Object.entries(regionNames)) {
      const r = regions[key],
        row = div("partition", dom("strong", "", name));
      const parts = [
        "面积 " +
          count(r.area_pixels) +
          " px · 差异 " +
          count(r.different_pixels) +
          " 像素 / " +
          count(r.different_elements) +
          " 标量",
        "最大绝对差 " +
          r.max_abs +
          " · 首次 " +
          locationText(r.first_at_xyc) +
          " · 峰值 " +
          locationText(r.max_at_xyc),
      ];
      if (key !== "content" && r.area_pixels)
        parts.push("BGR · 参考 " + fillText(r.ref_fill_bgr) + " · 候选 " + fillText(r.cand_fill_bgr));
      row.append(div("", ...parts.map((text) => div("", ...trialLine(text)))));
      details.append(row);
    }
    return details;
  }
  function renderTrials(t) {
    const panel = $("explain");
    panel.hidden = !t;
    panel.replaceChildren();
    if (!t) return;
    const header = div("row", dom("h2", "", "只读试算"), small(t.scope));
    if (quick && view.explain_raw)
      header.append(btn("下载验证详情", () => downloadJson("explain.json", view.explain_raw)));
    const cards = div("trials");
    for (const item of t.cards) {
      const card = dom("article", "trial", small(item.name), dom("h3", "", item.result));
      if (item.stats)
        card.append(
          div(
            "trial-stats",
            ...item.stats.map(([label, value]) => div("", small(label), dom("strong", "", count(value)))),
          ),
        );
      for (const text of item.lines) card.append(dom("p", "", ...trialLine(text)));
      if (item.localFill) card.append(dom("p", "", ...trialLine(item.localFill)));
      if (item.next) card.append(dom("p", "trial-note", item.next));
      if (item.regions) card.append(regionBreakdown(item.regions));
      cards.append(card);
    }
    const rules = dom("details", "trial-rules", dom("summary", "", "试算方法与验证详情 SHA-256"));
    for (const line of t.rules) rules.append(div("", line));
    rules.append(
      div("", "正式结果 SHA-256", mono(view.explain.report_sha256)),
      div("", "验证详情 SHA-256", mono(t.digest)),
    );
    panel.append(header, cards, rules);
  }
  // Build the human handoff from the same displayed facts. Never scrape the
  // page: user IDs, run names, job labels and local pixel values stay here.
  function humanSummary(c, sample, rows, step, trial) {
    const a = view.agent,
      n = a.summary;
    const lines = ["PixelAudit · 已脱敏 · " + a.status + " · EXIT " + a.exit_code];
    if (quick) {
      for (const side of ["ref", "cand"])
        lines.push(
          (side === "ref" ? "参考 " : "候选 ") +
            rgbaName(a[side + "_dtype"]) +
            " · " +
            a[side + "_layout"] +
            " · " +
            dims(a[side + "_shape"]),
        );
    } else {
      lines.push(
        [
          a.scope === "synthetic" ? "合成示例" : "实测采集",
          modeLabel(a.mode),
          a.build_bound ? "绑定本次构建" : view.live ? "现场记录，未验证本次构建" : "仅快照，未验证本次构建",
        ].join(" · "),
      );
      lines.push(
        "整批 " +
          n.total +
          " · 通过 " +
          n.passed +
          " · 缺证 " +
          n.incomplete +
          " · 已确认差异 " +
          n.confirmed_diff +
          "（含输入违规 " +
          n.input_diff +
          "）· 缺证且有差异 " +
          n.incomplete_with_diff,
      );
      if (a.errors.length) lines.push("批次问题  " + a.errors.join("、"));
      const problems = issues(a.error_counts);
      if (problems) lines.push("整批分类（各类按样本计，可重叠）  " + problems);
      lines.push("整批附件  " + coverageLine(a.attachments), "未核同一端各阶段间的内容连续性。");
      if (a.mode === "input") lines.push("未核验解码、缩放和补边结果，不能由最终输入推断上游是否一致。");
      lines.push(
        "样本 #" +
          sample +
          " · " +
          c.status +
          " · " +
          caseLabel(c) +
          (changeFor(c) ? " · " + statusLabel(changeFor(c)) : ""),
      );
      if (view.review) lines.push(sourceLine(c));
      lines.push("最终输入判定  " + c.final_input);
      if (c.last_match_before) lines.push("首差前最后通过  " + stageName[c.last_match_before]);
    }
    lines.push("容差  atol=" + a.atol + " · rtol=" + a.rtol);
    for (const [name, items] of rows) lines.push(name + "  " + items.map(([s]) => s).join("，"));
    const m = c.stages.model_input.metrics;
    if (m) {
      if (m.different_elements)
        lines.push(
          (quick ? "数组" : "最终输入") +
            "数值超差  " +
            m.different_pixels +
            " 像素 · " +
            m.different_elements +
            " 标量",
        );
      const firstAt = view.preview.items[c.id + "/model_input"]?.first;
      if (!quick && firstAt) lines.push("最终输入首次超差 [x, y, c] " + coordinate(firstAt));
      if (m.max_at_xyc)
        lines.push("全体最大绝对误差 " + m.max_abs + " · [x, y, c] " + coordinate(m.max_at_xyc));
    } else lines.push((quick ? "数组" : "最终输入") + "无可比数值指标。");
    if (!quick) {
      lines.push("当前样本附件与数值（附件已核不证明同源）");
      for (const k of keyOrder) {
        const stage = checksOf(c)[k];
        lines.push(stageName[k] + "  " + attachmentsAt(stage) + " · " + numericLabel[stage.numeric]);
      }
    }
    if (stageRow(c)) {
      const detail = stageRow(c);
      lines.push(...detail.issues.map(issueText), ...stageLines(detail.current), scopeLimit());
      if (detail.previous) lines.push(issueLimit);
    }
    lines.push("下一步  " + step, a.scope_note);
    if (trial) {
      lines.push("只读试算 · " + trial.scope);
      for (const card of trial.cards) {
        lines.push(card.name + "  " + card.result);
        if (card.stats) lines.push(card.stats.map(([label, value]) => label + " " + value).join(" · "));
        lines.push(...card.lines);
        if (card.next) lines.push(card.next);
      }
      lines.push(...trial.rules, "验证详情 SHA-256  " + trial.digest);
      if (quick) lines.push("数组结果 SHA-256  " + view.explain.report_sha256);
    }
    if (!quick) {
      for (const [name, digest] of reportDigests(a)) lines.push(name + " SHA-256  " + digest);
      lines.push("附件核验 SHA-256  " + a.attachments_sha256);
    }
    return lines.join("\n");
  }
  const dialog = $("share"),
    field = $("share-text"),
    feedback = $("share-status");
  function previewCopy(title, scope, text, sensitive = false) {
    $("command-paths").replaceChildren();
    $("command-paths").hidden = true;
    $("share-privacy").hidden = false;
    $("confirm-copy").disabled = false;
    $("share-title").textContent = title + (sensitive ? " · 部分脱敏，可能含边带色值" : " · 脱敏预览");
    $("share-scope").textContent = scope;
    field.value = text;
    feedback.textContent = "";
    dialog.showModal();
    field.scrollTop = 0;
  }
  // Real paths only exist while this local dialog is open. Never recover
  // them from producer metadata, IDs, the URL or a report field.
  function recheckCommand() {
    const fields = [
      ["--previous", "本轮报告", "previous/report.json"],
      ["--suite", "原套件", "suite.json"],
      ["--policy", "原策略", "policy.json"],
      ["--ref", "原参考", "reference"],
      ["--cand", "新候选", "new-candidate"],
    ];
    if (report.originals) fields.push(["--originals", "原 PNG", "originals"]);
    fields.push(["--out", "新输出", "fresh-check"]);
    previewCopy("", "按原条件复验。将首词 pixelaudit 换成已核验的程序路径，再填写示例路径并使用新候选跑次。命令含本机路径，请勿外发。", "");
    $("share-title").textContent = "复制复验命令 · macOS / Linux";
    $("share-privacy").hidden = true;
    const paths = $("command-paths");
    paths.hidden = false;
    const inputs = fields.map(([flag, label, value]) => {
      const input = dom("input", "");
      input.type = "text";
      input.autocomplete = "off";
      input.spellcheck = false;
      input.value = value;
      input.oninput = refresh;
      paths.append(dom("label", "", label, input));
      return [flag, input];
    });
    function refresh() {
      const valid = inputs.every(([, input]) => input.value && !/[\x00-\x1f\x7f-\x9f]/u.test(input.value));
      const quote = (s) => "'" + (s.startsWith("-") ? "./" : "") + s.replaceAll("'", "'\\''") + "'";
      field.value = valid ? "pixelaudit recheck " + inputs.map(([flag, input]) => flag + " " + quote(input.value)).join(" ") +
        (view.explain ? " --explain" : "") : "";
      feedback.textContent = valid ? "" : "请填写完整路径，避免控制字符。";
      $("confirm-copy").disabled = !valid;
    }
    refresh();
    inputs[0][1].focus();
  }
  dialog.addEventListener("close", () => {
    if (!$("command-paths").hidden && !dialog.open) {
      $("command-paths").replaceChildren();
      field.value = "";
    }
  });
  function copyAgent(a, coverage) {
    const { format, command, scope, status, exit_code, redacted, selected_sample, next_step, ...detail } = a;
    const ordered = {
      format,
      command,
      scope,
      status,
      exit_code,
      redacted,
      selected_sample,
      next_step,
      ...detail,
    };
    const title = selected_sample
      ? "交接当前样本 #" + selected_sample
      : quick
        ? "给 Agent 的 JSON"
        : "整批摘要 · 给 Agent 的 JSON";
    previewCopy(title, coverage, handoffJson(ordered), a.cases?.some((c) => c.explain?.padding?.regions));
  }
  $("close-share").onclick = () => dialog.close();
  $("confirm-copy").onclick = async () => {
    const text = field.value;
    try {
      await navigator.clipboard.writeText(text);
      if (dialog.open && text === field.value) feedback.textContent = "已复制";
    } catch {
      if (!dialog.open || text !== field.value) return;
      field.focus();
      field.select();
      feedback.textContent = "剪贴板不可用，已全选。请手动复制。";
    }
  };
  function sampleStep(sample) {
    const row = view.stageRows?.get(sample);
    const action = view.reviewRows?.get(sample)?.next_step;
    if (!row || row.current.status !== "PASS") return action;
    return action + " 用独立已知答案分别复核两端输入。如果预测仍异常，再查模型输出、坐标还原和后处理。";
  }
  function brief(c, sample) {
    dialog.close();
    const a = view.agent,
      trial = trialReport(c, sample),
      guided = trial && !a.explain_sha256,
      rows = facts(c);
    let step = quick ? a.next_step : sampleStep(sample) || handoff(c).cases[0].next_step;
    if (!quick && a.errors.length)
      step =
        c.status === "PASS" || step === a.next_step
          ? a.next_step
          : "整批  " + a.next_step + "\n当前样本  " + step;
    const current = quick ? "本次数组核验" : "当前样本 #" + sample;
    let coverage = current;
    if (!quick) {
      const included = a.cases.some((item) => item.sample === sample);
      coverage = a.cases.length
        ? "整批展开 " +
          a.cases.length +
          " 例" +
          (a.omitted_cases ? "，省略 " + a.omitted_cases : "") +
          " · #" +
          sample +
          (included ? " 已展开" : " 未展开")
        : "整批统计 · 无异常样本明细";
    }
    if (guided)
      coverage += quick ? " · 默认摘要不含试算，另可交接试算结果" : " · 整批摘要不含试算，可单例交接";
    else if (trial)
      coverage += quick ? " · 含试算" : a.cases.length ? " · 仅含展开项试算" : " · 仅附试算 SHA-256";
    $("coverage").textContent = "Agent · " + coverage;
    $("facts").replaceChildren(
      ...rows.map(([label, items]) => {
        const values = div("fact-values");
        const link = (text, key) => {
          const value = btn(text, () => jump(key));
          value.dataset.stage = key;
          value.title = "跳转至" + (quick ? "原始数组" : stageName[key]) + "详情";
          value.setAttribute("aria-label", label + "，" + text + "，" + value.title);
          return value;
        };
        for (const [text, key] of items) {
          if (Array.isArray(key)) {
            values.append(dom("span", "", text));
            if (key.length)
              values.append(div("stage-links", ...key.map((stage) => link(stageName[stage], stage))));
          } else values.append(key ? link(text, key) : dom("span", "", text));
        }
        return div("fact", small(label), values);
      }),
    );
    $("next-step").lastElementChild.textContent = step;
    renderTrials(trial);
    $("copy-summary").onclick = () =>
      previewCopy("排查摘要", current, humanSummary(c, sample, rows, step, trial));
    $("copy-agent").textContent = quick ? "复制给 Agent" : "复制整批摘要";
    $("copy-agent").onclick = () => copyAgent(a, coverage);
    $("copy-sample").hidden = quick && !guided;
    $("copy-sample").textContent = quick ? "交接试算结果" : "交接当前样本";
    $("copy-sample").onclick = quick
      ? guided
        ? () => copyAgent({ ...a, ...view.handoffs[0] }, "本次数组核验 · 含 FP16 试算和验证详情摘要")
        : null
      : () => {
          const chosen = handoff(c);
          const scope =
            "仅展开原报告样本 #" +
            sample +
            "，保留整批判定和附件统计。" +
            (trial ? "含本例试算。" : "") +
            (chosen.omitted_cases ? "另有 " + chosen.omitted_cases + " 个异常样本未展开。" : "");
          copyAgent({ ...a, ...chosen }, scope);
        };
  }
  let activePlot;
  function inspect(key) {
    activePlot?.abort();
    activePlot = new AbortController();
    active = key;
    const c = selected,
      d = c.stages[key],
      p = view.preview.items[c.id + "/" + key],
      box = $("inspect");
    const seq = ++generation;
    const locator = view.answer2 ? {sample: String(sampleOf(c))} : {id: c.id};
    const hash = "#" + new URLSearchParams({ scene: String(scene), ...locator, stage: key });
    if (location.hash !== hash) history.replaceState(null, "", hash);
    [...$("steps").children].forEach((n, i) => n.setAttribute("aria-pressed", String(keyOrder[i] === key)));
    const name = quick ? "原始数组" : stageName[key];
    const headline = div(
      "panel-title",
      div("row", dom("h2", "", name), badge(d.status)),
      small(d.metrics ? "零基坐标  [x, y, c]" : "不进行逐元素相减"),
    );
    box.replaceChildren(headline);
    if (!quick) {
      const stage = checksOf(c)[key], current = stageRow(c)?.current, full = current?.stages[key],
        notes = div(
          "stage-audit",
          "附件  " + attachmentsAt(stage),
          dom(
            "span",
            "",
            full ? "原位数值  " + relation(full.numeric) + " · " + semanticsText[full.semantics] :
              stage.numeric === "UNAVAILABLE" ? "无可比数值" : "数值  " + numericLabel[stage.numeric],
          ),
        );
      if ([stage.ref, stage.cand].some((entry) => entry.state === "FAILED")) notes.classList.add("failed");
      box.append(notes);
      if (full) {
        const area = div("stage-context", dom("strong", "", "最终输入 " + current.final_input),
          " · " + relation(current.stages.model_input.numeric) + "。跨阶段传播与模型效果未核。");
        for (const line of geometryLines(current)) area.append(div("", line));
        box.append(area);
      }
    }
    if (
      d.status === "INCOMPLETE" &&
      !d.metrics &&
      (unverified(c, key, "ref") || unverified(c, key, "cand"))
    ) {
      const warning = div("warning");
      const png = originalOf(c);
      if (png?.reason && png.reason !== "SOURCE_MISMATCH") {
        warning.append(originalReasons[png.reason] + "。");
      } else if (d.codes.includes("SOURCE_MISMATCH")) {
        warning.append("完整原件 SHA-256 不匹配。");
        const src = contextOf(c)?.source_prefixes;
        if (src)
          warning.append(
            "以下只列前缀，前缀相同不能证明同源。",
            mono(["套件", "参考", "候选"].map((label, i) => label + " " + (src[i] || "缺项")).join("  ·  ")),
            dom("br", ""),
          );
      }
      for (const [side, label] of [
        ["ref", "参考"],
        ["cand", "候选"],
      ])
        if (d[side + "_codes"].includes("HASH")) warning.append(label + "端快照摘要不匹配。");
      warning.append("缺少可核验的成对快照。仅保留各侧可独立确认的证据，未作两端数值比较。");
      box.append(warning);
    }
    const channels =
      p?.pixels?.channels || ["ref", "cand"].map((side) => declaration(c, key, side)?.channels);
    if (differentOrders(channels) && !unverified(c, key, "ref") && !unverified(c, key, "cand"))
      box.append(
        div(
          "channel-note",
          "声明色序不同，参考 " + channels[0] + "，候选 " + channels[1] + "。",
          d.metrics ? "按原始通道编号逐项比较，未重排数据。" : "",
        ),
      );
    if (!quick && report.mode === "full" && key !== "decoded") box.append(measurements(c));
    if (d.metrics) box.append(metrics(d, key, p?.spatial));
    const featured = !p?.pixels && p?.points?.length ? keyPoints(p, channels) : null;
    // A region can be selected before the full raster has finished inflating.
    let pending, locate;
    const go = p?.pixels
      ? (at) => {
          if (locate) locate(at);
          else pending = at;
        }
      : featured?.jump;
    if (p?.spatial) box.append(profile(p.spatial, go));
    else if (d.metrics?.max_abs === 0) box.append(div("flat",
      small(view.answer3 ? "原位最大绝对差为 0，未附行列分布。" : "各行、各列 MAE 均为 0。")));
    if (featured) {
      box.append(
        featured.box,
        div(
          "hint",
          "已保留关键像素。需要完整预览时可增加 ",
          mono("--preview-budget-mib"),
          quick ? "。" : "，或只预览 " + (view.showIds ? c.id : "样本 #" + sampleOf(c)) + "（--preview-case）。",
          "单对原始数组上限 48 MiB。",
        ),
      );
    } else if (p?.pixels) {
      const mount = div("preview", small("正在解码本地数据…"));
      box.append(mount);
      renderPixels(mount, p, d, seq)
        .catch(() => {
          mount.replaceChildren(div("warning", "当前浏览器无法解压预览，请使用现代浏览器离线打开。"));
          if (p.points?.length) {
            const fallback = keyPoints(p, channels);
            mount.append(fallback.box);
            return fallback.jump;
          }
        })
        .then((jump) => {
          if (generation !== seq) return;
          locate = jump;
          if (pending) locate?.(pending);
        });
    } else {
      const both = div("grid2");
      for (const side of ["ref", "cand"]) both.append(geometry(c, key, side, p?.first));
      box.append(both);
    }
    if (d.codes.length) {
      box.append(div("codes", ...d.codes.map((k) => mono(k))));
      if (p?.pixels && (d.ref_codes.length || d.cand_codes.length)) {
        const notes = ["ref", "cand"].map(
          (side) =>
            (side === "ref" ? "参考" : "候选") +
            "  " +
            describeDeclaration(c, key, side) +
            "  " +
            d[side + "_codes"].join(" · "),
        );
        box.append(div("hint", notes[0], dom("br", ""), notes[1]));
      }
    }
    if (d.status === "SKIP")
      box.append(
        div(
          "hint",
          report.mode === "input"
            ? "仅查输入策略不判断上游阶段。"
            : "缺少一侧或双方可选的缩放快照，此阶段未参与判定。",
        ),
      );
    else if (d.metrics && !p?.pixels && !featured)
      box.append(
        div(
          "hint",
          p?.first ? "首次超差 " + point(p.first) + "。" : "",
          view.preview.local ? "当前为无图示意。可尝试 " : "当前为无图示意。使用 ",
          mono(
            view.preview.local
              ? quick
                ? "--preview-budget-mib 12"
                : "--preview local --preview-case " + (view.showIds ? c.id : "<本地样本 ID>")
              : "--preview local",
          ),
          " 生成可取点的本地报告。单对原始数组上限 48 MiB。",
        ),
      );
    else if (
      d.status !== "INCOMPLETE" &&
      d.codes.includes("SHAPE") &&
      !d.metrics &&
      d.ref_shape &&
      d.cand_shape &&
      dims(d.ref_shape) !== dims(d.cand_shape)
    )
      box.append(div("hint", "两端形状不同，无法在同一坐标系逐点比较。保留原始尺寸，未做广播或拉伸。"));
    guidance(c, key, p);
  }
  function profile(s, onJump) {
    const grid = div("grid2 profiles");
    for (const [name, axis, letter] of [
      ["行 MAE", s.row, "y"],
      ["列 MAE", s.column, "x"],
    ]) {
      const card = div(
        "axis",
        div(
          "row",
          dom("strong", "", name),
          mono("峰值 " + fmt(axis.max) + " · " + letter + " = " + axis.index),
        ),
      );
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      const path = document.createElementNS(svg.namespaceURI, "path");
      svg.setAttribute("viewBox", "0 0 " + axis.bars.length + " 36");
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("role", "img");
      svg.setAttribute(
        "aria-label",
        name + "，" + axis.len + " 个位置，最高值 " + axis.max + " 位于 " + axis.index,
      );
      path.setAttribute(
        "d",
        axis.bars
          .map((h, i) => "M" + i + " 36v-" + (h ? Math.max(1, (h * 34) / 255) : 0) + "h1V36Z")
          .join(""),
      );
      svg.append(path);
      card.append(svg, div("range", small(letter + " = 0"), small(String(axis.len - 1))));
      grid.append(card);
    }
    const info = div("spatial", grid);
    const note =
      "各轴独立缩放，每格保留区间峰值。完整数值见 " +
      (quick ? "导出 JSON 的 analysis" : "配套 analysis.json") +
      "。" + (view.answer3 ? "行列分布仅供本地查看，inspect 未核。" : "");
    if (!s.region_count) {
      info.append(small(note + "没有超过容差的连通区域。"));
      return info;
    }
    const regions = dom("details", "regions");
    const first = s.regions[0];
    const summary = dom(
      "summary",
      "",
      "超差区域 " + count(s.region_count) + " 个",
      mono("最高峰 " + point(first.max_at_xyc) + " · " + count(first.different_pixels) + " px"),
    );
    regions.append(
      summary,
      small(note + "仅超差像素按八邻域连通。按超差峰值排列，列出前 " + s.regions.length + " 个区域。"),
    );
    s.regions.forEach((r, i) => {
      const [x, y, x1, y1] = r.bbox_xyxy;
      const entry = div(
        "region",
        div(
          "",
          dom("strong", "", "区域 " + (i + 1) + " · " + count(r.different_pixels) + " px"),
          mono("x [" + x + ", " + x1 + ")  y [" + y + ", " + y1 + ")"),
        ),
        div("", small("峰值 " + fmt(r.max_abs)), mono(point(r.max_at_xyc))),
      );
      if (onJump) entry.append(btn("定位峰值", () => onJump(r.max_at_xyc)));
      regions.append(entry);
    });
    info.append(regions);
    return info;
  }
  function differentOrders(channels) {
    return channels?.[0] && channels[1] && channels[0] !== channels[1];
  }
  function channelLabel(channels, index) {
    const suffix = differentOrders(channels)
      ? " · 参考 " + channels[0][index] + " / 候选 " + channels[1][index]
      : channels?.[0]
        ? " · " + channels[0][index]
        : "";
    return "通道 " + index + suffix;
  }
  function readingsText(a, b, channels) {
    // Six significant digits can hide an actual one-ULP difference. Nine
    // distinguish finite float32 values; keep the short form otherwise.
    const display = (v, i) =>
      a[i] !== b[i] && fmt(a[i]) === fmt(b[i]) ? Number(v.toPrecision(9)).toString() : fmt(v);
    const mismatch = differentOrders(channels);
    const ref = mismatch ? "参考 " + channels[0] : "参考",
      cand = mismatch ? "候选 " + channels[1] : "候选";
    const text = mono(
      [
        ref + "  " + a.map(display).join("   "),
        cand + "  " + b.map(display).join("   "),
        (mismatch ? "候选 − 参考  " : "差值  ") + b.map((v, c) => fmt(v - a[c])).join("   "),
      ].join("\n"),
    );
    text.title = ref + " " + a.join(", ") + "\n" + cand + " " + b.join(", ");
    return text;
  }
  function keyPoints(p, channels) {
    const buttons = div("row"),
      numbers = div("readings"),
      box = div("points", buttons, numbers);
    const jump = (at) => {
      const idx = p.points.findIndex((v) => v.at.every((n, i) => n === at[i]));
      if (idx < 0) return;
      const v = p.points[idx];
      for (const [i, b] of [...buttons.children].entries()) b.setAttribute("aria-pressed", String(i === idx));
      numbers.replaceChildren(
        div(
          "",
          small(
            (differentOrders(channels) ? channelLabel(channels, v.at[2]) : "原始通道顺序") +
              " · " +
              point(v.at),
          ),
          dom("div", "", readingsText(v.reference, v.candidate, channels)),
        ),
      );
    };
    for (const v of p.points) buttons.append(btn(point(v.at), () => jump(v.at)));
    jump(p.points[0].at);
    return {
      box,
      jump: (at) => {
        jump(at);
        numbers.scrollIntoView({ block: "nearest" });
      },
    };
  }
  function metrics(d, key, s) {
    const m = d.metrics,
      wh = dimensions(d.ref_shape, key, "ref"),
      total = wh ? wh[0] * wh[1] : 0;
    const item = (name, value, detail) => div("metric", small(name), dom("strong", "", value), small(detail));
    return div(
      "quant",
      item("超差像素", count(m.different_pixels), total ? "共 " + count(total) + " px" : "按三通道合并"),
      item("超差标量", count(m.different_elements), total ? "共 " + count(total * 3) + " 个" : "逐元素"),
      item("最大绝对误差", fmt(m.max_abs), point(m.max_at_xyc)),
      item("平均绝对误差", fmt(m.mean_abs), "全部标量"),
      item("P99.9", s ? fmt(s.p999_abs) : view.answer3 ? "未附" : "0", "绝对差 · 最近秩"),
      item("超差区域", s ? count(s.region_count) : view.answer3 ? "未附" : "0", "八邻域"),
    );
  }
  // Show the recorded letterbox geometry independently of the pixel budget.
  // Never promote a derived or inconsistent record to a measurement.
  function disputedGeometry(c, side) {
    const rule = stageRow(c)?.current.stages.letterbox.rules[side];
    if (rule) return rule.geometry === "UNKNOWN" && rule.reason === "EVIDENCE_GAP";
    return c.errors.includes("ORIGINAL_INVALID") ||
      ["resized", "letterbox"].some((k) =>
        c.stages[k][side + "_codes"].some((code) => code === "SOURCE_MISMATCH" || code === "HASH"),
      );
  }
  function measurements(c) {
    const body = dom("tbody", "");
    for (const side of ["ref", "cand"]) {
      const title = side === "ref" ? "参考" : "候选",
        geo = c[side + "_geometry"],
        invalid = c.stages.letterbox[side + "_codes"].includes("GEOMETRY_INVALID");
      const row = dom("tr", "");
      const disputed = disputedGeometry(c, side);
      if (!geo || geo.evidence === "derived" || invalid || disputed) {
        const message = disputed
          ? "关联证据未核实"
          : !geo
            ? "缺少实测记录"
            : invalid
              ? "记录与数组尺寸矛盾"
              : "仅有推算值，缺少实测记录";
        const cell = dom("td", "", message);
        cell.colSpan = 5;
        row.append(dom("th", "", title), cell);
      } else {
        row.append(
          dom("th", "", title + (geo.evidence === "observed" ? " · 自报" : " · 合成")),
          dom("td", "", dims(geo.resized_wh)),
          ...geo.pad_ltrb.map((n) => dom("td", "", String(n))),
        );
      }
      body.append(row);
    }
    const headings = ["补边 · px", "缩放宽×高", "左", "上", "右", "下"];
    return dom(
      "table",
      "measurements",
      dom("thead", "", dom("tr", "", ...headings.map((h) => dom("th", "", h)))),
      body,
    );
  }
  function geometry(c, key, side, first) {
    const ref = side === "ref",
      d = c.stages[key],
      shape = d[side + "_shape"],
      geo = c[side + "_geometry"];
    const wh = dimensions(shape, key, side),
      title = ref ? "参考" : "候选";
    const block = div(
      "geometry " + (ref ? "left" : "right"),
      div("leg", title + (quick ? "" : " · " + report[side + "_id"])),
    );
    const codes = d[side + "_codes"];
    if (shape && unverified(c, key, side)) {
      const note = codes.includes("SOURCE_MISMATCH") ? "原件不符，与本样本的关联未核实" : "声明未核实";
      block.append(div("missing", note), small(codes.join("  ")));
      return block;
    }
    if (!shape) {
      block.append(div("missing", "未采集"), small(codes.join("  ")));
      return block;
    }
    block.append(
      div("geom-title", dims(shape)),
      small(quick ? report[side + "_layout"] : "声明 " + describeDeclaration(c, key, side)),
    );
    const known =
      geo &&
      geo.evidence !== "derived" &&
      key !== "decoded" &&
      !disputedGeometry(c, side) &&
      !c.stages.letterbox[side + "_codes"].includes("GEOMETRY_INVALID") &&
      !c.stages.letterbox[side + "_codes"].includes("ABI") &&
      !codes.includes("ABI") &&
      (key !== "model_input" || dims(wh) === dims(report.policy.target_wh));
    if (!wh || codes.includes("ABI")) {
      block.append(div("missing", "无法确认坐标系"), small(codes.join("  ")));
      return block;
    }
    let [w, h] = wh;
    let [l, t, r, b] = known ? geo.pad_ltrb : [0, 0, 0, 0];
    const [cw, ch] = known ? geo.resized_wh : wh;
    if (known) {
      w = l + r + cw;
      h = t + b + ch;
    }
    const chart = div("chart");
    chart.style.aspectRatio = w + " / " + h;
    chart.style.width = "min(100%, " + (225 * w) / h + "px)";
    if (w / h < 0.2 || w / h > 5) chart.style.minHeight = "14px";
    const container = div("drawing", chart);
    block.append(container);
    const place = (cls, x, y, width, height, text) => {
      const elem = div(cls, text);
      Object.assign(elem.style, {
        left: (100 * x) / w + "%",
        top: (100 * y) / h + "%",
        width: (100 * width) / w + "%",
        height: (100 * height) / h + "%",
      });
      chart.append(elem);
    };
    if (known) {
      place("content", l, t, cw, ch, Math.min(cw, ch) / Math.max(w, h) > 0.24 ? dims([cw, ch]) : "");
      if (t / h > 0.13) place("pad", 0, 0, w, t, "上 " + t);
      if (b / h > 0.13) place("pad", 0, t + ch, w, b, "下 " + b);
      if (l / w > 0.15) place("pad", 0, 0, l, h, "左 " + l);
      if (r / w > 0.15) place("pad", l + cw, 0, r, h, "右 " + r);
      const other = c[ref ? "cand_geometry" : "ref_geometry"];
      if (
        other &&
        other.evidence !== "derived" &&
        !disputedGeometry(c, ref ? "cand" : "ref") &&
        c.stages.letterbox.codes.includes("GEOMETRY")
      ) {
        const [ox, oy] = other.pad_ltrb,
          [ow, oh] = other.resized_wh;
        if (oy + oh !== t + ch) place("bound", l, t + ch - 1, cw, 1, "");
        if (ox + ow !== l + cw) place("bound", l + cw - 1, t, 1, ch, "");
        if (oy !== t) place("bound", l, t, cw, 1, "");
        if (ox !== l) place("bound", l, t, 1, ch, "");
      }
      block.append(
        div("grid-label", "画布 " + dims([w, h]) + " · 内容 " + dims([cw, ch])),
        div("small", "x [" + l + ", " + (l + cw) + ")   y [" + t + ", " + (t + ch) + ")"),
      );
    } else {
      chart.classList.add("xy");
      const at = d.metrics?.max_at_xyc;
      if (at) {
        const dot = div("pin");
        Object.assign(dot.style, {
          left: (100 * (at[0] + 0.5)) / w + "%",
          top: (100 * (at[1] + 0.5)) / h + "%",
        });
        chart.append(dot);
      } else chart.append(dom("strong", "", dims(wh)));
      block.append(
        div("grid-label", at ? "最大差位置 " + point(at) : "数组范围 " + dims(wh)),
        div("small", first ? "首次超差 " + point(first) : "坐标示意 · 不含像素"),
      );
    }
    if (codes.length) block.append(div("codes", ...codes.map(mono)));
    return block;
  }
  function missingEvidence(c, key) {
    // A missing array and missing geometry share a protocol code. Use the
    // independent attachment result, not the presence of a pair metric.
    const check = checksOf(c)[key],
      declaredOnly = report.mode === "input" && key !== "model_input",
      missing = [];
    for (const side of ["ref", "cand"]) {
      const items = [];
      if ((!declaredOnly && check[side].state === "ABSENT") || check[side].reason === "MISSING")
        items.push(stageName[key] + "快照");
      if (missingGeometry(c, key, side)) items.push("实测缩放尺寸和四边距");
      if (items.length) missing.push(sides[side] + "端的" + items.join("、"));
    }
    if (!missing.length) return "核对两端附件状态及采集清单，保留可独立核实的证据。";
    if (declaredOnly)
      return "找回清单中已声明的" + missing.join("、") + "，核对附件摘要。本次不判断上游数值。";
    return (
      "核对并补采" +
      missing.join("，") +
      (key === "resized" ? "，覆盖范围变化后新建基线。" : "，保留其余实测证据后重跑。")
    );
  }
  function valueAdvice(c, key) {
    if (quick) return "核对两份数组的采集位置、物理通道顺序和数值范围，再用同一输入复验。";
    if (report.mode === "input")
      return "仅查输入未判定上游阶段。若需定位，请用完整策略比较解码、缩放和补边结果。";
    if (key === "decoded") return "核对 PNG 解码路径和第一处异常像素的通道顺序。";
    for (const prior of keyOrder.slice(0, keyOrder.indexOf(key))) {
      const d = c.stages[prior];
      if (d.codes.includes("MISSING")) return missingEvidence(c, prior);
      if (d.status === "INCOMPLETE") return "先核对" + stageName[prior] + "的证据缺口，再沿处理顺序复验。";
      if (d.status === "DIFF") return "先复核" + stageName[prior] + "的差异，再用同一输入追踪到当前阶段。";
    }
    if (key === "resized") return "固定缩放尺寸，使用斜边和周期纹理对照插值设置。";
    if (c.stages.resized.status === "SKIP") return "如需核对缩放阶段，可" + missingEvidence(c, "resized");
    if (key === "letterbox") return "缩放结果已通过。分别检查画布的填充值和有效内容的复制位置。";
    return "补边画布已通过。核对送入模型前的通道顺序、归一化系数和张量打包方式。";
  }
  function guidance(c, key, p) {
    const d = c.stages[key],
      m = d.metrics,
      code = (k) => d.codes.includes(k),
      box = $("guidance");
    let seen = "",
      limit = "",
      next = "";
    const a = dimensions(d.ref_shape, key, "ref"),
      b = dimensions(d.cand_shape, key, "cand");
    const stage = quick ? "数组" : stageName[key];
    if (d.status === "PASS") {
      seen =
        stage +
        "在本次规则下通过。" +
        (m && m.max_abs ? "仍有非零残差，最大值为 " + fmt(m.max_abs) + "。" : "");
      limit = "相同数值无法单独证明通道语义。预处理一致也不能证明预测一致。";
      next = "增加非灰阶对照。若预测仍不一致，用相同输入回放两端，检查模型图、精度和后处理。";
    } else if (d.status === "SKIP") {
      seen = "此处没有参与本次比较。";
      limit = "不能确定这一步是否一致。";
      next =
        report.mode === "input"
          ? "若需定位上游，请先核对已有记录，按完整策略补齐缺项。"
          : missingEvidence(c, key);
    } else if (d.status === "INCOMPLETE") {
      const who = ["ref", "cand"]
        .filter((s) => d[s + "_codes"].length)
        .map((s) => (s === "ref" ? "参考" : "候选") + "端 " + d[s + "_codes"].join("、"))
        .join("，");
      seen =
        stage +
        "证据不足。" +
        who +
        (c.first_diff ? "。最早已确认差异在" + stageName[c.first_diff] + "。" : "。");
      limit = "无法据此确认阶段一致或排除其他原因。";
      next = code("SOURCE_MISMATCH")
        ? "核对原件与套件的绑定，重新采集" +
          ["ref", "cand"]
            .filter((side) => d[side + "_codes"].includes("SOURCE_MISMATCH"))
            .map((side) => sides[side] + "端")
            .join("和") +
          "的同源记录。保留其他独立成立的差异。"
        : code("GEOMETRY_INVALID")
          ? "核对实际缩放尺寸与左、上、右、下边距之和是否等于画布。"
          : code("MISSING")
            ? missingEvidence(c, key)
            : "核对文件、采集清单和数组摘要，使用完整的新采集目录重跑。";
    } else {
      if (code("ABI")) {
        seen = quick
          ? "两份数组的类型或物理布局不同。"
          : "参考声明 " +
            describeDeclaration(c, key, "ref") +
            "，候选声明 " +
            describeDeclaration(c, key, "cand") +
            "。本阶段要求 " +
            (key === "model_input" ? "float32 · NCHW · RGB。" : "uint8 · HWC · BGR。");
        limit = "即使数值接近，也不能自动转换为通过。";
        next = "确认 CPU 入口的物理排列和声明，用非对称彩色色卡复核。";
      } else if (code("SHAPE") && dims(d.ref_shape) === dims(d.cand_shape)) {
        const expected = key === "decoded" ? contextOf(c)?.wh : report.policy.target_wh;
        seen = "两端形状相同，但均不符合约定。实际宽高 " + dims(a) + "，要求 " + dims(expected) + "。";
        limit = "两端相互一致不能代替尺寸检查。";
        next =
          key === "decoded"
            ? "核实原始 PNG 尺寸与清单，确认采集点位于解码后。"
            : "检查运行期的目标画布与自动矩形补边设置，保持原策略重采。";
      } else if (code("SHAPE")) {
        seen = stage + "形状不同，参考 " + dims(d.ref_shape) + "，候选 " + dims(d.cand_shape) + "。";
        if (a && b && !code("ABI") && a[0] === b[0] && a[1] !== b[1])
          seen += "高度相差 " + Math.abs(a[1] - b[1]) + " px。";
        limit = "仅凭尺寸无法区分目标尺寸取整、裁剪或自动矩形补边。";
        next =
          key === "resized"
            ? "先核对两端传入 resize 的目标尺寸和取整规则。只改一个设置，重新采集并复验。"
            : "核对采集位置、通道轴和生效的目标画布，再按原始形状重采。";
      } else if (code("GEOMETRY")) {
        seen =
          "两端有效内容范围不同。" +
          (m?.different_pixels === 0 ? "即使像素全部相同，几何检查仍不通过。" : "");
        limit = "内容尺寸和边距分配需要分别核查。";
        next = "固定缩放结果，对照四边实测值。剩余边距为奇数时，检查多出的 1 px 分到哪一侧。";
      } else if (code("NONFINITE")) {
        seen = "检测到 NaN 或无穷值，未生成数值指标。";
        limit = "无法对非有限值进行可靠误差排序。";
        next = "逐段检查除数、类型转换和输入初始化。用有限值重新采集。";
      } else if (code("RANGE")) {
        seen = "模型输入存在 [0, 1] 以外的值。";
        limit = "超出值域本身无法说明是哪一步归一化引起。";
        next = "核对实际送入的 dtype、缩放系数和偏移量，检查打包前后的值。";
      } else {
        seen =
          stage +
          "有 " +
          count(m?.different_pixels || 0) +
          " 个像素超差。" +
          (p?.first ? "首次出现在 " + point(p.first) + "。" : "");
        limit = "差异位置不能单独确定缩放、色序或归一化的代码原因。";
        next = valueAdvice(c, key);
      }
    }
    if (!quick && c.first_diff === "resized" && d.status === "DIFF" && key !== "resized")
      next = "先复核最早出现差异的缩放阶段。固定两端 resize 的实际目标尺寸，再核对后续阶段。";
    if (!quick && c.first_diff && d.status !== "INCOMPLETE")
      seen +=
        " 最早已确认差异在" +
        stageName[c.first_diff] +
        "，此前" +
        (c.last_match_before
          ? "最后通过的位置是" + stageName[c.last_match_before] + "。"
          : "没有已通过的对照点。");
    if (!quick && key === "resized" && code("SHAPE") && report.policy.target_wh.every((n) => n === 640)) {
      next += view.explain
        ? " " + roundingProbe
        : " 若已确认居中等比、无裁剪且关闭 auto，可运行 pixelaudit probe rounding -o probe.png，实测内容高度后再选择下一张。";
    }
    if (quick && report.compatible_candidate_orders?.length) {
      const trials = report.compatible_candidate_orders.map((order) => "[" + order.join(", ") + "]");
      limit =
        "按 " +
        trials.join(" 或 ") +
        " 重排候选通道后，所有值都在原容差内。试算无法确定真实色序或哪一端有误。原始判定仍为超差。";
      next = view.explain
        ? "运行 pixelaudit probe color -o chart.png，将同一张 640 × 640 色卡以恒等几何送入两端。在相同阶段分别采集并运行 pixelaudit probe color --input observed.npy。仅在色序已确认时指定 --reference。"
        : "运行 pixelaudit probe color -o chart.png，将色卡以恒等几何送入两端。分别采集并运行 pixelaudit probe color --input observed.npy。";
    }
    if (quick) limit += " 快速检查未核验原件和上游流程。";
    if (originalOf(c)?.reason) {
      seen = sourceLine(c) + "。";
      limit = "附件与清单各自相符也不能证明同源。该例禁止作差，不能据此判定恢复。";
      next = reviewOf(c).next_step;
    }
    const note = (title, body) => div("note", dom("h3", "", title), dom("p", "", body));
    box.replaceChildren(
      dom("h2", "", "证据与下一步"),
      note("已观察", seen),
      note("尚不能确定", limit),
      note("建议复验", next),
    );
  }
  // Some engines expose only integer CSS pointer coordinates. At fractional
  // zoom a CSS cell can span one or two physical pixels. Paint all of those
  // pixels from the same lookup used for a click, including after scrolling.
  function fractionalRaster(frame, canvas, img, width, height, ratio, step, cell) {
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    const ctx = canvas.getContext("2d");
    const output = ctx.createImageData(canvas.width, canvas.height);
    const colors = new Uint32Array(img.data.buffer),
      pixels = new Uint32Array(output.data.buffer);
    // Align the document origin to a whole device pixel, within the padding.
    const phase = (edge, viewport, scroll) => {
      const previous = parseFloat(frame.style[edge]) || 0;
      const origin = viewport - previous + scroll;
      const snapped = Math.round(origin / step) * step;
      const shift = snapped - Math.round(origin);
      if (shift !== previous) frame.style[edge] = shift + "px";
      return snapped * ratio - Math.round(scroll * ratio) - Math.round(snapped - scroll) * ratio;
    };
    const positions = (offset, size, count) =>
      Uint32Array.from({ length: size * ratio }, (_, i) => cell((offset + i + 0.5) / ratio, 0, size, count));
    let lastX, lastY;
    return () => {
      const rect = frame.getBoundingClientRect();
      const x = phase("left", rect.left, scrollX),
        y = phase("top", rect.top, scrollY);
      if (x === lastX && y === lastY) return;
      lastX = x;
      lastY = y;
      // Only copy the already pooled colors. Never rescan the input tensors.
      const xs = positions(x, width, img.width),
        ys = positions(y, height, img.height);
      let k = 0;
      for (let j = 0; j < ys.length; j++)
        for (let i = 0; i < xs.length; i++) pixels[k++] = colors[ys[j] * img.width + xs[i]];
      ctx.putImageData(output, 0, 0);
    };
  }
  async function renderPixels(mount, record, d, seq) {
    const { dtype, layout, wh, channels, data, encoding, palette } = record.pixels,
      [w, h] = wh,
      n = w * h;
    const bytes = await inflate(data);
    if (generation !== seq) return;
    let values;
    if (encoding === "delta8" || encoding === "indexed32") {
      const packed = new Uint8Array(bytes),
        stride = layout === "NCHW" ? 1 : 3;
      if (packed.length !== 6 * n) throw new Error("filter length");
      for (let i = stride; i < 3 * n; i++) packed[i] += packed[i - stride];
      for (let i = 0; i < 3 * n; i++) packed[3 * n + i] += packed[i];
      if (encoding === "indexed32") {
        const words = new Uint32Array(6 * n);
        for (let i = 0; i < words.length; i++) words[i] = palette[packed[i]];
        values = new Float32Array(words.buffer);
      } else values = packed;
    } else values = dtype === "<f4" ? new Float32Array(bytes) : new Uint8Array(bytes);
    if (values.length !== 6 * n) throw new Error("data length");
    const read = (side, p, c) => values[3 * n * side + (layout === "NCHW" ? c * n + p : 3 * p + c)];
    let mode = isDemo && active === "model_input" ? "abs" : "pair",
      channel = record.first?.[2] ?? d.metrics.max_at_xyc?.[2] ?? 0;
    const controls = div("preview-controls"),
      modes = div("seg"),
      selectChannel = dom("select", "");
    selectChannel.setAttribute("aria-label", "查看通道");
    choices(
      selectChannel,
      [0, 1, 2].map((c) => [String(c), channelLabel(channels, c)]),
    );
    selectChannel.value = String(channel);
    const scale = dom("select", "");
    choices(scale, [
      ["1", "± 100% 峰值"],
      ["0.25", "± 25% 峰值"],
      ["0.05", "± 5% 峰值"],
    ]);
    scale.setAttribute("aria-label", "显示范围");
    controls.append(modes, div("row", selectChannel, scale));
    const plots = div(""),
      legend = div("color-key"),
      detail = div("readouts");
    const [x0, y0] = record.first || d.metrics.max_at_xyc || [Math.floor(w / 2), Math.floor(h / 2)];
    let x = x0,
      y = y0,
      markers = [];
    const xInput = dom("input", ""),
      yInput = dom("input", "");
    for (const [el, size] of [
      [xInput, w],
      [yInput, h],
    ]) {
      el.type = "number";
      el.min = "0";
      el.max = String(size - 1);
      el.step = "1";
      el.onchange = () => {
        x = Math.max(0, Math.min(w - 1, Math.floor(Number(xInput.value) || 0)));
        y = Math.max(0, Math.min(h - 1, Math.floor(Number(yInput.value) || 0)));
        show();
      };
    }
    const locate = (coords) => {
      [x, y, channel] = coords;
      selectChannel.value = String(channel);
      mode === "pair" ? show() : draw();
    };
    const jump = (label, coords) => {
      const b = btn(label, () => locate(coords));
      b.disabled = !coords;
      return b;
    };
    const inputs = div(
      "row",
      dom("label", "", "x", xInput),
      dom("label", "", "y", yInput),
      jump("首次超差", record.first),
      jump("最大差", d.metrics.max_at_xyc),
    );
    const patch = dom("canvas", "patch");
    patch.width = patch.height = 9;
    patch.setAttribute("aria-label", "候选局部 9 × 9");
    const cursorMAE = dom("div", "cursor-mae");
    const text = dom("span", ""),
      numbers = div(
        "readings",
        div("patch-frame", patch),
        div("", small("候选局部 9 × 9 · 按原始通道顺序读数"), dom("div", "", text), cursorMAE),
      );
    // Quick arrays have no declared semantic range. Use a single scale for
    // both images and their patches, never normalize either side separately.
    let low = 0,
      high = dtype === "|u1" ? 255 : 1,
      colorRange = dtype === "|u1" ? "0–255" : "显示截取 [0,1]，读数保留原值";
    if (quick && dtype === "<f4") {
      // Only finite, comparable arrays can reach the preview.
      let min = values[0],
        max = values[0];
      for (const v of values) {
        if (v < min) min = v;
        if (v > max) max = v;
      }
      if (min < 0 || max > 1) {
        low = min;
        high = max;
        const range = [low, high].map((v) => Number(v.toPrecision(9))).join(", ");
        colorRange =
          "两端共用显示范围 [" + range + "]" + (low === high ? "，常数显示为中灰" : "") + "，读数保留原值";
      }
    }
    const gain = high === low ? 0 : 255 / (high - low);
    const sourceRGB = (s, i, c) =>
      gain ? (read(s, i, channels?.[s] === "BGR" ? 2 - c : c) - low) * gain : 128;
    const raw = (s, i) => [0, 1, 2].map((c) => read(s, i, c));
    function mean(start, stride, len) {
      let total = 0;
      for (let i = 0; i < len; i++) {
        const pos = start + stride * i;
        for (let c = 0; c < 3; c++) total += Math.abs(read(1, pos, c) - read(0, pos, c));
      }
      return total / (3 * len);
    }
    function show() {
      const row = mean(y * w, 1, w),
        column = mean(x, w, h);
      cursorMAE.textContent = "行 MAE " + fmt(row) + "  ·  列 MAE " + fmt(column);
      cursorMAE.title = "y = " + y + " · " + row + " / x = " + x + " · " + column;
      xInput.value = x;
      yInput.value = y;
      for (const { dot, cols, rows } of markers)
        Object.assign(dot.style, {
          left: ((Math.floor((x * cols) / w) + 0.5) * 100) / cols + "%",
          top: ((Math.floor((y * rows) / h) + 0.5) * 100) / rows + "%",
        });
      const i = y * w + x,
        a = raw(0, i),
        b = raw(1, i);
      text.replaceChildren(readingsText(a, b, channels));
      const ctx = patch.getContext("2d"),
        img = ctx.createImageData(9, 9);
      for (let row = 0; row < 9; row++)
        for (let col = 0; col < 9; col++) {
          const xx = x + col - 4,
            yy = y + row - 4,
            j = 4 * (row * 9 + col);
          if (xx < 0 || xx >= w || yy < 0 || yy >= h) continue;
          for (let c = 0; c < 3; c++) img.data[j + c] = sourceRGB(1, yy * w + xx, c);
          img.data[j + 3] = 255;
        }
      ctx.putImageData(img, 0, 0);
    }
    detail.append(inputs, numbers);
    mount.replaceChildren(controls, plots, legend, detail);
    const { signal } = activePlot;
    let alignRaster, densityTimer;
    signal.addEventListener("abort", () => clearInterval(densityTimer), { once: true });
    window.addEventListener("scroll", () => alignRaster?.(), { passive: true, signal });
    function draw() {
      alignRaster = null;
      markers = [];
      const ratio = window.devicePixelRatio;
      // Bound the extra backing store and the alignment shift (8px padding).
      const unit =
        ratio > 1 && ratio <= 4 && !Number.isInteger(ratio)
          ? [2, 3, 4, 5, 6, 7, 8].find((n) => Number.isInteger(ratio * n)) || 1
          : 1;
      const pair = mode === "pair",
        signed = mode === "signed";
      // Some displays change scale without firing a media or resize event.
      // Check only the ratio while a heatmap is open, never the pixel data.
      clearInterval(densityTimer);
      if (!pair)
        densityTimer = setInterval(() => {
          if (!document.hidden && ratio !== window.devicePixelRatio) refresh();
        }, 250);
      Array.from(modes.children).forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.key === mode)),
      );
      selectChannel.hidden = !signed;
      scale.hidden = pair;
      plots.className = pair ? "vis2" : "";
      plots.replaceChildren();
      legend.replaceChildren();
      const range = d.metrics.max_abs * Number(scale.value);
      // Keep the pooled grid aligned with whole CSS pixels. Fractional
      // resizing can move a one-pixel stripe across a cell boundary.
      const limit = Math.min(720, Math.max(16, (360 * w) / h));
      const available = Math.max(16, mount.getBoundingClientRect().width - 16);
      const step = pair ? 1 : unit;
      const align = (n) => Math.max(Math.ceil(16 / step), Math.floor(n / step)) * step;
      const displayWidth = align(Math.min(available, limit));
      const displayHeight = align(Math.min(360, Math.round((displayWidth * h) / w)));
      let clipped = 0;
      for (let side = 0; side < (pair ? 2 : 1); side++) {
        const canvas = dom("canvas", "");
        // Pool by maximum absolute magnitude at display resolution. A single
        // altered scanline must survive downsampling, including signed views.
        const cols = pair ? w : Math.min(w, displayWidth),
          rows = pair ? h : Math.min(h, displayHeight);
        canvas.width = cols;
        canvas.height = rows;
        const peak = pair ? null : new Float64Array(cols * rows);
        const source = pair ? null : new Int32Array(cols * rows).fill(-1);
        const label = pair
          ? (side ? "候选" : "参考") + (channels ? " · " + channels[side] : " · 通道 0/1/2")
          : signed
            ? differentOrders(channels)
              ? "通道 " + channel + " · 候选 " + channels[1][channel] + " − 参考 " + channels[0][channel]
              : "候选 − 参考 · 通道 " + channel
            : "最大绝对差 · 合并三通道" +
              (differentOrders(channels) ? " · 候选 " + channels[1] + " − 参考 " + channels[0] : "");
        const cross = div("cross"),
          frame = div("frame", canvas, cross);
        frame.style.width = "min(100%, " + (pair ? limit : displayWidth) + "px)";
        if (pair) frame.style.aspectRatio = w + " / " + h;
        else frame.style.height = displayHeight + "px";
        frame.tabIndex = 0;
        frame.setAttribute("aria-label", label + "，方向键移动光标");
        markers.push({ dot: cross, cols, rows });
        const ctx = canvas.getContext("2d"),
          img = ctx.createImageData(cols, rows);
        for (let i = 0; i < n; i++) {
          if (pair) {
            for (let c = 0; c < 3; c++) img.data[i * 4 + c] = sourceRGB(side, i, c);
          } else {
            let v = 0;
            if (signed) v = read(1, i, channel) - read(0, i, channel);
            else for (let c = 0; c < 3; c++) v = Math.max(v, Math.abs(read(1, i, c) - read(0, i, c)));
            if (Math.abs(v) > range) clipped++;
            const j = Math.floor(((i % w) * cols) / w) + cols * Math.floor((Math.floor(i / w) * rows) / h);
            if (source[j] < 0 || Math.abs(v) > Math.abs(peak[j])) {
              peak[j] = v;
              source[j] = i;
            }
          }
        }
        if (!pair) {
          for (let i = 0; i < peak.length; i++) {
            const v = peak[i];
            const weight = range ? Math.min(1, Math.abs(v) / range) : 0;
            // Absolute: graphite to white. Signed: black through neutral gray to white.
            // The paired view and cursor values always use the original channels.
            const target = signed && v < 0 ? 0 : 255;
            const neutral = signed ? 128 : 24;
            const intensity = neutral + (target - neutral) * weight;
            for (let c = 0; c < 3; c++) img.data[i * 4 + c] = intensity;
          }
        }
        for (let i = 3; i < img.data.length; i += 4) img.data[i] = 255;
        if (step === 1) ctx.putImageData(img, 0, 0);
        const cell = (pos, start, size, count) => {
          // The raster starts at a rounded CSS edge, even on high-DPI screens.
          // Keep subpixel coordinates, centring only integer pointer samples.
          const center = step > 1 || Number.isInteger(pos) ? Math.floor(pos) + 0.5 : pos;
          const offset = source ? center - Math.round(start) : pos - start;
          return Math.max(0, Math.min(count - 1, Math.floor((count * offset) / size)));
        };
        const pick = (e) => {
          const rect = canvas.getBoundingClientRect();
          const dx = cell(e.clientX, rect.left, rect.width, cols);
          const dy = cell(e.clientY, rect.top, rect.height, rows);
          // Use the same original sample that contributed this displayed cell.
          // Reversing the scale on a pooled heatmap can miss a one-line error.
          const original = source ? source[dy * cols + dx] : dy * w + dx;
          x = original % w;
          y = Math.floor(original / w);
          show();
        };
        frame.onpointerdown = pick;
        frame.onpointermove = (e) => {
          if (e.buttons === 1) pick(e);
        };
        frame.onkeydown = (e) => {
          const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[
            e.key
          ];
          if (delta) {
            e.preventDefault();
            x = Math.max(0, Math.min(w - 1, x + delta[0]));
            y = Math.max(0, Math.min(h - 1, y + delta[1]));
            show();
          }
        };
        const note = w > 6 * h || h > 6 * w ? " · 显示短边至少 16 px" : "";
        plots.append(
          dom("figure", "", dom("figcaption", "", label + " · " + dims(wh) + note), div("pixel-view", frame)),
        );
        if (step > 1) {
          alignRaster = fractionalRaster(frame, canvas, img, displayWidth, displayHeight, ratio, step, cell);
          alignRaster();
        }
      }
      if (pair)
        legend.append(
          small((channels ? "按声明色序显示" : "按通道 0、1、2 映射为 RGB，语义未知") + " · " + colorRange),
        );
      else {
        const ramp = div("ramp");
        ramp.style.background = signed
          ? "linear-gradient(90deg,#000,#808080,#fff)"
          : "linear-gradient(90deg,#181818,#fff)";
        legend.append(
          small("缩略图保留局部最大绝对差，点击读取对应原始像素"),
          signed ? "−" + fmt(range) : "0",
          ramp,
          (signed ? "+" : "") + fmt(range),
          small(
            (signed ? "中心为 0 · " : "") +
              "显示截断 " +
              count(clipped) +
              " px (" +
              ((100 * clipped) / n).toFixed(3) +
              "%)",
          ),
        );
      }
      show();
    }
    for (const [key, label] of [
      ["pair", "两端原值"],
      ["abs", "绝对差"],
      ["signed", "带符号差"],
    ]) {
      const b = btn(label, () => {
        mode = key;
        draw();
      });
      b.dataset.key = key;
      modes.append(b);
    }
    selectChannel.onchange = () => {
      channel = Number(selectChannel.value);
      draw();
    };
    scale.onchange = draw;
    // Resolution can change without a width change when moving the window
    // between displays. Coalesce zoom, rotation and layout notifications.
    let pending = false;
    function refresh() {
      if (pending || signal.aborted || mode === "pair") return;
      pending = true;
      requestAnimationFrame(() => {
        pending = false;
        if (signal.aborted || mode === "pair") return;
        const focused = plots.contains(document.activeElement);
        draw();
        if (focused) plots.querySelector(".frame").focus({ preventScroll: true });
      });
    }
    function watchResolution() {
      const query = matchMedia("(resolution: " + window.devicePixelRatio + "dppx)");
      query.addEventListener(
        "change",
        () => {
          watchResolution();
          refresh();
        },
        { once: true, signal },
      );
    }
    watchResolution();
    if (typeof ResizeObserver !== "undefined") {
      let width = mount.getBoundingClientRect().width;
      const observer = new ResizeObserver(() => {
        if (signal.aborted) return;
        alignRaster?.();
        const current = mount.getBoundingClientRect().width;
        if (width === current) return;
        width = current;
        if (width > 0) refresh();
      });
      observer.observe(mount);
      observer.observe(mount.parentNode);
      signal.addEventListener("abort", () => observer.disconnect(), { once: true });
    }
    draw();
    return (at) => {
      locate(at);
      detail.scrollIntoView({ block: "nearest" });
    };
  }
  function evidence() {
    const r = report,
      box = $("evidence");
    box.replaceChildren();
    const meta = dom(
      "details",
      "",
      dom(
        "summary",
        "",
        "来源与配置",
        small(quick ? "仅两份 NPY" : view.environment.length + " 项两端配置差异"),
      ),
    );
    const table = dom("table", "");
    function row(...cells) {
      table.append(dom("tr", "", ...cells.map((x) => dom("td", "", x))));
    }
    row("字段", "参考", "候选");
    if (!quick) {
      for (const [k, name] of Object.entries({
        name: "生产方",
        version: "版本",
        platform: "平台",
        entry: "入口",
        model_family: "模型族",
        libraries: "依赖",
        settings: "运行配置",
      })) {
        const get = (o) => (Array.isArray(o[k]) ? o[k].join("\n") : o[k]);
        row(name, get(r.ref_producer), get(r.cand_producer));
      }
    }
    row("SHA-256", r.ref_sha256, r.cand_sha256);
    meta.append(table);
    if (!quick) {
      meta.append(
        div("hint", "套件  ", mono(r.suite_sha256), dom("br", ""), "策略  ", mono(r.policy_sha256)),
      );
      if (view.environment.length)
        meta.append(
          div(
            "hint",
            "两端配置差异  ",
            mono(view.environment.join("  ·  ")),
            "。声明变化本身不决定通过与否。",
          ),
        );
    }
    const explainFlag = view.explain && !view.job ? " --explain" : "";
    const originalsFlag = r.originals ? " --originals originals" : "";
    const cmd = quick
      ? "pixelaudit diff py.npy cpp.npy --atol " +
        view.agent.atol +
        " --rtol " +
        view.agent.rtol +
        " --ref-layout " +
        r.ref_layout.toLowerCase() +
        " --cand-layout " +
        r.cand_layout.toLowerCase() +
        " -o fresh.html" +
        explainFlag
      : view.job
        ? "pixelaudit ci --suite suite.json --policy " +
          r.mode +
          '.json --ref reference --images images --program ./candidate --program-sha256 "$PROGRAM_SHA256" --revision "$GITHUB_SHA" --job-id "$GITHUB_RUN_ID.$GITHUB_RUN_ATTEMPT.current"' +
          (view.changes ? " --previous previous/report.json" : "") +
          " --out fresh"
        : "pixelaudit " +
          (view.changes ? "recheck --previous previous/report.json" : "compare") +
          " --suite suite.json --policy " +
          r.mode +
          ".json --ref reference --cand candidate --out fresh" +
          originalsFlag + explainFlag;
    const replay = dom("details", "", dom("summary", "", "本机复现", small("复制命令模板")));
    const copy = btn("复制", async () => {
      try {
        await navigator.clipboard.writeText(cmd);
        copy.textContent = "已复制";
      } catch {
        const range = document.createRange();
        range.selectNodeContents(copy.previousElementSibling);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        copy.textContent = "请复制选区";
      }
    });
    replay.append(
      div("command", mono(cmd), copy),
      small(
        "请将首词 pixelaudit 换成已核验的程序路径，在可信解包根目录可用 ./pixelaudit。替换文件和目录，始终使用新输出路径。" +
          (quick
            ? "数组快速检查不等同于项目回归。"
            : view.job
              ? "请从当前构建步骤传入程序摘要，并沿用项目自己的 producer 声明、色序和布局。"
              : "复验需固定参考记录、套件、策略与采集覆盖。"),
      ),
    );
    if (!quick && r.status === "INCOMPLETE") {
      replay.append(div("hint", "本批证据不足，不能作为复验基线。请先补齐记录并按原策略重新比较。"));
    } else if (!quick && !view.job && !view.changes) {
      const next =
        "pixelaudit recheck --previous previous/report.json --suite suite.json --policy " +
        r.mode +
        ".json --ref reference --cand new-candidate --out fresh-check" +
        originalsFlag + explainFlag;
      const recheck = btn("复制复验指引", () =>
        previewCopy(
          "快照复验指引",
          "首词使用已核验的程序路径。将占位路径替换为原套件、原策略、原参考与新候选，指定全新输出位置。",
          next,
        ),
      );
      replay.append(div("command", mono(next), recheck));
    }
    box.append(meta, replay);
  }
  function downloadJson(name, bytes) {
    const a = dom("a", "");
    a.href = URL.createObjectURL(new Blob([bytes], { type: "application/json" }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  $("download").onclick = () => downloadJson(quick ? "diff.json" : "report.json", view.raw);
  $("status").onchange = () => filter(selected?.id);
  $("query").oninput = () => {
    // An explicit report number always locates that row, even after narrowing
    // the visible list using the batch counters.
    if (/^#\d+$/.test($("query").value.trim())) $("status").value = "";
    filter(selected?.id);
  };
  $("sample").onchange = () => select(filtered[$("sample").selectedIndex]);
  $("previous").onclick = () => select(filtered[filtered.indexOf(selected) - 1]);
  $("next").onclick = () => select(filtered[filtered.indexOf(selected) + 1]);
  $("clear").onclick = () => {
    $("status").value = "";
    $("query").value = "";
    filter();
  };
  if (isDemo) {
    $("scenes").hidden = false;
    list.forEach((v, i) => $("scenes").append(btn(titleOf(v), () => sceneAt(i))));
  }
  function route() {
    const anchor = Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
    const i = Number(anchor.scene);
    sceneAt(Number.isInteger(i) && i >= 0 && i < list.length ? i : 0, anchor);
  }
  window.onhashchange = route;
  route();
})();
