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
  // @language
  // @inputs
  const keyOrder = ["decoded", "resized", "letterbox", "model_input"];
  const stageName = { decoded: L("解码后", "Decoded"), resized: L("缩放后", "Resized"), letterbox: L("补边后", "Padded"), model_input: L("模型输入", "Model input") };
  const labels = {
    PASS: L("通过", "Pass"),
    DIFF: L("有差异", "Difference"),
    INCOMPLETE: L("证据不足", "Incomplete"),
    SKIP: L("跳过", "Skipped"),
    resolved: L("差异消失", "No longer seen"),
    persistent: L("仍有差异", "Persistent"),
    new: L("新增差异", "New difference"),
    unverified: L("无法复验", "Unverified"),
    unchanged: L("持续通过", "Still passing"),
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
    const prefix = c.status === "INCOMPLETE" ? L("证据不足 + ", "Incomplete + ") : "";
    if (codes.includes("ABI")) return prefix + (c.first_diff === "model_input" ? L("输入约定违规", "Input rule violation") : L("接口约定违规", "Interface violation"));
    if (codes.includes("GEOMETRY")) return prefix + L("几何约定违规", "Geometry violation");
    if (codes.includes("SHAPE")) return prefix + (view.answer3 ? L("形状不符", "Shape mismatch") : L("超差（尺寸约定）", "Size violation"));
    if (codes.includes("NONFINITE")) return prefix + L("含非有限值", "Nonfinite values");
    if (codes.includes("RANGE")) return prefix + L("值域违规", "Range violation");
    return prefix + L("数值超差", "Over tolerance");
  };
  const statusLabel = (s) => {
    if (!quick && s === "DIFF") return L("未通过", "Failed");
    if (!quick && s === "persistent") return L("样本仍未通过", "Sample still failing");
    return (s === "resolved" && !view.job ? L("快照", "Snapshot·") : "") + labels[s];
  };
  const badge = (s, big = false) =>
    dom("span", "tag " + s + (big ? " big" : ""), [symbols[s], statusLabel(s)].filter(Boolean).join(" "));
  const count = (n) => n.toLocaleString("en-US");
  const fmt = (n) => (n === 0 ? "0" : Number(n.toPrecision(6)).toString());
  const dims = (a) => (a ? a.join(" × ") : L("未采集", "Not captured"));
  const point = (a) => (a ? "(" + a.join(", ") + ")" : "—");
  const coordinate = (a) => "[" + a.join(", ") + "]";
  const modeLabel = (m) => (m === "input" ? L("仅查输入", "Input only") : L("完整诊断", "All stages"));
  let list;
  try {
    list = await readReports($("payload").textContent);
  } catch {
    invalidReport(L("无法解压报告。请确认 HTML 完整，并使用支持 DecompressionStream 的现代浏览器，或直接阅读配套的 JSON 文件。", "Cannot unpack the report. Use an intact copy in a browser with DecompressionStream or read the companion JSON."));
    return;
  }
  // @archive
  try {
    list.forEach(indexView);
  } catch {
    invalidReport(L("报告样本序号缺失、重复或明细不匹配。请从可信来源取回完整结果目录并核对原报告。", "Inconsistent sample details. Retrieve the original report and verify the full directory."));
    return;
  }
  const isDemo = list.length > 1;
  // @glance
  const titleOf = (v) => {
    const r = JSON.parse(v.raw);
    if (v.changes) return v.job ? L("构建复验", "Build recheck") : L("快照复验", "Snapshot recheck");
    if (r.mode === "input") return L("仅查输入", "Input only");
    if (r.status === "INCOMPLETE") return r.cases.some((c) => c.first_diff) ? L("缺项与超差", "Missing and over tolerance") : L("缺少证据", "Missing evidence");
    return L("完整诊断", "All stages");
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
  const rgbaName = (x) => ({"|u1": "uint8", "|i1": "int8", "<f2": "float16", "<f4": "float32"})[x] || L("未知", "Unknown");
  function policyLabel(r) {
    const p = inputRule(r);
    return [rgbaName(p.dtype), p.layout, p.channels, interval(p.value_range)].join(" · ");
  }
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
    if (!c.first_diff) return c.status === "PASS" ? L("在当前策略下通过", "Passed under this policy") : L("证据不足，无法完成检查", "Insufficient evidence to complete the check");
    const k = c.first_diff;
    const d = c.stages[k];
    const a = dimensions(d.ref_shape, k, "ref", c),
      b = dimensions(d.cand_shape, k, "cand", c);
    if (a && b && d.codes.includes("SHAPE") && !d.codes.includes("ABI")) {
      const changes = [L("宽度", "Width"), L("高度", "Height")]
        .map((v, i) => (a[i] !== b[i] ? v + L("相差 ", " differs by ") + Math.abs(a[i] - b[i]) + " px" : ""))
        .filter(Boolean);
      if (changes.length) return stageName[k] + L("，", " · ") + changes.join(L("，", ", "));
      return stageName[k] + L("，两端尺寸均不符合约定", " · Both sizes violate the stated rule");
    }
    return stageName[k] + " · " + caseLabel(c);
  }
  const originalOf = (c) => view.originals?.get(sampleOf(c));
  const reviewOf = (c) => view.reviewRows?.get(sampleOf(c));
  const originalReasons = {
    MISSING: L("缺少原件", "Missing original"),
    ALIAS: L("原件文件名或别名有歧义", "Ambiguous original filename or alias"),
    UNSAFE_PATH: L("原件路径不安全", "Unsafe original path"),
    IO: L("原件读取失败", "Original read failed"),
    LIMIT: L("原件超出读取限制", "Original exceeds the read limit"),
    INVALID_JPEG: L("原件无法按受支持的 RGB8 JPEG 解码", "Cannot decode a supported RGB8 JPEG"),
    JPEG_MISMATCH: L("JPEG 标签与套件声明不符", "JPEG metadata differs from the suite"),
    INVALID_PNG: L("原件无法按 RGB8 PNG 解码", "Cannot decode the original as RGB8 PNG"),
    SIZE_MISMATCH: L("原件尺寸与套件不符", "Dimensions differ from the suite"),
    HASH_MISMATCH: L("原件摘要与套件不符", "Original digest differs from the suite"),
    SOURCE_MISMATCH: L("原件与采集声明未能对应", "Original does not match the captured declarations"),
  };
  const liveScope = L("现场已按套件读取原件并核对采集绑定，未另做 --originals 目录核验。", "Live capture read originals against the suite and verified capture bindings. No separate --originals audit ran.");
  function sourceLine(c) {
    const original = originalOf(c);
    const jpeg = jpegNote(c, original);
    if (!original && view.live) return liveScope + jpeg;
    if (!original) return L("未核原件 · 只核对套件和两端声明，未读取原文件", "Original unchecked · Only the suite and declarations were checked.") + jpeg;
    const claims = {
      MATCH: L("相符", "Match"), MISMATCH: L("不符", "Mismatch"), UNCHECKED: L("未核", "Unchecked"), INVALID: L("无效", "Invalid"), NO_RECORD: L("缺记录", "Not recorded"),
    };
    const result = (b) => b == null ? L("未核", "Unchecked") : b ? L("相符", "Match") : L("不符", "Mismatch");
    return [
      original.reason ? originalReasons[original.reason] || original.reason : L("原件已核", "Original verified"),
      L("解码", "Decode ") + (original.decoded == null ? L("未核", "Unchecked") : original.decoded ? L("成功", "Success") : L("失败", "Failed")),
      L("尺寸", "Dimensions ") + result(original.size_match),
      L("套件摘要", "Suite digest ") + result(original.suite_match),
      L("参考声明", "Reference declaration ") + claims[original.ref_match],
      L("候选声明", "Candidate declaration ") + claims[original.cand_match],
    ].join(" · ") + jpeg;
  }
  function sampleLink(n, title) {
    const link = btn(title, () => {
      $("status").value = "";
      $("query").value = "#" + n;
      filter();
      $("brief").focus({ preventScroll: true });
      $("brief").scrollIntoView({ block: "start" });
    });
    link.setAttribute("aria-label", L("查看原报告样本 #", "Inspect original report sample #") + n);
    return link;
  }
  function reviewPanel(review, actions) {
    const source = review.originals;
    const scope = source.requested
      ? L("原件与两端声明 · 通过 ", "Originals and declarations · Passed ") + source.verified + " / " + review.summary.total +
        L(" · 未通过 ", " · Failed ") + source.failed + (source.extra ? L(" · 额外项 ", " · Extra ") + source.extra : "")
      : view.live ? L("双端现场采集 · 网页仅展示当时的记录", "Live capture · This page shows saved records only") : L("未核原件 · 仅核对套件与两端声明", "Original unchecked · Suite and declarations only");
    const heading = div("row", dom("strong", "", L("整批交接", "Batch handoff")), small(scope));
    const ticket = div("ticket");
    ticket.id = "ticket-text";
    // The archived ticket covers the comparison, not the enclosing pair.
    // Clarify the scope in the human view only. Never change review.json.
    const ticketText = EN
      ? [report.status + " / " + report.exit_code, scope, ...review.ticket_samples.map(n => {
          const c = report.cases[n - 1];
          return "#" + n + " " + c.status + " · Input " + c.final_input + " · " + nextCheck(c);
        }), "Read the complete directory to verify all cases and omissions."].join("\n")
      : view.live ? review.ticket.replace("未核原件。", liveScope) : review.ticket;
    const shown = new Set(review.ticket_samples);
    for (const part of ticketText.split(/(#[1-9]\d*)/g)) {
      const n = Number(part.slice(1));
      ticket.append(/^#[1-9]\d*$/.test(part) && shown.has(n) ? sampleLink(n, part) : part);
    }
    const main = div("review-main", heading, ticket);
    if (review.ticket_omitted) {
      const other = div("other-cases", small(L("说明外的异常", "Other affected cases")));
      // Preserve the formal order even if the projection has been permuted.
      const rows = report.cases.map((c) => view.reviewRows.get(sampleOf(c)))
        .filter((row) => row.status !== "PASS" && !shown.has(row.sample));
      for (const row of rows.slice(0, 3)) {
        const stage = stageName[row.first_diff] || labels[row.status];
        const detail = row.explain?.padding.status === "CONTENT_DIFF" ? L(" · 内容区仍有差异", " · Content differences remain") : "";
        other.append(sampleLink(row.sample, "#" + row.sample + " " + stage + detail));
      }
      if (rows.length > 3) other.append(small(L("其余 ", "See ") + (rows.length - 3) + L(" 例见全表", " more in the full table")));
      main.append(other);
    }
    const feedback = small("");
    feedback.setAttribute("role", "status");
    const copy = btn(L("复制交接说明", "Copy handoff"), async () => {
      try {
        await navigator.clipboard.writeText(ticketText);
        feedback.textContent = L("已复制整批说明", "Batch note copied");
      } catch {
        previewCopy(L("整批交接说明", "Batch handoff note"), L("剪贴板不可用，已全选。请手动复制。", "Clipboard unavailable. Copy the selected text manually."), ticketText);
        field.focus();
        field.select();
      }
    });
    copy.id = "copy-ticket";
    const download = btn(L("下载全表 JSON", "Download table JSON"), () => downloadJson("review.json", view.review_raw));
    download.id = "download-review";
    const tools = div("review-actions", copy, download);
    if (view.answer2) {
      const answer = view.answer3 || view.answer2;
      const note = btn(L("复制整批结论", "Copy batch findings"), () => {
        const changes = answer.changes
          ? Object.entries(answer.changes).map(([key, n]) => statusLabel(key) + " " + n).join(" · ") + "\n"
          : "";
        const rows = answer.focus.items.filter(row => row.current.status !== "PASS" || row.change === "resolved");
        const details = rows.slice(0, 8).map(row => {
          const m = row.current.stages?.model_input?.numeric || row.current.model_input;
          const desc = ["#" + row.sample, row.change ? statusLabel(row.change) : "", row.current.status,
            ...(view.answer3 ? [
              L("首次数值超差 ", "First numeric breach ") + firstStage(row.current.first_numeric),
              L("首次规范冲突 ", "First rule conflict ") + firstStage(row.current.first_contract),
              L("输入原位数值 ", "Input values in place ") + relation(m), ...row.issues.map(issueText),
            ] : [L("首个确认差异 ", "First confirmed difference ") + (stageName[row.current.first_diff] || L("未确认", "Unconfirmed"))]), gapsIn(row),
            L("最终输入 ", "Final input ") + row.current.final_input];
          if (m.over_tolerance_elements != null)
            desc.push(L("非零 ", "Nonzero ") + known(m.nonzero_elements) + L("，超差 ", ", over tolerance  ") + m.over_tolerance_elements + L(" 个元素", " elements"));
          if (m.max_abs != null)
            desc.push(L("峰值 ", "Peak ") + m.max_abs + (m.max_at_xyc ? " " + coordinate(m.max_at_xyc) : ""));
          return desc.filter(Boolean).join(" · ");
        });
        if (rows.length > details.length) details.push(L("另有 ", "Plus ") + (rows.length - details.length) + L(" 例未展开。", " more cases."));
        const provenance = "review.json SHA-256  " + answer.review_sha256 + L("（请另向可信来源核对）", " · Check against an independent trusted source");
        previewCopy(L("整批结论", "Batch findings"), L("列出本次异常和已核验恢复项，最多展开 8 例。", "Exceptions and verified recoveries, up to eight cases."), [
          ticketText, view.answer3 && scopeLimit(), skippedLine(), historyLabel[answer.checks.history],
          changes + details.join("\n"), provenance,
        ].filter(Boolean).join("\n"));
      });
      note.id = "copy-batch-note";
      note.setAttribute("aria-haspopup", "dialog");
      actions.append(note);
    }
    if (!view.job && report.status !== "INCOMPLETE") {
      const repeat = btn(L("复制复验命令", "Copy recheck command"), recheckCommand);
      repeat.id = "copy-command";
      repeat.setAttribute("aria-haspopup", "dialog");
      (actions || tools).append(repeat);
    }
    tools.append(feedback);
    const limits = dom(
      "details",
      "",
      dom("summary", "", L("离线交接需要带什么？", "What should I take offline?")),
      div("small", L("只看结论可携带单个 HTML。核对材料请带完整结果目录和独立取得的可信摘要，复验另需旧报告。", "A single HTML file is enough to view the result. To verify it, keep the complete directory and an independent trusted digest. For a recheck, also keep the previous report.")),
      div("small", L("重算还需原套件、策略和双端快照。核过原件的批次另需原始文件。网页不会重新核实材料或当前构建。", "Recomputing requires the original suite, policy and both snapshots. Keep the source files if originals were verified. This page does not revalidate files or builds.")),
      div("small", L("请按敏感资料保管整份目录。说明可省略异常明细，下载的 review.json 需与整套文件一起核对。", "Keep the directory private. The note can omit exceptions. Check review.json together with the other files.")),
    );
    if (records.length > 1) {
      const filters = div("row", limits);
      for (const [label, value] of [[L("只看异常", "Exceptions only"), "ANOMALY"], [L("查看全部", "Show all"), ""]]) {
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
        ? L("两份数组在当前容差内一致", "Arrays match within tolerance")
        : r.result.codes.includes("SHAPE")
          ? L("数组形状不同", "Array shapes differ")
          : r.result.codes.includes("ABI")
            ? L("类型或布局不同", "Data type or layout differs")
            : r.result.codes.includes("NONFINITE")
              ? L("数组中存在非有限值", "Nonfinite array values")
              : L("两份数组的数值超差", "Values exceed tolerance")
      : r.errors.length
        ? view.review?.originals.extra ? L("原件目录有额外项", "Extra files in originals") : L("样本集合与套件不一致", "Sample set differs from the suite")
        : r.status === "INCOMPLETE"
          ? L("证据不足", "Incomplete") + (records.some((c) => c.first_diff) ? L("，仍有已确认的差异", " · Confirmed differences remain") : "")
          : view.changes && r.status === "PASS"
            ? view.job
              ? L("构建复验通过，当前样本均符合策略", "Build recheck passed for these samples")
              : L("快照复验通过，未核验本次构建", "Snapshots passed. Current build unverified")
            : r.status === "PASS"
              ? r.mode === "input"
                ? L("最终输入在容差内一致", "Input matches within tolerance")
                : L("全部已检查阶段通过", "All checked stages passed")
              : single
                ? describeDifference(c)
                : L("发现 ", "Found ") + view.agent.summary.confirmed_diff + L(" 个已确认差异的样本", " samples with confirmed differences");
    const answer = view.answer3 || view.answer2;
    const priority = answer && view.review.action.sample;
    if (priority && r.status === "INCOMPLETE" && !r.errors.length)
      title = L("暂缓交付，先核对第 ", "Hold delivery. Check sample # ") + priority + L(" 例", "");
    const scope = quick
      ? L("快速检查  /  NPY 数组", "Quick check  /  NPY arrays")
      : (r.scope === "synthetic" ? L("合成示例", "Synthetic example") : view.live ? L("双端现场采集", "Live capture on both sides") : L("实测采集", "Captured records")) +
        "  /  " +
        modeLabel(r.mode) +
        (view.changes && !answer ? L("  /  历史复验", "  /  History") : "");
    const main = div(
      "",
      div(
        "kicker",
        scope + (view.answer3 ? L("   ·   执行 ", "   ·   Operation ") + answer.operation_status + L("   ·   判定 ", "   ·   Verdict ") + answer.status : "") +
          "   ·   EXIT " + r.exit_code + (!quick && r.exit_code ? L("   ·   本批暂不放行", "   ·   Hold this batch") : ""),
      ),
      div("row", dom("h1", "", title), badge(r.status, true)),
    );
    const top = div("topline", main);
    if (answer) main.prepend(dom("strong", "decision " + r.status, answer.decision));
    if (quick) {
      const m = view.agent.metrics;
      const totals = div("totals arrays");
      for (const [name, value] of [
        [L("超差像素", "Pixels over tolerance"), m?.different_pixels],
        [L("超差标量", "Scalars over tolerance"), m?.different_elements],
      ]) {
        totals.append(div("total " + r.status, dom("span", "count", m ? count(value) : L("未知", "Unknown")), name));
      }
      top.append(totals);
    } else {
      const summary = view.agent.summary;
      const totals = div("totals");
      for (const [status, label, n] of [
        ["", L("总计", "Total"), summary.total],
        ["INCOMPLETE", L("证据不足", "Incomplete"), summary.incomplete],
        ["DIFF", L("已确认差异", "Confirmed"), summary.confirmed_diff],
        ["INPUT_DIFF", L("输入违规", "Input violations"), summary.input_diff],
        ["PASS", L("通过", "Pass"), summary.passed],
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
          L("参考  ", "Reference  ") + rgbaName(r.ref_dtype) + " · " + r.ref_layout,
          L("候选  ", "Candidate  ") + rgbaName(r.cand_dtype) + " · " + r.cand_layout,
          L("未核验原件、色序和语义值域", "Source, color order and semantic range unchecked"),
        ]
      : [
          L("参考  ", "Reference  ") + r.ref_id + " · " + r.ref_producer.name + " " + r.ref_producer.version,
          L("候选  ", "Candidate  ") + r.cand_id + " · " + r.cand_producer.name + " " + r.cand_producer.version,
          r.policy.policy_id + " · " + dims(policy.target_wh),
        ];
    for (const text of parts) meta.append(dom("span", "", text));
    meta.append(
      mono(
        "atol " +
          policy.atol +
          "  ·  rtol " +
          policy.rtol +
          (quick && r.ref_dtype === "|u1" && r.cand_dtype === "|u1" ? L("  ·  uint8 精确比较", "  ·  Exact uint8 comparison") : ""),
      ),
    );
    if (!quick && r.policy.schema === 2)
      meta.append(mono("policy/2 · " + policyLabel(r)));
    if (view.job) meta.append(mono(L("本次构建 · ", "Current build · ") + view.job.revision.slice(0, 12) + " · " + view.job.job_id));
    else if (!quick && r.scope === "captured") meta.append(dom("span", "", view.live ?
      L("现场记录 · 未验证本次构建", "Live capture · Build unverified") : L("仅核对快照 · 未验证本次构建", "Snapshots only · Build unverified")));
    if (!quick && answer) meta.append(dom("span", "", L("未核同一端各阶段间的内容连续性", "Within-side continuity unchecked")));
    const glance = dom("section", "glance");
    glance.id = "glance";
    glance.setAttribute("aria-label", L("当前模型输入速览", "Selected input overview"));
    glance.setAttribute("aria-live", "polite");
    box.replaceChildren(top, glance);
    $("transfer").hidden = !answer;
    $("transfer").replaceChildren();
    box.classList.toggle("batch-view", !!answer);
    if (answer) {
      const action = div("action-line");
      const gap = priority && gapsIn((view.stageRows || view.answers).get(priority));
      if (gap)
        action.append(dom("strong", "", L("缺证 ", "Missing evidence ")), sampleLink(priority, "#" + priority), " ", gap, L("。", ". "));
      action.append(EN ? nextCheck(priority ? r.cases[priority - 1] : c) : priority ? view.review.action.next_step : answer.next_step);
      const skipped = skippedLine();
      if (skipped) action.append(div("skipped-line", skipped));
      const boundary = small(scopeLimit());
      boundary.className = "scope-limit";
      const actions = div("row");
      const transfer = reviewPanel(view.review, actions);
      box.append(div("batch-action", div("", action, boundary), actions));
      if (!view.answer3)
        box.append(div("hint legacy-note", L("当前页面仅附 answer/2。缺失的阶段与问题变化未知，请用原始记录重算。", "Only answer/2 is attached. Recompute the originals to inspect missing stages or issue changes.")));
      $("transfer").append(transfer);
      const provenance = dom("details", "batch-scope", dom("summary", "", L("记录来源、策略与容差", "Sources, policy and tolerances")), meta);
      box.append(provenance);
      $("brief").append(document.querySelector(".handoff"));
    } else {
      if (!quick) {
        const limit = view.job
          ? L("生成时已关联构建。同端连续性、跨阶段传播、模型效果均未核。网页不能放行新构建。", "Linked to a build at generation. Continuity, propagation and model effects were not checked. Revalidate any new build separately.")
          : scopeLimit();
        box.append(dom("small", "scope-limit", limit));
        if (view.changes)
          box.append(div("hint legacy-note", L("此页仅有样本级变化。逐项变化未知，请用原始记录重算。", "Sample-level changes only. Recompute the originals for individual issue histories.")));
      }
      if (view.review) box.append(reviewPanel(view.review));
      box.append(meta);
      $("brief").querySelector(".identity").append(document.querySelector(".handoff"));
    }
    const overlap = view.agent.summary?.incomplete_with_diff;
    if (overlap)
      box.append(
        div("overlap", overlap + L(" 个样本同时缺证且有已确认差异。输入违规计入已确认差异，各项可能重叠。", " samples lack evidence and have confirmed differences. Counts overlap. Input violations count as confirmed.")),
      );
    if (!quick && r.errors.length)
      box.append(div("warning", r.errors.join(" · ") +
        (view.review?.originals.extra
          ? L("  请核对原件目录额外项及两端记录。即使单例均通过，整批也不能放行。", "  Check extra original files and both records. A passing sample cannot clear the batch.")
          : L("  请核对双方 ID 和样本数量。以下仅列出套件内样本。", "  Check IDs and counts on both sides. Only suite members are listed."))));
    if (!quick) box.append(batchAudit(view.agent));
    const focusNumber = view.preview.focus && report.cases?.findIndex(c => c.id === view.preview.focus) + 1;
    if (view.preview.local)
      box.append(
        div(
          "warning",
          L("本地预览已开启，HTML 可能包含原始数据，请勿直接分享。", "Raw local data may be embedded. Keep this HTML private. ") +
            (focusNumber > 0 ? L("仅预览样本 #", "Preview limited to sample #") + focusNumber + L("。", ". ") : "") +
            (view.preview.omitted
              ? L("完整预览预算 ", "Full preview budget ") +
                view.preview.budget / 1048576 +
                L(" MiB，优先显示异常输入。另有 ", " MiB. Affected inputs take priority. A further ") +
                view.preview.omitted +
                L(" 处未嵌入整图。", " full previews were omitted.")
              : ""),
        ),
      );
    if (!quick && view.explain)
      box.append(div("hint", answer ? L("仅供本地核查 · 试算与明细可能包含实测边带色值。", "Local only · Trials and details may contain measured border colors.") :
        L("仅限本地核查。即使未嵌入整图，试算和详细交接 JSON 也可能含敏感的实测边带色值。", "Keep local. Trials and detailed handoff JSON can contain measured border colors even without full images.")));
    $("privacy").textContent = view.preview.local ? L("含本地像素", "Contains local pixels") : L("离线 · 未嵌整图", "Offline · No full images");
    $("privacy").className = view.preview.local ? "local" : "";
    $("version").textContent = "v" + r.engine_version;
    $("browser").hidden = single;
    const history = $("history");
    history.hidden = !view.changes;
    history.replaceChildren();
    $("status").querySelectorAll("[data-change]").forEach(el => el.remove());
    if (view.changes) {
      const summary = div("row", dom("strong", "", view.job ? L("构建复验", "Build recheck") : L("快照复验", "Snapshot recheck")));
      if (view.answer2)
        summary.append(mono(view.answer2.checks.history === "RECOMPUTED" ? L("旧候选重算", "Old candidate recomputed") : L("仅旧报告，旧声明未知", "Prior report only, old declarations unknown")));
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
      const settings = div("small", L("候选配置变化  ", "Changed candidate settings  "), mono(view.changes.environment_changes.join("  ·  ") || L("无变化", "No change")));
      const hashes = dom("details", "digests", dom("summary", "", L("复验关联 · SHA-256", "Linked recheck · SHA-256")));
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
      return L("输入不可数值比较 · ", "Input values unavailable · ") + coverageText[stage.coverage];
    return L("输入超差 ", "Input over tolerance ") + count(pixels) + L(" 像素 · ", " pixels · ") +
      count(stage.over_tolerance_elements) + L(" 标量", " scalars");
  }
  function patternShape(group) {
    const size = shape => shape?.join("×") || L("未知", "Unknown");
    return keyOrder.filter(k => "ref_shape" in group.stages[k]).map(k => {
      const s = group.stages[k];
      return k + L(" SHAPE · 参考 ", " SHAPE · Reference ") + size(s.ref_shape) + L("，候选 ", ", candidate ") + size(s.cand_shape);
    }).join("；");
  }
  function patternNote(group) {
    const answer = view.answer3, n = group.representative, m = group.stages.model_input;
    const summary = answer.summary, old = answer.previous_sha256;
    const position = m.first_over_xyc ? coordinate(m.first_over_xyc) : L("未记录", "Unrecorded");
    const issues = group.gaps.length ? L("缺证  ", "Missing  ") + gapsIn(group) : "";
    const gaps = group.gaps
      .filter(g => keyOrder.includes(g.stage) && ["ref", "cand"].includes(g.side))
      .map(g => "/stages/" + g.stage + "/" + g.side);
    const pointer = "/cases/" + (n - 1) + "/stages/model_input" +
      (m.over_tolerance_pixels == null ? "/status" : "/metrics/different_pixels");
    return [
      answer.decision + "  ·  " + answer.status + "  ·  " + modeLabel(answer.mode),
      L("全批 ", "Batch ") + summary.total + L(" 例，通过 ", " samples, passed ") + summary.passed + L("，缺证 ", ", incomplete ") + summary.incomplete +
        L("，确认差异 ", ", confirmed ") + summary.confirmed_diff + L("，交集 ", ", overlap ") + summary.incomplete_with_diff + L("。", ". "),
      report.errors.length && L("批次阻断  ", "Batch blocked  ") + report.errors.join(L("、", ", ")) + "  ·  report.json /errors",
      L("同组 ", "Group of ") + group.count + L(" 例，代表 #", " cases, example #") + n + "  ·  " + group.status + "  ·  " + patternMetric(group),
      patternShape(group),
      patternShape(group) && L("物理形状  report.json /cases/", "Physical shapes  report.json /cases/") + (n - 1) + L("/stages 各阶段的 ref_shape 与 cand_shape", "/stages ref_shape and cand_shape for each stage"),
      issues, L("输入首超差  ", "First input over tolerance  ") + position + L("（零基 [x,y,c]）", " (zero-based [x,y,c])"),
      L("仅表示所核观测相同，不能推出相同分布或根因。", "Shared observations do not establish identical distributions or a common root cause."), scopeLimit(), historyLabel[answer.checks.history],
      "report.json  " + pointer, "SHA-256  " + answer.report_sha256,
      L("evidence.json  按 sample=", "evidence.json  sample=") + n + L(" 查 /current/model_input/first_over_xyc", " see /current/model_input/first_over_xyc"),
      "SHA-256  " + answer.evidence_sha256,
      L("attachments.json  按 sample=", "attachments.json  sample=") + n + L(" 查 ", " see ") + (gaps.join(L("、", ", ")) || "/stages"),
      "SHA-256  " + view.agent.attachments_sha256,
      old && "previous.json  SHA-256  " + old,
      old && L("changes.json  按 report.json /cases/", "changes.json  by report.json /cases/") + (n - 1) + L("/id 匹配，查 /change", "/id, see /change"),
      old && "SHA-256  " + view.agent.changes_sha256,
      "review.json  SHA-256  " + answer.review_sha256,
      L("从结果目录用可信同版程序查证。索引摘要请向独立来源核实。", "Verify the output directory with a trusted matching version. Check the index digest independently."),
      "pixelaudit inspect . --json=2 --sample " + n + " --expect " + answer.review_sha256 +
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
    const reveal = btn(L("显示本地 ID", "Show local IDs"), () => {
      const visible = !view.showIds;
      const id = selected?.id;
      view.showIds = visible;
      reveal.textContent = visible ? L("隐藏本地 ID", "Hide local IDs") : L("显示本地 ID", "Show local IDs");
      reveal.setAttribute("aria-pressed", String(visible));
      filter(id, active);
    });
    reveal.setAttribute("aria-pressed", "false");
    if (records.length === 1) {
      host.append(div("pattern-single", small(L("默认隐藏样本 ID，原始文件仍含敏感资料。", "IDs are hidden by default. Raw files still contain sensitive details.")), reveal));
      return;
    }
    const title = dom("h2", "", L("批次分组", "Batch groups"), small(view.groups.length + L(" 组  /  ", " groups  /  ") + records.length + L(" 例", "")));
    host.append(div("pattern-top", title, reveal),
      dom("p", "pattern-limit", L("每例只入一组。组内观测相同，不能据此推断分布或根因相同。", "Each sample is in one group. Matching observations cannot establish a common distribution or cause.")),
      area, pages);
    let start = 0;
    const back = btn(L("上一页", "Previous page"), () => fill(start - 4));
    const next = btn(L("下一页", "Next page"), () => fill(start + 4));
    pages.hidden = view.groups.length <= 4;
    pages.append(label, back, next);
    function fill(at) {
      const list = view.groups;
      start = at;
      area.replaceChildren();
      for (const g of list.slice(at, at + 4)) {
        const n = g.representative, m = g.stages.model_input;
        const heading = div("pattern-lead", badge(g.status), dom("strong", "", count(g.count) + L(" 例", "")));
        const summary = dom("strong", "pattern-stat", patternMetric(g));
        const reason = g.gaps.length ? gapsIn(g) :
          g.first_diff ? L("首差在", "First conflict at ") + stageName[g.first_diff] : L("本组未确认差异", "No confirmed difference in this group");
        const first = m.first_over_xyc ? L(" · 输入首超差 ", " · First input breach ") + coordinate(m.first_over_xyc) : "";
        const proof = div("pattern-facts", summary, small(reason + first));
        const shape = patternShape(g);
        if (shape) proof.append(small(shape));
        const viewMember = sampleLink(n, L("查看 #", "View #") + n);
        const copy = btn(L("复制依据", "Copy evidence"), () => previewCopy(
          L("分组依据", "Group evidence"), L("先看全批结论，再核对代表样本。坐标从零开始。", "Read the batch verdict before reviewing this example. Coordinates are zero-based."), patternNote(g),
        ));
        copy.setAttribute("aria-haspopup", "dialog");
        copy.setAttribute("aria-label", L("复制代表 #", "Copy group evidence for #") + n + L(" 的分组依据", ""));
        const row = div("pattern-row", heading, proof, div("pattern-actions", viewMember, copy));
        row.dataset.representative = n;
        if (g.count > 1) {
          const menu = dom("details", "pattern-members", dom("summary", "", L("组内序号", "Group members")));
          const picker = dom("select");
          picker.setAttribute("aria-label", L("选择组内原报告序号", "Choose original report number"));
          menu.ontoggle = () => {
            if (!menu.open || picker.options.length) return;
            for (const [left, right] of g.members)
              for (let i = left; i <= right; ++i) picker.add(new Option("#" + i, String(i)));
          };
          const jump = btn(L("查看所选", "View selected"), () => {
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
      label.textContent = L("显示第 ", "Showing ") + (start + 1) + "–" + Math.min(start + 4, list.length) + L(" 组，共 ", " of ") + list.length + L(" 组", " groups");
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
    const priority = view.review?.action.sample ?? (report.status === "PASS" && !quick && report.cases.length ? 1 : null);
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
    $("glance").hidden = !filtered.length;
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
        ? [dom("strong", "", L("检查范围", "Scope")), EN ? arrayBoundary : view.agent.scope_note]
        : [small(L("样本 #", "Sample #") + sample), ...(view.showIds ? [mono(c.id)] : []), badge(c.status)]),
    );
    const change = changeFor(c);
    const prior = view.answers?.get(sample)?.previous?.status ||
      (change === "resolved" || change === "persistent" ? "DIFF" : change === "unverified" ? null : "PASS");
    $("casechange").replaceChildren(
      ...(change ? [small((prior || L("历史", "History")) + " → " + c.status), badge(change)] : []),
    );
    const source = $("source-check");
    source.hidden = !view.review;
    if (view.review) {
      source.textContent = sourceLine(c);
      source.className = originalOf(c)?.reason ? "source-failed" : "";
    }
    const typed = document.getElementById("typed-evidence");
    typed.replaceChildren(...typedEvidence(c));
    typed.hidden = typed.childElementCount === 0;
    updateGlance(c, sample);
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
            (key === stageRow(c).current.first_numeric ? L(" · 首次数值超差", " · First numeric breach") : "") +
            (key === stageRow(c).current.first_contract ? L(" · 首次规范冲突", " · First rule conflict") : "") :
            key === c.first_diff ? L("  ·  首差", "  ·  First conflict") : "")),
        );
        $("steps").append(b);
      });
    inspect(
      keys().includes(stage) ? stage : $("status").value === "INPUT_DIFF" ? "model_input" : initialStage(c),
    );
  }
  const issueLabels = {
    MISSING: L("缺少证据", "Missing evidence"),
    SOURCE_MISMATCH: L("原件不符", "Source mismatch"),
    ORIGINAL_INVALID: L("原件核验失败", "Original verification failed"),
    CASE_SET: L("样本缺失", "Missing sample"),
    VALUE: L("数值超差", "Over tolerance"),
    ABI: L("接口约定违规", "Interface violation"),
    SHAPE: L("形状不符", "Shape mismatch"),
    RANGE: L("超出值域", "Out of range"),
    NONFINITE: L("含非有限值", "Nonfinite values"),
    GEOMETRY: L("几何约定违规", "Geometry violation"),
    GEOMETRY_INVALID: L("几何记录冲突", "Conflicting geometry"),
    HASH: L("摘要不符", "Digest mismatch"),
    SCHEMA: L("格式无效", "Invalid format"),
    IO: L("读取失败", "Read failed"),
    LIMIT: L("超限", "Limit exceeded"),
    UNSAFE_PATH: L("路径无效", "Invalid path"),
    NOT_DECLARED: L("未声明", "Undeclared"),
    QUANTIZATION_MISSING: L("缺量化参数", "Missing quantization parameters"),
    GEOMETRY_MISSING: L("缺实测几何", "No measured geometry"),
    NOT_RECORDED: L("未记录", "Unrecorded"),
    NOT_CHECKED: L("未核", "Unchecked"),
    EVIDENCE_GAP: L("缺证", "Missing evidence"),
    SHAPE_MISMATCH: L("形状不同", "Different shapes"),
    PHYSICAL_ABI_MISMATCH: L("物理布局或类型不符", "Different physical layouts or types"),
    REPORT_ONLY: L("旧报告未记录声明", "Declarations absent from prior report"),
    NOT_COMPARABLE: L("不可比", "Incomparable"),
    SKIPPED: L("跳过", "Skipped"),
    NO_RECORD: L("缺少记录", "Missing record"),
    NO_AUDIT: L("缺少核验结果", "No audit result"),
  };
  const sides = { ref: L("参考", "Reference"), cand: L("候选", "Candidate"), pair: L("两端", "Both") };
  const reason = (code) => issueLabels[code] || code;
  const historyLabel = {
    RECOMPUTED: L("生成时已重算旧候选。两轮均读取了记录，声明不证明运行时做过相应转换。", "Prior candidate recomputed at generation. Both records were read. Declarations cannot prove that a transform ran."),
    REPORT_ONLY: L("仅引用同版旧报告。旧通道、布局、类型与非零数未知，无法从接口违规码还原具体字段。", "Same-version prior report only. Old channels, layout, type and nonzero counts are unknown. An ABI code cannot identify which field was responsible."),
    NONE: L("本次比较没有历史基线。", "This comparison has no prior baseline."),
  };
  const fields = { channels: L("通道", "Channels"), layout: L("布局", "Layout"), dtype: L("类型", "Type"), shape: L("形状", "Shape") };
  const known = (v) =>
    Array.isArray(v) ? coordinate(v) :
      v == null || v === "UNKNOWN" ? L("未知", "Unknown") : v === "NOT_DECLARED" ? L("未声明", "Undeclared") : String(v);
  const gapsIn = (row) =>
    row.gaps.map(g => (sides[g.side] || g.side) + " " + g.stage + " · " + reason(g.reason)).join(L("，", ", "));
  const scopeLimit = () =>
    (report.scope === "synthetic" ? L("合成记录，仅限演示", "Synthetic data for demonstration only") : view.live ? L("生成时现场采集", "Captured at generation") : L("生成时核对记录", "Records checked at generation")) +
    L("。同端连续性、跨阶段传播、模型效果均未核。网页未重读实物，未验证部署构建。", ". Continuity, propagation and model effects unchecked. This page does not re-read files or verify a deployed build.");
  function skippedLine() {
    const a = view.answer3;
    if (!a) return "";
    return keyOrder.filter(k => a.skipped[k] > 0).map(k =>
      stageName[k] + " " + k + L(" · 整批可比 ", " · Batch comparable ") + a.comparable[k] + L(" · 跳过 ", " · Skipped ") + a.skipped[k]).join(L("，", ", "));
  }
  const coverageText = {
    REQUIRED_CHECKED: L("必需已核", "Required, checked"), REQUIRED_MISSING: L("必需缺失", "Required, missing"), OPTIONAL_CHECKED: L("可选已核", "Optional, checked"),
    OPTIONAL_MISSING: L("可选缺失", "Optional, missing"), OPTIONAL_SKIPPED: L("可选跳过", "Optional, skipped"), OUT_OF_SCOPE: L("范围外", "Out of scope"),
  };
  const semanticsText = { COMPARABLE: L("语义可比", "Semantics comparable"), NOT_COMPARABLE: L("语义不可比", "Semantics incomparable"), UNKNOWN: L("语义未知", "Semantics unknown") };
  const ruleText = { COMPLIANT: L("符合", "Compliant"), CONFLICT: L("冲突", "Conflict"), UNKNOWN: L("未知", "Unknown"), NOT_APPLICABLE: L("不适用", "Not applicable") };
  const changeText = {
    OBSERVED: L("本次观察到", "Observed"), NEW: L("新出现", "New"), PERSISTENT: L("仍观察到", "Still observed"),
    NO_LONGER_OBSERVED: L("未再观察到", "No longer observed"), UNVERIFIED: L("不可核验", "Unverified"),
  };
  const firstStage = k => stageName[k] || L("未观察到", "Not observed");
  const relation = m => ({
    EQUAL: L("逐值相等", "Exactly equal"), WITHIN_TOLERANCE: L("非零但在容差内", "Different, within tolerance"), OVER_TOLERANCE: L("超差", "Over tolerance"),
    UNAVAILABLE: L("不可计算", "Unavailable") + (m.reason ? " · " + reason(m.reason) : ""),
  })[m.relation];
  const issueName = i => [stageName[i.stage], sides[i.side], i.code,
    i.field === "quantization" ? L("量化参数", "Quantization") : i.field ? fields[i.field] : reason(i.code)].join(" · ");
  const issueText = i => issueName(i) + " · " + changeText[i.change];
  const issueLimit = L("同码不证明根因相同，旧项未再观察到不证明修复有效。", "The same code cannot prove a common cause. A missing prior issue alone cannot demonstrate a fix.");
  const sideRule = (stage, side) => {
    const r = stage.rules[side], codes = stage[side + "_codes"];
    return [ruleText[r.status], ...codes, r.reason && reason(r.reason)].filter(Boolean).join(" · ");
  };
  function metricText(m, key) {
    if (m[key] != null) return known(m[key]);
    if (key === "nonzero_elements" && m.nonzero_reason) return L("未知 · ", "Unknown · ") + reason(m.nonzero_reason);
    if (key === "first_over_xyc" && m.first_over_reason) return L("未知 · ", "Unknown · ") + reason(m.first_over_reason);
    if (m.nonzero_reason === "NOT_RECORDED" && key === "first_over_xyc") return L("未记录", "Unrecorded");
    if (m.max_abs != null && key.endsWith("_xyc")) return "—";
    return L("未知", "Unknown");
  }
  function evidenceRows(row, contracts) {
    const rows = [];
    const pair = (name, read) => rows.push([name, ...(row.previous ? [read(row.previous)] : []), read(row.current)]);
    const input = r => view.answer3 ? r.stages.model_input.numeric : r.model_input;
    pair(L("样本判定", "Sample verdict"), r => r.status);
    if (view.answer3) {
      pair(L("首次数值超差", "First numeric breach"), r => firstStage(r.first_numeric));
      pair(L("首次规范冲突", "First rule conflict"), r => firstStage(r.first_contract));
    } else pair(L("最早确认差异", "First confirmed difference"), r => stageName[r.first_diff] || (r.status === "PASS" ? L("未见差异", "None seen") : L("未确认", "Unconfirmed")));
    pair(L("最终输入", "Final input"), r => r.final_input);
    if (view.answer3) {
      pair(L("输入原位数值", "Raw input comparison"), r => relation(input(r)) + " · " + semanticsText[r.stages.model_input.semantics]);
      for (const side of ["ref", "cand"]) {
        pair(L("输入规范 · ", "Input rules · ") + sides[side], r => sideRule(r.stages.model_input, side));
        if (row.current.stages.model_input.quantization || row.previous?.stages.model_input.quantization)
          pair(L("量化参数 · ", "Quantization · ") + sides[side], r => {
            const q = r.stages.model_input.quantization;
            return q ? q[side + "_status"] + " · " + scaleLabel(q[side]) : L("未记录", "Unrecorded");
          });
      }
    }
    for (const d of contracts) {
      const caption = stageName[d.stage] + " · " + sides[d.side] + (fields[d.field] || d.field);
      const source = d.field !== "shape" ? L("约定", "Rule") :
        { decoded: L("套件", "Suite"), resized: L("本次端侧自报", "Self-reported this run "), letterbox: L("策略", "Policy"), model_input: L("策略", "Policy") }[d.stage];
      rows.push([caption + L("声明（", "Declared (") + source + " " + known(d.expected) + L("）", ")"),
        ...(row.previous ? [known(d.previous)] : []), known(d.current)]);
      if (d.field === "shape")
        rows.push([caption + L("实测", "Measured"), ...(row.previous ? [known(d.measured_previous)] : []), known(d.measured_current)]);
    }
    pair(L("输入非零 / 超差元素", "Nonzero / over tolerance"), r =>
      metricText(input(r), "nonzero_elements") + " / " + metricText(input(r), "over_tolerance_elements"));
    pair(L("输入超差像素", "Input pixels over tolerance"), r => metricText(input(r), "over_tolerance_pixels"));
    pair(L("首次超差位置", "First over tolerance"), r => metricText(input(r), "first_over_xyc"));
    pair(L("最大绝对差", "Max absolute error"), r => metricText(input(r), "max_abs"));
    pair(L("峰值位置", "Peak location"), r => metricText(input(r), "max_at_xyc"));
    return rows;
  }
  function selectedNote(row, rows) {
    const a = view.answer3 || view.answer2;
    const prefix = row.previous ? L("上次 → 本次", "Previous → Current") : L("本次", "Current");
    const lines = [
      L("PixelAudit · 整批 ", "PixelAudit · Batch ") + a.decision + " · " + a.status + L(" · 退出 ", " · Exit ") + a.exit_code,
      "#" + row.sample + (row.change ? " " + statusLabel(row.change) : "") + " · " + prefix,
      historyLabel[a.checks.history],
      ...rows.map(([label, ...numbers]) => label + "  " + numbers.join(" → ")),
    ];
    if (row.gaps.length) lines.push(L("本次缺证  ", "Evidence gaps  ") + gapsIn(row));
    if (view.answer3) {
      lines.push(...row.issues.map(issueText), ...stageLines(row.current));
      const skipped = skippedLine();
      if (skipped) lines.push(skipped);
      if (row.previous) lines.push(issueLimit);
    }
    lines.push(
      L("容差  atol=", "Tolerances  atol=") + a.atol + " · rtol=" + a.rtol + L("。坐标 [x,y,c] 从 0 起。", ". Zero-based [x,y,c]."),
      L("下一步  ", "Next  ") + sampleStep(row.sample),
      scopeLimit(),
      "report.json  /cases/" + (row.sample - 1) + L("  ·  evidence.json 与 attachments.json 按 sample=", "  ·  evidence.json and attachments.json at sample=") + row.sample + L(" 定位", ""),
      "review.json SHA-256  " + a.review_sha256 + L("（请另向可信来源核对）", " · Check against an independent trusted source"),
    );
    return lines.join("\n");
  }
  // Rebuild the list only when the filter changes. A single tab stop and
  // arrow navigation also work when the report contains 1,000 samples.
  function caseNavigator() {
    if (records.length < 2) return null;
    const heading = dom("h2", "", L("报告原序号", "Original report #"), small(L("↑ ↓ 切换", "↑ ↓ Navigate")));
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
    if (m.relation === "UNAVAILABLE") return L("数值指标未知", "Metrics unknown");
    const parts = [L("最大差 ", "Peak ") + known(m.max_abs) + (m.max_at_xyc ? " @ " + coordinate(m.max_at_xyc) : ""),
      L("非零 ", "Nonzero ") + metricText(m, "nonzero_elements"), L("超差 ", "Over ") + known(m.over_tolerance_elements) +
      L(" 元素 / ", " elements / ") + known(m.over_tolerance_pixels) + L(" 像素", " pixels")];
    if (m.first_over_xyc || m.first_over_reason) parts.push(L("首个超差 ", "First over ") + metricText(m, "first_over_xyc"));
    return parts.join(" · ");
  }
  function validArea(g) {
    if (!g?.valid_xyxy_exclusive) return L("未知", "Unknown");
    const [x, y, x2, y2] = g.valid_xyxy_exclusive;
    return "x [" + x + ", " + x2 + ")  y [" + y + ", " + y2 + ")";
  }
  function geometryLines(round) {
    const geo = round.geometry;
    if (geo.relation === "NOT_APPLICABLE") return [];
    const relation = { AGREE: L("一致", "Match"), CONFLICT: L("冲突", "Conflict"), UNKNOWN: L("未知", "Unknown") }[geo.relation];
    const target = round.stages.letterbox.rules.expected.wh;
    const lines = [L("策略目标 ", "Policy target ") + dims(target) + L(" px · 双侧几何", " px · Geometry") + relation];
    for (const side of ["ref", "cand"]) {
      const g = geo[side];
      const origin = g?.origin === "DERIVED" ? L("推导", "Derived") : g?.evidence === "synthetic" ? L("自报（合成）", "Self-reported (synthetic)") : L("自报", "Self-reported");
      lines.push(sides[side] + L("", " ") + (g ? origin + "  " + dims(g.resized_wh) + L(" · 左上右下 ", " · Left top right bottom ") +
        coordinate(g.pad_ltrb) + L(" · 有效区域 ", " · Valid area ") + validArea(g) : L("几何未知", "Geometry unknown")));
    }
    return lines;
  }
  function stageLines(round) {
    return [...keyOrder.map(k => {
      const s = round.stages[k];
      return [k, s.status, coverageText[s.coverage], relation(s.numeric), semanticsText[s.semantics],
        stageNumbers(s.numeric), L("参考 ", "Reference ") + sideRule(s, "ref"), L("候选 ", "Candidate ") + sideRule(s, "cand")].join(" · ");
    }), ...geometryLines(round)];
  }
  function stagePanel(round, previous = false) {
    const box = div("stage-panel");
    const a = previous ? view.answer3.baseline : view.answer3;
    const origin = previous ? "previous.json" : "report.json";
    box.append(div("stage-caption", dom("h3", "", previous ? L("上次阶段核对", "Previous stage checks") : L("本次阶段核对", "Current stage checks")),
      small(L("展开查看规范与声明 · ", "Rules and declarations · ") + origin)));
    for (const k of keyOrder) {
      const s = round.stages[k], m = s.numeric, expected = s.rules.expected;
      const headline = dom("summary", "",
        div("stage-info",
          div("", dom("strong", "", stageName[k]), small(coverageText[s.coverage])),
          div("", dom("strong", "relation " + m.relation, relation(m)), small(semanticsText[s.semantics])),
          div("stage-numbers", stageNumbers(m),
            ...(s.coverage === "OPTIONAL_SKIPPED" ? [small(L("整批可比 ", "Batch comparable ") + a.comparable[k] +
              L(" · 跳过 ", " · Skipped ") + a.skipped[k])] : []))));
      const detail = dom("details", "stage-record " + s.status, headline);
      detail.dataset.key = k;
      const source = { SUITE: L("套件原图", "Original in suite"), POLICY: L("策略目标", "Policy target"), NOT_APPLICABLE: L("无外部尺寸约定", "No external size rule") };
      const requirement = [rgbaName(expected.dtype), expected.layout, expected.channels,
        source[expected.wh_source] + (expected.wh ? " " + dims(expected.wh) : ""),
        expected.value_range && L("值域 ", "Range ") + coordinate(expected.value_range)].filter(Boolean);
      detail.append(div("rule-line", dom("strong", "", k + " · " + s.status + "  "), requirement.join(" · ")));
      for (const side of ["ref", "cand"]) {
        const r = s.rules[side], d = r.declared;
        const meta = d ? [rgbaName(d.dtype), d.layout, d.channels, coordinate(d.shape)].join(" · ") : L("未知", "Unknown");
        const ruleFields = {...fields, range: L("值域", "Range"), geometry: L("几何", "Geometry")};
        if (r.quantization) ruleFields.quantization = L("量化", "Quantization");
        const fieldsLine = Object.entries(ruleFields)
          .map(([field, label]) => dom("span", r[field], label + L("", " ") + ruleText[r[field]]));
        detail.append(div("rule-line", dom("strong", "", sides[side] + "  " + sideRule(s, side)),
          L(" · 声明 ", " · Declared ") + meta, div("rule-fields", ...fieldsLine)));
      }
      const sources = { SCAN: L("扫描", "Scan"), ZERO_MAXIMUM: L("由零峰值确定", "Derived from zero peak") };
      detail.append(small(L("整批 ", "Batch ") + k + L(" 可比 ", " comparable ") + a.comparable[k] + L(" · 跳过 ", " · Skipped ") + a.skipped[k] +
        (m.nonzero_source ? L(" · 非零数来源为", " · Nonzero count from ") + sources[m.nonzero_source] : "")));
      box.append(detail);
    }
    const lines = geometryLines(round);
    if (lines.length) box.append(div("valid-area", ...lines.map(line => div("", line)),
      small(L("几何依据端侧记录。有效区域以像素为单位，右、下边界不含在内。", "Geometry uses recorded values. Pixel bounds exclude the right and bottom edges."))));
    return box;
  }
  function issueList(row) {
    const box = div("issue-list", dom("h3", "", row.previous ? L("问题变化", "Issue history") : L("本次问题", "Current issues")));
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
    const header = [L("证据 · #", "Evidence · #") + n, ...(row.previous ? [L("上次", "Prior")] : []), L("本次", "Current")];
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
    if (row.gaps.length) content.prepend(div("case-gap", dom("strong", "", L("本次缺证  ", "Evidence gaps  ")), gapsIn(row)));
    content.append(small(L("坐标 [x, y, c] 从 0 起。非零包含容差内的变化，超差仅计严格越过阈值的元素。", "Zero-based [x, y, c]. Nonzero includes differences within tolerance. Only values strictly above threshold count as breaches.")));
    if (full) {
      content.append(stagePanel(full.current));
      if (full.previous) content.append(dom("details", "previous-stages",
        dom("summary", "", L("查看上次阶段与几何", "Previous stages and geometry")), stagePanel(full.previous, true)));
    }
    const fragment = dom("pre", "case-json", handoffJson(legacy));
    const notes = btn(L("结论", "Findings"), () => show(false)), json = btn(full ? "JSON /2" : "JSON", () => show(true));
    const copy = btn(L("复制本例结论", "Copy sample findings"), () => {
      if (content.hidden)
        previewCopy(L("样本 #", "Sample #") + n + L(" · answer/2 片段", " · answer/2 excerpt"), L("仅此样本。整批 ", "Selected sample only. Batch ") + a.status + L("，退出 ", ", exit ") + a.exit_code +
          L("。", ". ") + historyLabel[a.checks.history] + L(" 单例不能替代完整结论。", " A single sample cannot represent the batch."), fragment.textContent);
      else previewCopy(L("样本 #", "Sample #") + n + L(" · 判定与证据", " · Verdict and evidence"), L("保留整批判定与核验范围。", "Includes the batch verdict and scope."), selectedNote(row, rows));
    });
    copy.id = "copy-case";
    copy.setAttribute("aria-haspopup", "dialog");
    function show(machine) {
      content.hidden = machine;
      fragment.hidden = !machine;
      notes.setAttribute("aria-pressed", String(!machine));
      json.setAttribute("aria-pressed", String(machine));
      copy.textContent = machine ? L("复制本例 JSON 片段", "Copy sample JSON") : L("复制本例结论", "Copy sample findings");
    }
    show(false);
    const switcher = div("seg", notes, json);
    switcher.setAttribute("role", "group");
    switcher.setAttribute("aria-label", L("查看样本结论或原始字段", "Sample findings or raw fields"));
    const top = div("case-top", dom("h2", "", row.previous ? L("两轮对照", "Compare runs") : L("本次证据", "Current evidence")), switcher, copy);
    if (full) {
      const copyStages = btn(L("复制阶段 JSON /3", "Copy stage JSON /3"), () => previewCopy(
        L("样本 #", "Sample #") + n + L(" · answer/3 片段", " · answer/3 excerpt"), L("仅复制该样本的 focus.items 记录。整批 ", "Selected focus.items record only. Batch ") + a.decision +
        " · " + a.status + L(" · 退出 ", " · Exit ") + a.exit_code + L("。", ". ") + historyLabel[a.checks.history] +
        " " + scopeLimit(), handoffJson(full)));
      copyStages.id = "copy-case-v3";
      copyStages.setAttribute("aria-haspopup", "dialog");
      top.append(copyStages);
    }
    const sheet = div("case-sheet", top, content, fragment);
    sheet.append(div("case-source", historyLabel[a.checks.history],
      full?.previous ? L(" 只读验包须保留完整目录并核对可信摘要。未指定旧报告时只核本轮。", " For a read-only audit, keep all files and verify a trusted digest. Without a prior report only this run is checked.") : ""));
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
      L("已核 ", "Verified ") + count(a.verified) + L(" / 声明 ", " / declared ") + count(a.declared),
      L("失败 ", "Failed ") + count(a.failed),
      L("未核 ", "Unchecked ") + count(a.unchecked),
      L("未声明 ", "Undeclared ") + count(a.absent),
    ].join(" · ");
  // A label and its quantity must not wrap onto different lines.
  const units = (text) =>
    text.split(" · ").map((part, i) => dom("span", "audit-unit", (i ? " · " : "") + part));
  function batchAudit(a) {
    const audit = a.attachments,
      errors = issues(a.error_counts),
      heading = dom("summary", "", L("整批附件  ", "Batch attachments  "), ...units(coverageLine(audit)));
    if (errors) heading.append(dom("small", "", L("按样本计  ", "By sample  "), ...units(errors)));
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
    const head = dom("tr", "", ...[L("阶段", "Stage"), L("参考附件", "Reference files"), L("候选附件", "Candidate files")].map((t) => dom("th", "", t)));
    return dom(
      "details",
      "batch-audit",
      heading,
      dom("table", "", dom("thead", "", head), body),
      div(
        "small",
        L("已核表示附件摘要、类型和形状与声明一致。错源记录即使附件已核，也不跨端比较。未声明项可包含非必需阶段。", "Verified attachments match their declared digest, type and shape. Wrong-source records are excluded from pairwise checks. Optional stages can be undeclared."),
      ),
      div("small", L("附件核验 SHA-256  ", "Attachment check SHA-256  "), mono(a.attachments_sha256)),
    );
  }
  const reportDigests = (a) =>
    a.previous_sha256
      ? [
          [L("历史报告", "Prior report"), a.previous_sha256],
          [L("当前报告", "Current report"), a.current_sha256],
          [L("变化记录", "Change record"), a.changes_sha256],
        ]
      : [[L("报告", "Report"), a.report_sha256]];
  const numericLabel = {
    EQUAL: L("逐值相等", "Exactly equal"),
    WITHIN_TOLERANCE: L("有残差，在容差内", "Different, within tolerance"),
    DIFF: L("超差", "Over tolerance"),
    UNAVAILABLE: L("无可比数值", "No comparable values"),
    SKIP: L("未参与比较", "Skipped"),
  };
  function attachment(state) {
    const label = { VERIFIED: L("已核", "Verified"), FAILED: L("失败", "Failed"), UNCHECKED: L("未核", "Unchecked"), ABSENT: L("未声明", "Undeclared") }[state.state];
    return state.reason && state.reason !== "NOT_DECLARED"
      ? label + L("（", " (") + reason(state.reason) + L("）", ")")
      : label;
  }
  const attachmentsAt = (check) => L("参考", "Reference ") + attachment(check.ref) + L(" · 候选", " · Candidate ") + attachment(check.cand);
  function contractIssues(c, k, check) {
    const items = [];
    for (const [side, name] of Object.entries(sides)) {
      for (const code of check.contract[side]) {
        if (code === "ABI" && side !== "pair") {
          const expected = k === "model_input" ? policyLabel(report) : "uint8 · HWC · BGR";
          const meta = check.declared?.[side];
          const actual = meta
            ? [rgbaName(meta.dtype), meta.layout, meta.channels].join(" · ")
            : describeDeclaration(c, k, side);
          const q = c.stages[k].quantization;
          if (q && ["MISMATCH", "UNEXPECTED"].includes(q[side + "_status"])) {
            items.push(name + L("端量化 ", " quantization ") + scaleLabel(q[side]) +
              L("，要求 ", ", expected ") + scaleLabel(q.expected));
            if (expected.startsWith(actual + " · ")) continue;
          }
          items.push(name + L("端声明 ", " declared ") + actual + L("，要求 ", ", expected ") + expected);
        } else items.push((side === "pair" ? name : name + L("端", " side")) + L("", " · ") + reason(code));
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
        const side = !d.ref_shape && !d.cand_shape ? L("两端", "Both") : !d.ref_shape ? L("参考", "Reference") : L("候选", "Candidate");
        items.push([stageName[k] + " · " + side + L("未采集，可选跳过", " · Not captured, optional stage skipped"), k]);
      }
      for (const [side, name] of Object.entries(sides)) {
        for (const code of check.evidence[side]) {
          if (code === "ORIGINAL_INVALID") {
            sampleProblems.add(originalReasons[originalOf(c)?.reason] || reason(code));
          } else if (code === "SOURCE_MISMATCH" || code === "CASE_SET") {
            const label = name + L("", " · ") + reason(code);
            sampleProblems.add(label);
          } else if (code === "MISSING" && side !== "pair") {
            if (check[side].state !== "VERIFIED") items.push([stageName[k] + " · " + name + L("缺件", " · Missing file"), k]);
            if (d.quantization?.[side + "_status"] === "MISSING")
              items.push([name + L("端缺量化参数", " missing quantization parameters"), k]);
            if (missingGeometry(c, k, side))
              items.push([name + L("缺实测几何，补边附件", " · No measured geometry. Padding attachment ") + attachment(check[side]), k]);
          } else items.push([stageName[k] + " · " + name + L("", " · ") + reason(code), k]);
        }
      }
    }
    if (sampleProblems.size) {
      const remaining = keyOrder.filter((stage) => !items.some(([, key]) => key === stage));
      items.unshift([[...sampleProblems].join(L("、", ", ")) + L("，禁止作差", ", excluded from subtraction"), remaining]);
    }
    const skipped = keyOrder.find((k) => c.stages[k].status === "SKIP");
    if (report.mode === "input")
      items.push([skipped ? L("仅查输入，上游数值按策略跳过", "Input only. Upstream values skipped by policy") : L("仅查输入，未核验上游结果", "Input only. Upstream results unchecked"), skipped]);
    return items.length ? items : [[L("当前范围内无缺项", "Nothing missing in scope")]];
  }
  function facts(c) {
    const a = view.agent;
    if (quick) {
      if (!a.comparable)
        return [
          [L("逐项比较", "Elementwise comparison"), [[L("不可比 · ", "Incomparable · ") + a.codes.join(" / "), "model_input"]]],
          [L("差异位置", "Difference location"), [[L("无可用坐标", "Coordinates unavailable")]]],
        ];
      return [
        [L("首次超差 [x, y, c]", "First breach [x, y, c]"), [[a.first_at_xyc ? coordinate(a.first_at_xyc) : L("未见超差", "No breach"), "model_input"]]],
        [
          L("最大绝对误差", "Max absolute error"),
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
    let first = k ? stageName[k] : c.status === "INCOMPLETE" ? L("尚未确认", "Unconfirmed") : L("未见超差", "No breach");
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
        const diff = [L("宽", "Width"), L("高", "Height")].flatMap((label, i) =>
          left[i] === right[i] ? [] : [label + " " + left[i] + " → " + right[i] + " px"],
        );
        first += " · " + diff.join(L("，", ", "));
      }
    }
    const model = full?.stages.model_input;
    let final = model ? relation(model.numeric) + " · " + semanticsText[model.semantics] :
      numericLabel[checks.model_input.numeric];
    if (m?.different_pixels) {
      final += " · " + count(m.different_pixels) + L(" 像素", " pixels");
      const firstAt = model ? model.numeric.first_over_xyc : view.preview.items[c.id + "/model_input"]?.first;
      if (firstAt) final += L(" · 首次超差 y=", " · First breach y=") + firstAt[1];
    }
    return [
      ...(full ? [
        [L("首次数值超差", "First numeric breach"), [[full.first_numeric ? firstStage(full.first_numeric) :
          full.status === "PASS" ? L("未见超差", "No breach") : L("未观察到", "Not observed"), full.first_numeric]]],
        [L("首次规范冲突", "First rule conflict"), [[firstStage(full.first_contract), full.first_contract]]],
      ] : [[L("最早有证据的差异", "First observed difference"), [[first, k]]]]),
      [L("最终输入 · 数值", "Final input · Values") + (full ? " · " + full.final_input : ""), [[final, "model_input"]]],
      [
        L("接口与几何约定", "Interface and geometry rules"),
        contract.length
          ? contract
          : [
              [
                c.errors.some((code) => ["SOURCE_MISMATCH", "ORIGINAL_INVALID", "CASE_SET"].includes(code))
                  ? L("无法确认两端一致", "Agreement unknown")
                  : L("已核项未见违规", "No violations in checked items"),
              ],
            ],
      ],
      [L("证据覆盖与跳过", "Coverage and omissions"), gaps(c, checks)],
    ];
  }
  function jump(key) {
    inspect(key);
    $("inspect").focus({ preventScroll: true });
    $("inspect").scrollIntoView({ block: "start" });
  }
  // These descriptions are shared by the report and the human handoff.
  // Only the Rust trial can classify a difference or decide applicability.
  const regionNames = { content: L("有效内容", "Content"), top: L("上边", "Top"), bottom: L("下边", "Bottom"), left: L("左边", "Left"), right: L("右边", "Right") };
  const locationText = (point) => (point ? coordinate(point) : "—");
  const fillText = (value) => (value ? coordinate(value) : L("无统一常量", "Varies"));
  const roundingProbe =
    L("限 640 × 640 画布、居中等比、无裁剪且关闭 auto。运行 pixelaudit probe rounding -o probe.png，按每张指定探针的实测内容高度继续。不能填入普通图高度或补边后高度。", "Requires a 640 × 640 canvas, centered proportional resize, no cropping and auto disabled. Run pixelaudit probe rounding -o probe.png and enter each probe's measured content height. Do not enter a regular image height or a padded height.");
  const fp16Rule =
    L("参考 FP32 → FP16 → FP32，舍入到最近值，中点取偶，保留次正规数。非有限输入或半精度溢出时不作结论。", "Reference FP32 → FP16 → FP32. Round to nearest, ties to even. Subnormals retained. Nonfinite input or overflow precludes a conclusion.");
  function unavailable(c, trial, key) {
    const png = originalOf(c);
    if (png?.reason && png.reason !== "SOURCE_MISMATCH")
      return { result: L("不可验证 · ", "Unverified · ") + originalReasons[png.reason], lines: [], next: EN ? nextCheck(c) : reviewOf(c).next_step };
    const geometry = trial.reason === "GEOMETRY_MISMATCH";
    const causes = {
      SOURCE_MISMATCH: [L("原件不符", "Source mismatch"), L("先找回同一原件的两端记录。禁止跨源试算。", "Restore both records of the same original. Never combine different sources for a trial.")],
      SKIP: [L("本策略跳过该阶段", "Stage skipped by policy"), L("若要定位补边，需用完整策略核验同源的分阶段记录。", "Check stage records of the same source under a full policy to trace padding.")],
      MISSING: [L("缺少可用记录", "No usable record"), L("按上方证据缺口补齐该阶段的记录，再按原策略核验。", "Restore missing records for this stage, then recheck under the original policy.")],
      GEOMETRY_INVALID: [L("几何记录与画布冲突", "Geometry conflicts with the canvas"), L("核对实际缩放尺寸、四边距及补边后的画布，不按边缘颜色推断。", "Check the actual resize, margins and canvas. Border colors cannot establish geometry.")],
      GEOMETRY_MISSING: [L("缺少实测几何", "Missing measured geometry"), L("补录缩放尺寸与四边距，不按边缘颜色推断。", "Capture the actual resize and four margins. Border colors cannot establish geometry.")],
      GEOMETRY_MISMATCH: [L("两端有效区域未对齐", "Valid content areas are misaligned"), L("先核对缩放尺寸与四边位置。", "Check resize dimensions and the four margins first.")],
      INCOMPATIBLE:
        key === "padding"
          ? [L("补边记录不可比", "Incomparable padding records"), L("核对画布形状、通道和采集位置。", "Verify canvas shape, channel order and capture points.")]
          : [L("缺少可比的 FP32 输入", "No comparable FP32 input"), L("核对两端原始类型、形状、布局和通道约定。", "Check original types, shapes, layouts and channel contracts.")],
      NONFINITE: [L("输入含非有限值", "Nonfinite input"), L("先查清非有限值的来源。", "Find where nonfinite values originated.")],
      OVERFLOW: [L("转为 FP16 时溢出", "FP16 overflow"), L("核查参考值域及部署精度。", "Check the reference range and deployment precision.")],
    };
    const [message, next] = causes[trial.reason] || [reason(trial.reason), L("核对上方记录及其适用条件。", "Check the records and assumptions above.")];
    const lines = [];
    if (geometry) {
      for (const side of ["ref", "cand"]) {
        const g = c[side + "_geometry"];
        if (g)
          lines.push(sides[side] + L("缩放 ", " resized to ") + dims(g.resized_wh) + L(" · 左上右下 ", " · Left top right bottom ") + coordinate(g.pad_ltrb));
      }
    }
    const probe = geometry && dims(c.ref_geometry.resized_wh) !== dims(c.cand_geometry.resized_wh);
    return {
      result: L("不可验证 · ", "Unverified · ") + message,
      lines,
      next: probe ? next + L("若要另测取整，", "To test rounding separately, ") + roundingProbe : next,
    };
  }
  function paddingTrial(c, p) {
    if (p.status === "UNAVAILABLE") return unavailable(c, p, "padding");
    if (p.status === "NOT_APPLICABLE")
      return { result: L("不适用 · 两端均无补边", "Not applicable · Neither side uses padding"), lines: [L("有效内容覆盖整个画布。", "Content fills the canvas.")] };
    const [result, next] = {
      FILL_ONLY: [L("仅填充值差异", "Only the padding constant differs"), L("核对两端实际传入的填充值和训练规范。现有证据无法裁定应采用哪个值。", "Check actual fill values against the training specification. The evidence cannot tell which value is correct.")],
      CONTENT_DIFF: [L("有效内容仍有差异", "Content still differs"), L("先核对内容区首差，再检查缩放结果和画布内的放置位置。", "Locate the first content difference, then check the resize and its placement.")],
      BORDER_DIFF: [L("差异在边带，未形成统一填充值", "Border differences with no common fill"), L("逐边核对写入范围和实际填充方式。", "Check the written area and fill operation for each edge.")],
      UNCHANGED: [L("内容与各边均相同", "Content and borders match"), L("该阶段未见差异。", "No differences at this stage.")],
    }[p.status];
    const g = c.ref_geometry,
      m = c.stages.letterbox.metrics,
      inside = p.regions.content;
    const lines = [
      L("两端缩放 ", "Both resized to ") +
        dims(g.resized_wh) +
        L(" · 画布 ", " · Canvas ") +
        dims(report.policy.target_wh) +
        L(" · 左上右下 ", " · Left top right bottom ") +
        coordinate(g.pad_ltrb),
    ];
    // Keep observed colours out of the shared, human-readable lines.
    const localFill = p.ref_fill_bgr || p.cand_fill_bgr
      ? L("填充 BGR · 参考 ", "BGR fill · Reference ") + fillText(p.ref_fill_bgr) + L(" · 候选 ", " · Candidate ") + fillText(p.cand_fill_bgr)
      : null;
    if (inside.first_at_xyc)
      lines.push(L("内容区首差 ", "First content difference ") + coordinate(inside.first_at_xyc) + L(" · 最大绝对差 ", " · Max absolute error ") + inside.max_abs);
    return {
      result,
      next,
      lines,
      localFill,
      regions: p.regions,
      stats: [
        [L("画布差异像素", "Canvas pixels changed"), m.different_pixels],
        [L("画布差异标量", "Canvas scalars changed"), m.different_elements],
        [L("内容区差异像素", "Content pixels changed"), inside.different_pixels],
        [L("内容区差异标量", "Content scalars changed"), inside.different_elements],
      ],
    };
  }
  function halfTrial(c, f) {
    if (f.status === "UNAVAILABLE") return unavailable(c, f, "fp16");
    const original = quick ? view.agent.numeric : checksOf(c).model_input.numeric;
    const title = {
      EXACT: L("试算后逐值相等", "Exactly equal after trial"),
      WITHIN_TOLERANCE: L("试算后不等，仅在原容差内", "Different, within original tolerance"),
      RESIDUAL: f.original_different_elements ? L("仍有超差残差", "Residual over tolerance") : L("试算引入超差", "Trial introduced a breach"),
    }[f.status];
    const limit =
      original === "EQUAL" ? L("试算偏差不计入原始异常。", "Trial differences do not count as original violations.") : !f.informative ? L("转换未改变任何参考值。", "Conversion changed no reference values.") : "";
    const lines = [
      L("共 ", "Total ") + count(f.total_elements) + L(" 个标量，转换改变参考值 ", " scalars. Values changed by conversion ") + count(f.converted_elements) + L(" 个。", "."),
      L("最大绝对残差 ", "Max absolute residual ") + f.max_abs + (f.max_at_xyc ? " · " + coordinate(f.max_at_xyc) : ""),
    ];
    if (f.first_unequal_at_xyc)
      lines.push(
        L("首次不等 ", "First unequal ") +
          coordinate(f.first_unequal_at_xyc) +
          (f.first_at_xyc ? L(" · 首次超差 ", " · First breach ") + coordinate(f.first_at_xyc) : ""),
      );
    return {
      result: original === "EQUAL" ? L("原本逐值相等 · ", "Originally identical · ") + title : title,
      stats: [
        [L("原始超差标量", "Original scalar breaches"), f.original_different_elements],
        [L("试算后不等", "Unequal after trial"), f.unequal_elements],
        [L("试算后超差", "Over tolerance after trial"), f.different_elements],
      ],
      lines,
      next: limit
        ? limit + L("本例无法辨别是否经过 FP16。", "This sample cannot distinguish FP16 use.")
        : (f.status === "EXACT" ? L("这种转换可解释所见差异，", "This conversion fits the observed differences. ") : L("仅凭数值关系", "The numerical relationship alone ")) +
          L("不能证明实际经过 FP16。请在疑似转换前后分别采集张量，核对类型与残差。", "cannot prove that FP16 was used. Capture tensors before and after the suspected conversion. Check types and residuals."),
    };
  }
  function layoutTrial(t) {
    return {
      name: L("布局对齐 · 仅试算", "Layout alignment · Diagnostic only"),
      result: t.ref_layout + " ↔ " + t.cand_layout + " · " + t.status,
      stats: [
        [L("对齐后不等标量", "Unequal after alignment"), t.nonzero_elements],
        [L("对齐后超差标量", "Scalars over tolerance"), t.different_elements],
        [L("对齐后超差像素", "Pixels over tolerance"), t.different_pixels],
      ],
      lines: [
        dims(t.wh) + L(" · 最大绝对残差 ", " · Max absolute residual ") + t.max_abs +
          (t.max_at_xyc ? " · " + coordinate(t.max_at_xyc) : ""),
        L("对齐后首次超差 ", "First breach after alignment ") +
          (t.first_over_xyc ? coordinate(t.first_over_xyc) : L("未见", "None")),
      ],
      next: L("仅按空间坐标试算。物理布局仍不一致，正式 ABI 判定不变。",
        "Coordinate alignment is hypothetical. The physical ABI violation remains in force."),
    };
  }
  function trialReport(c, sample) {
    const data = view.explain;
    if (!data) return null;
    const item = quick ? data : view.trials.get(sample);
    const cards = [];
    if (item.layout_trial) cards.push(layoutTrial(item.layout_trial));
    if (!quick) cards.push({ name: L("补边后 · 分区核对", "After padding · Regions"), ...paddingTrial(c, item.padding) });
    cards.push({ name: (quick ? L("数组", "Array") : L("最终输入", "Final input")) + L(" · FP16 往返", " · FP16 round trip"), ...halfTrial(c, item.fp16) });
    const scope =
      (data.scope === "synthetic" ? L("合成示例 · ", "Synthetic example · ") : "") +
      (quick ? L("仅核验数组，不能定位补边阶段", "Array check only. Padding stage unknown") : L("样本 #", "Sample #") + sample + L(" · 仅验证对应阶段", " · Selected stage only")) +
      L(" · 原判定保持 ", " · Original verdict retained ") +
      c.status;
    const rules = [L("位置从 0 起，按 [x, y, c] 读取。", "Read zero-based [x, y, c].")];
    if (item.padding?.regions) rules.push(L("补边按两端几何划分，上下边含四角，左右边只计内容高度。", "Padding uses recorded geometry. Top and bottom include corners. Left and right span content height only."));
    if (item.fp16.status === "UNAVAILABLE")
      rules.push(L("FP16 试算不可用，未比较残差。不能据此判断实际转换路径或责任端。", "FP16 trial unavailable. No residuals were compared. Conversion path and responsibility remain unknown."));
    else
      rules.push(
        fp16Rule,
        data.note,
        L("按原规则比较残差，阈值为 ", "Original tolerance applied to residuals. Threshold ") + data.atol + " + " + data.rtol + L(" × |原始参考值|。", " × |original reference|."),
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
    const details = dom("details", "partitions", dom("summary", "", L("核对内容与四边 · [x, y, c]", "Content and margins · [x, y, c]")));
    for (const [key, name] of Object.entries(regionNames)) {
      const r = regions[key],
        row = div("partition", dom("strong", "", name));
      const parts = [
        L("面积 ", "Area ") +
          count(r.area_pixels) +
          L(" px · 差异 ", " px · Differences ") +
          count(r.different_pixels) +
          L(" 像素 / ", " pixels / ") +
          count(r.different_elements) +
          L(" 标量", " scalars"),
        L("最大绝对差 ", "Peak absolute error ") +
          r.max_abs +
          L(" · 首次 ", " · First ") +
          locationText(r.first_at_xyc) +
          L(" · 峰值 ", " · Peak ") +
          locationText(r.max_at_xyc),
      ];
      if (key !== "content" && r.area_pixels)
        parts.push(L("BGR · 参考 ", "BGR · Reference ") + fillText(r.ref_fill_bgr) + L(" · 候选 ", " · Candidate ") + fillText(r.cand_fill_bgr));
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
    const header = div("row", dom("h2", "", L("只读试算", "Read-only trial")), small(t.scope));
    if (quick && view.explain_raw)
      header.append(btn(L("下载验证详情", "Download trial details"), () => downloadJson("explain.json", view.explain_raw)));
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
    const rules = dom("details", "trial-rules", dom("summary", "", L("试算方法与验证详情 SHA-256", "Method and verification SHA-256")));
    for (const line of t.rules) rules.append(div("", line));
    rules.append(
      div("", L("正式结果 SHA-256", "Formal result SHA-256"), mono(view.explain.report_sha256)),
      div("", L("验证详情 SHA-256", "Verification SHA-256"), mono(t.digest)),
    );
    panel.append(header, cards, rules);
  }
  // Build the human handoff from the same displayed facts. Never scrape the
  // page: user IDs, run names, job labels and local pixel values stay here.
  function humanSummary(c, sample, rows, step, trial) {
    const a = view.agent,
      n = a.summary;
    const lines = [L("PixelAudit · 已脱敏 · ", "PixelAudit · Redacted · ") + a.status + " · EXIT " + a.exit_code];
    if (quick) {
      for (const side of ["ref", "cand"])
        lines.push(
          (side === "ref" ? L("参考 ", "Reference ") : L("候选 ", "Candidate ")) +
            rgbaName(a[side + "_dtype"]) +
            " · " +
            a[side + "_layout"] +
            " · " +
            dims(a[side + "_shape"]),
        );
    } else {
      lines.push(
        [
          a.scope === "synthetic" ? L("合成示例", "Synthetic example") : L("实测采集", "Captured records"),
          modeLabel(a.mode),
          a.build_bound ? L("绑定本次构建", "Linked to this build") : view.live ? L("现场记录，未验证本次构建", "Live capture, build unverified") : L("仅快照，未验证本次构建", "Snapshots only, build unverified"),
        ].join(" · "),
      );
      lines.push(
        L("整批 ", "Batch ") +
          n.total +
          L(" · 通过 ", " · Passed ") +
          n.passed +
          L(" · 缺证 ", " · Incomplete ") +
          n.incomplete +
          L(" · 已确认差异 ", " · Confirmed ") +
          n.confirmed_diff +
          L("（含输入违规 ", " (input violations ") +
          n.input_diff +
          L("）· 缺证且有差异 ", ") · Both missing and different ") +
          n.incomplete_with_diff,
      );
      if (a.errors.length) lines.push(L("批次问题  ", "Batch issues  ") + a.errors.join(L("、", ", ")));
      const problems = issues(a.error_counts);
      if (problems) lines.push(L("整批分类（各类按样本计，可重叠）  ", "Counts by sample, may overlap  ") + problems);
      lines.push(L("整批附件  ", "Batch attachments  ") + coverageLine(a.attachments), L("未核同一端各阶段间的内容连续性。", "Within-side continuity unchecked."));
      if (a.mode === "input") lines.push(L("未核验解码、缩放和补边结果，不能由最终输入推断上游是否一致。", "Decoding, resizing and padding were not checked. Final input alone cannot establish upstream agreement."));
      lines.push(
        L("样本 #", "Sample #") +
          sample +
          " · " +
          c.status +
          " · " +
          caseLabel(c) +
          (changeFor(c) ? " · " + statusLabel(changeFor(c)) : ""),
      );
      if (view.review) lines.push(sourceLine(c));
      lines.push(L("最终输入判定  ", "Final input verdict  ") + c.final_input);
      if (c.last_match_before) lines.push(L("首差前最后通过  ", "Last pass before first conflict  ") + stageName[c.last_match_before]);
    }
    lines.push(L("容差  atol=", "Tolerances  atol=") + a.atol + " · rtol=" + a.rtol);
    for (const [name, items] of rows) lines.push(name + "  " + items.map(([s]) => s).join(L("，", ", ")));
    const m = c.stages.model_input.metrics;
    if (m) {
      if (m.different_elements)
        lines.push(
          (quick ? L("数组", "Array") : L("最终输入", "Final input")) +
            L("数值超差  ", "Over tolerance  ") +
            m.different_pixels +
            L(" 像素 · ", " pixels · ") +
            m.different_elements +
            L(" 标量", " scalars"),
        );
      const firstAt = view.preview.items[c.id + "/model_input"]?.first;
      if (!quick && firstAt) lines.push(L("最终输入首次超差 [x, y, c] ", "First input breach [x, y, c] ") + coordinate(firstAt));
      if (m.max_at_xyc)
        lines.push(L("全体最大绝对误差 ", "Global max absolute error ") + m.max_abs + " · [x, y, c] " + coordinate(m.max_at_xyc));
    } else lines.push((quick ? L("数组", "Array") : L("最终输入", "Final input")) + L("无可比数值指标。", "No comparable metrics."));
    if (!quick) {
      lines.push(L("当前样本附件与数值（附件已核不证明同源）", "Sample files and values. Verified attachments alone cannot establish a common source."));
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
    lines.push(L("下一步  ", "Next  ") + step, EN ? quick ? arrayBoundary : scopeLimit() : a.scope_note);
    if (trial) {
      lines.push(L("只读试算 · ", "Read-only trial · ") + trial.scope);
      for (const card of trial.cards) {
        lines.push(card.name + "  " + card.result);
        if (card.stats) lines.push(card.stats.map(([label, value]) => label + " " + value).join(" · "));
        lines.push(...card.lines);
        if (card.next) lines.push(card.next);
      }
      lines.push(...trial.rules, L("验证详情 SHA-256  ", "Verification SHA-256  ") + trial.digest);
      if (quick) lines.push(L("数组结果 SHA-256  ", "Array result SHA-256  ") + view.explain.report_sha256);
    }
    if (!quick) {
      for (const [name, digest] of reportDigests(a)) lines.push(name + " SHA-256  " + digest);
      lines.push(L("附件核验 SHA-256  ", "Attachment check SHA-256  ") + a.attachments_sha256);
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
    $("share-title").textContent = title + (sensitive ? L(" · 部分脱敏，可能含边带色值", " · Partially redacted. May include measured border colors") : L(" · 脱敏预览", " · Redacted preview"));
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
      ["--previous", L("本轮报告", "Current report"), "previous/report.json"],
      ["--suite", L("原套件", "Original suite"), "suite.json"],
      ["--policy", L("原策略", "Original policy"), "policy.json"],
      ["--ref", L("原参考", "Original reference"), "reference"],
      ["--cand", L("新候选", "New candidate"), "new-candidate"],
    ];
    if (report.originals) fields.push(["--originals", L("原件目录", "Originals directory"), "originals"]);
    fields.push(["--out", L("新输出", "New output"), "fresh-check"]);
    previewCopy("", L("按原条件复验。将首词 pixelaudit 换成已核验的程序路径，再填写示例路径并使用新候选跑次。命令含本机路径，请勿外发。", "Recheck with the same settings. Replace pixelaudit with the trusted executable path, fill in paths and supply a fresh run. Keep the command private."), "");
    $("share-title").textContent = L("复制复验命令 · macOS / Linux", "Copy recheck command · macOS / Linux");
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
      feedback.textContent = valid ? "" : L("请填写完整路径，避免控制字符。", "Enter complete paths without control characters.");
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
      ? L("交接当前样本 #", "Handoff for sample #") + selected_sample
      : quick
        ? L("给 Agent 的 JSON", "Agent JSON")
        : L("整批摘要 · 给 Agent 的 JSON", "Batch brief · Agent JSON");
    previewCopy(title, coverage, handoffJson(ordered), a.cases?.some((c) => c.explain?.padding?.regions));
  }
  $("close-share").onclick = () => dialog.close();
  $("confirm-copy").onclick = async () => {
    const text = field.value;
    try {
      await navigator.clipboard.writeText(text);
      if (dialog.open && text === field.value) feedback.textContent = L("已复制", "Copied");
    } catch {
      if (!dialog.open || text !== field.value) return;
      field.focus();
      field.select();
      feedback.textContent = L("剪贴板不可用，已全选。请手动复制。", "Clipboard unavailable. Copy the selected text manually.");
    }
  };
  function sampleStep(sample) {
    if (EN) return nextCheck(report.cases[sample - 1]);
    const row = view.stageRows?.get(sample);
    const action = view.reviewRows?.get(sample)?.next_step;
    if (!row || row.current.status !== "PASS") return action;
    return action + L(" 用独立已知答案分别复核两端输入。如果预测仍异常，再查模型输出、坐标还原和后处理。", " Verify each input against an independent known answer. If results are still unexpected, check model outputs, coordinate mapping and postprocessing.");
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
          : L("整批  ", "Batch  ") + a.next_step + L("\n当前样本  ", "\nCurrent sample  ") + step;
    const current = quick ? L("本次数组核验", "Array check") : L("当前样本 #", "Current sample #") + sample;
    if (EN) step = nextCheck(c);
    let coverage = current;
    if (!quick) {
      const included = a.cases.some((item) => item.sample === sample);
      coverage = a.cases.length
        ? L("整批展开 ", "Shown in batch ") +
          a.cases.length +
          L(" 例", "") +
          (a.omitted_cases ? L("，省略 ", ", omitted ") + a.omitted_cases : "") +
          " · #" +
          sample +
          (included ? L(" 已展开", " shown") : L(" 未展开", " omitted"))
        : L("整批统计 · 无异常样本明细", "Batch counts · No exception details");
    }
    if (guided)
      coverage += quick ? L(" · 默认摘要不含试算，另可交接试算结果", " · Default brief excludes trials. Trial results can be shared separately") : L(" · 整批摘要不含试算，可单例交接", " · Batch brief excludes trials. Use a sample handoff");
    else if (trial)
      coverage += quick ? L(" · 含试算", " · Includes trials") : a.cases.length ? L(" · 仅含展开项试算", " · Trials for shown items only") : L(" · 仅附试算 SHA-256", " · Trial SHA-256 only");
    $("coverage").textContent = "Agent · " + coverage;
    $("facts").replaceChildren(
      ...rows.map(([label, items]) => {
        const values = div("fact-values");
        const link = (text, key) => {
          const value = btn(text, () => jump(key));
          value.dataset.stage = key;
          value.title = L("跳转至", "Go to ") + (quick ? L("原始数组", "Raw arrays") : stageName[key]) + L("详情", "Details");
          value.setAttribute("aria-label", label + L("，", ", ") + text + L("，", ", ") + value.title);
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
      previewCopy(L("排查摘要", "Diagnostic summary"), current, humanSummary(c, sample, rows, step, trial));
    $("copy-agent").textContent = quick ? L("复制给 Agent", "Copy for Agent") : L("复制整批摘要", "Copy batch brief");
    $("copy-agent").onclick = () => copyAgent(a, coverage);
    $("copy-sample").hidden = quick && !guided;
    $("copy-sample").textContent = quick ? L("交接试算结果", "Share trial") : L("交接当前样本", "Share sample");
    $("copy-sample").onclick = quick
      ? guided
        ? () => copyAgent({ ...a, ...view.handoffs[0] }, L("本次数组核验 · 含 FP16 试算和验证详情摘要", "Array check · Includes FP16 trial and detail digest"))
        : null
      : () => {
          const chosen = handoff(c);
          const scope =
            L("仅展开原报告样本 #", "Original sample #") +
            sample +
            L("，保留整批判定和附件统计。", ". Includes batch verdict and file counts. ") +
            (trial ? L("含本例试算。", "Includes this sample's trial.") : "") +
            (chosen.omitted_cases ? L("另有 ", "Plus ") + chosen.omitted_cases + L(" 个异常样本未展开。", " affected samples omitted.") : "");
          copyAgent({ ...a, ...chosen }, scope);
        };
  }
  let activePlot;
  function inspect(key, focusPeak = false) {
    activePlot?.abort();
    activePlot = new AbortController();
    active = key;
    const c = selected,
      d = c.stages[key],
      p = view.preview.items[c.id + "/" + key],
      box = $("inspect");
    const seq = ++generation;
    const locator = view.answer2 ? {sample: String(sampleOf(c))} : {id: c.id};
    const hash = "#" + new URLSearchParams({ scene: String(scene), ...locator, stage: key, lang: EN ? "en" : "zh" });
    if (location.hash !== hash) history.replaceState(null, "", hash);
    [...$("steps").children].forEach((n, i) => n.setAttribute("aria-pressed", String(keyOrder[i] === key)));
    const name = quick ? L("原始数组", "Raw arrays") : stageName[key];
    const headline = div(
      "panel-title",
      div("row", dom("h2", "", name), badge(d.status)),
      small(d.metrics ? L("零基坐标  [x, y, c]", "Zero-based [x, y, c]") : L("不进行逐元素相减", "No pointwise subtraction")),
    );
    box.replaceChildren(headline);
    if (!quick) {
      const stage = checksOf(c)[key], current = stageRow(c)?.current, full = current?.stages[key],
        notes = div(
          "stage-audit",
          L("附件  ", "Attachments  ") + attachmentsAt(stage),
          dom(
            "span",
            "",
            full ? L("原位数值  ", "In-place values  ") + relation(full.numeric) + " · " + semanticsText[full.semantics] :
              stage.numeric === "UNAVAILABLE" ? L("无可比数值", "No comparable values") : L("数值  ", "Values  ") + numericLabel[stage.numeric],
          ),
        );
      if ([stage.ref, stage.cand].some((entry) => entry.state === "FAILED")) notes.classList.add("failed");
      box.append(notes);
      if (full) {
        const area = div("stage-context", dom("strong", "", L("最终输入 ", "Final input ") + current.final_input),
          " · " + relation(current.stages.model_input.numeric) + L("。跨阶段传播与模型效果未核。", ". Propagation and model effects unchecked."));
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
        warning.append(originalReasons[png.reason] + L("。", ". "));
      } else if (d.codes.includes("SOURCE_MISMATCH")) {
        warning.append(L("完整原件 SHA-256 不匹配。", "Original SHA-256 mismatch. "));
        const src = contextOf(c)?.source_prefixes;
        if (src)
          warning.append(
            L("以下只列前缀，前缀相同不能证明同源。", "Prefixes only. Equal prefixes cannot verify a common source. "),
            mono([L("套件", "Suite"), L("参考", "Reference"), L("候选", "Candidate")].map((label, i) => label + " " + (src[i] || L("缺项", "Missing"))).join("  ·  ")),
            dom("br", ""),
          );
      }
      for (const [side, label] of [
        ["ref", L("参考", "Reference")],
        ["cand", L("候选", "Candidate")],
      ])
        if (d[side + "_codes"].includes("HASH")) warning.append(label + L("端快照摘要不匹配。", " snapshot digest mismatch. "));
      warning.append(L("缺少可核验的成对快照。仅保留各侧可独立确认的证据，未作两端数值比较。", "No verified pair. Independent findings are retained. Pairwise values were not compared."));
      box.append(warning);
    }
    const channels =
      p?.pixels?.channels || ["ref", "cand"].map((side) => declaration(c, key, side)?.channels);
    if (differentOrders(channels) && !unverified(c, key, "ref") && !unverified(c, key, "cand"))
      box.append(
        div(
          "channel-note",
          L("声明色序不同，参考 ", "Declared channel order differs. Reference ") + channels[0] + L("，候选 ", ", candidate ") + channels[1] + L("。", ". "),
          d.metrics ? L("按原始通道编号逐项比较，未重排数据。", "Compared by recorded channel index without reordering.") : "",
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
      small(view.answer3 ? L("原位最大绝对差为 0，未附行列分布。", "Max absolute error is zero. No row or column profile attached.") : L("各行、各列 MAE 均为 0。", "MAE is zero in every row and column."))));
    if (featured) {
      box.append(
        featured.box,
        div(
          "hint",
          L("已保留关键像素。需要完整预览时可增加 ", "Key pixels are available. For a larger preview, increase "),
          mono("--preview-budget-mib"),
          quick ? L("。", ". ") : L("，或只预览 ", ", or preview only ") + (view.showIds ? c.id : L("样本 #", "Sample #") + sampleOf(c)) + "（--preview-case）。",
          L("单对原始数组上限 48 MiB。", "Raw input pair limit 48 MiB."),
        ),
      );
    } else if (p?.pixels) {
      const mount = div("preview", small(L("正在解码本地数据…", "Decoding local data…")));
      box.append(mount);
      renderPixels(mount, p, d, seq)
        .catch(() => {
          mount.replaceChildren(div("warning", L("当前浏览器无法解压预览，请使用现代浏览器离线打开。", "Unable to unpack this preview. Use a modern browser offline.")));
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
          if (focusPeak && d.metrics.max_at_xyc) {
            locate?.(d.metrics.max_at_xyc);
            const frame = mount.querySelector(".frame");
            frame?.focus({preventScroll: true});
            mount.scrollIntoView({block:"center"});
          }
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
            (side === "ref" ? L("参考", "Reference") : L("候选", "Candidate")) +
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
            ? L("仅查输入策略不判断上游阶段。", "Input-only policy excludes upstream stages.")
            : L("缺少一侧或双方可选的缩放快照，此阶段未参与判定。", "Optional resize missing on one or both sides. Stage skipped."),
        ),
      );
    else if (d.metrics && !p?.pixels && !featured)
      box.append(
        div(
          "hint",
          p?.first ? L("首次超差 ", "First breach ") + point(p.first) + L("。", ". ") : "",
          view.preview.local ? L("当前为无图示意。可尝试 ", "Diagram only. For pixels, try ") : L("当前为无图示意。使用 ", "Diagram only. Use "),
          mono(
            view.preview.local
              ? quick
                ? "--preview-budget-mib 12"
                : "--preview local --preview-case " + (view.showIds ? c.id : L("<本地样本 ID>", "<local sample ID>"))
              : "--preview local",
          ),
          L(" 生成可取点的本地报告。单对原始数组上限 48 MiB。", " to inspect local pixels. Limit 48 MiB per input pair."),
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
      box.append(div("hint", L("两端形状不同，无法在同一坐标系逐点比较。保留原始尺寸，未做广播或拉伸。", "Different shapes cannot be subtracted in place. Neither side was broadcast or stretched.")));
    guidance(c, key, p);
  }
  function profile(s, onJump) {
    const grid = div("grid2 profiles");
    for (const [name, axis, letter] of [
      [L("行 MAE", "Row MAE"), s.row, "y"],
      [L("列 MAE", "Column MAE"), s.column, "x"],
    ]) {
      const card = div(
        "axis",
        div(
          "row",
          dom("strong", "", name),
          mono(L("峰值 ", "Peak ") + fmt(axis.max) + " · " + letter + " = " + axis.index),
        ),
      );
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      const path = document.createElementNS(svg.namespaceURI, "path");
      svg.setAttribute("viewBox", "0 0 " + axis.bars.length + " 36");
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("role", "img");
      svg.setAttribute(
        "aria-label",
        name + L("，", ", ") + axis.len + L(" 个位置，最高值 ", " positions, peak ") + axis.max + L(" 位于 ", " at ") + axis.index,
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
      L("各轴独立缩放，每格保留区间峰值。完整数值见 ", "Each axis is scaled independently. Each bin shows its peak. Full values in ") +
      (quick ? L("导出 JSON 的 analysis", "exported JSON, analysis") : L("配套 analysis.json", "companion analysis.json")) +
      L("。", ". ") + (view.answer3 ? L("行列分布仅供本地查看，inspect 未核。", "The profiles are for local viewing. Inspect does not verify them.") : "");
    if (!s.region_count) {
      info.append(small(note + L("没有超过容差的连通区域。", "No connected region exceeds tolerance.")));
      return info;
    }
    const regions = dom("details", "regions");
    const first = s.regions[0];
    const summary = dom(
      "summary",
      "",
      L("超差区域 ", "Regions over tolerance · ") + count(s.region_count) + L(" 个", ""),
      mono(L("最高峰 ", "Highest peak ") + point(first.max_at_xyc) + " · " + count(first.different_pixels) + " px"),
    );
    regions.append(
      summary,
      small(note + L("仅超差像素按八邻域连通。按超差峰值排列，列出前 ", "Eight-neighbor connectivity on pixels over tolerance. Ranked by peak breach. Showing ") + s.regions.length + L(" 个区域。", " regions.")),
    );
    s.regions.forEach((r, i) => {
      const [x, y, x1, y1] = r.bbox_xyxy;
      const entry = div(
        "region",
        div(
          "",
          dom("strong", "", L("区域 ", "Region ") + (i + 1) + " · " + count(r.different_pixels) + " px"),
          mono("x [" + x + ", " + x1 + ")  y [" + y + ", " + y1 + ")"),
        ),
        div("", small(L("峰值 ", "Peak ") + fmt(r.max_abs)), mono(point(r.max_at_xyc))),
      );
      if (onJump) entry.append(btn(L("定位峰值", "Locate peak"), () => onJump(r.max_at_xyc)));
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
      ? L(" · 参考 ", " · Reference ") + channels[0][index] + L(" / 候选 ", " / Candidate ") + channels[1][index]
      : channels?.[0]
        ? " · " + channels[0][index]
        : "";
    return L("通道 ", "Channel ") + index + suffix;
  }
  function readingsText(a, b, channels) {
    // Six significant digits can hide an actual one-ULP difference. Nine
    // distinguish finite float32 values; keep the short form otherwise.
    const exact = v => Object.is(v, -0) ? "-0" : String(v);
    const display = (v, i) =>
      Object.is(v, -0) ? "-0" : a[i] !== b[i] && fmt(a[i]) === fmt(b[i]) ? Number(v.toPrecision(9)).toString() : fmt(v);
    const mismatch = differentOrders(channels);
    const ref = mismatch ? L("参考 ", "Reference ") + channels[0] : L("参考", "Reference"),
      cand = mismatch ? L("候选 ", "Candidate ") + channels[1] : L("候选", "Candidate");
    const text = mono(
      [
        ref + "  " + a.map(display).join("   "),
        cand + "  " + b.map(display).join("   "),
        (mismatch ? L("候选 − 参考  ", "Candidate − Reference  ") : L("差值  ", "Delta  ")) + b.map((v, c) => fmt(v - a[c])).join("   "),
      ].join("\n"),
    );
    text.title = ref + " " + a.map(exact).join(", ") + "\n" + cand + " " + b.map(exact).join(", ");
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
            (differentOrders(channels) ? channelLabel(channels, v.at[2]) : L("原始通道顺序", "Original channel order")) +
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
      item(L("超差像素", "Pixels over tolerance"), count(m.different_pixels), total ? L("共 ", "Total ") + count(total) + " px" : L("按三通道合并", "Across three channels")),
      item(L("超差标量", "Scalars over tolerance"), count(m.different_elements), total ? L("共 ", "Total ") + count(total * 3) + L(" 个", " scalars") : L("逐元素", "Per element")),
      item(L("最大绝对误差", "Max absolute error"), fmt(m.max_abs), point(m.max_at_xyc)),
      item(L("平均绝对误差", "Mean absolute error"), fmt(m.mean_abs), L("全部标量", "All scalars")),
      item("P99.9", s ? fmt(s.p999_abs) : view.answer3 ? L("未附", "Unavailable") : "0", L("绝对差 · 最近秩", "Absolute error · nearest rank")),
      item(L("超差区域", "Affected regions"), s ? count(s.region_count) : view.answer3 ? L("未附", "Unavailable") : "0", L("八邻域", "8-connected")),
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
      const title = side === "ref" ? L("参考", "Reference") : L("候选", "Candidate"),
        geo = c[side + "_geometry"],
        invalid = c.stages.letterbox[side + "_codes"].includes("GEOMETRY_INVALID");
      const row = dom("tr", "");
      const disputed = disputedGeometry(c, side);
      if (!geo || geo.evidence === "derived" || invalid || disputed) {
        const message = disputed
          ? L("关联证据未核实", "Linked evidence unverified")
          : !geo
            ? L("缺少实测记录", "Measurement missing")
            : invalid
              ? L("记录与数组尺寸矛盾", "Record contradicts array dimensions")
              : L("仅有推算值，缺少实测记录", "Derived only. No actual measurement");
        const cell = dom("td", "", message);
        cell.colSpan = 5;
        row.append(dom("th", "", title), cell);
      } else {
        row.append(
          dom("th", "", title + (geo.evidence === "observed" ? L(" · 自报", " · Self-reported") : L(" · 合成", " · Synthetic"))),
          dom("td", "", dims(geo.resized_wh)),
          ...geo.pad_ltrb.map((n) => dom("td", "", String(n))),
        );
      }
      body.append(row);
    }
    const headings = [L("补边 · px", "Padding · px"), L("缩放宽×高", "Resize W × H"), L("左", "Left"), L("上", "Top"), L("右", "Right"), L("下", "Bottom")];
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
      title = ref ? L("参考", "Reference") : L("候选", "Candidate");
    const block = div(
      "geometry " + (ref ? "left" : "right"),
      div("leg", title + (quick ? "" : " · " + report[side + "_id"])),
    );
    const codes = d[side + "_codes"];
    if (shape && unverified(c, key, side)) {
      const note = codes.includes("SOURCE_MISMATCH") ? L("原件不符，与本样本的关联未核实", "Source mismatch. Sample link unverified") : L("声明未核实", "Declaration unverified");
      block.append(div("missing", note), small(codes.join("  ")));
      return block;
    }
    if (!shape) {
      block.append(div("missing", L("未采集", "Not captured")), small(codes.join("  ")));
      return block;
    }
    block.append(
      div("geom-title", dims(shape)),
      small(quick ? report[side + "_layout"] : L("声明 ", "Declared ") + describeDeclaration(c, key, side)),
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
      block.append(div("missing", L("无法确认坐标系", "Coordinate system unknown")), small(codes.join("  ")));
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
      if (t / h > 0.13) place("pad", 0, 0, w, t, L("上 ", "Top ") + t);
      if (b / h > 0.13) place("pad", 0, t + ch, w, b, L("下 ", "Bottom ") + b);
      if (l / w > 0.15) place("pad", 0, 0, l, h, L("左 ", "Left ") + l);
      if (r / w > 0.15) place("pad", l + cw, 0, r, h, L("右 ", "Right ") + r);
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
        div("grid-label", L("画布 ", "Canvas ") + dims([w, h]) + L(" · 内容 ", " · Content ") + dims([cw, ch])),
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
        div("grid-label", at ? L("最大差位置 ", "Peak location ") + point(at) : L("数组范围 ", "Array bounds ") + dims(wh)),
        div("small", first ? L("首次超差 ", "First breach ") + point(first) : L("坐标示意 · 不含像素", "Diagram · No pixels")),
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
        items.push(stageName[key] + L("快照", " snapshot"));
      if (c.stages[key].quantization?.[side + "_status"] === "MISSING")
        items.push(L("每张量 scale 和 zero_point", "per-tensor scale and zero_point"));
      if (missingGeometry(c, key, side)) items.push(L("实测缩放尺寸和四边距", "measured resize and four margins"));
      if (items.length) missing.push(sides[side] + L("端的", " ") + items.join(L("、", ", ")));
    }
    if (!missing.length) return L("核对两端附件状态及采集清单，保留可独立核实的证据。", "Check attachments and capture manifests on both sides. Preserve independent findings.");
    if (declaredOnly)
      return L("找回清单中已声明的", "Recover the declared ") + missing.join(L("、", ", ")) + L("，核对附件摘要。本次不判断上游数值。", " and verify file digests. Upstream values are out of scope.");
    return (
      L("核对并补采", "Verify and recapture ") +
      missing.join(L("，", ", ")) +
      (key === "resized" ? L("，覆盖范围变化后新建基线。", ". Start a new baseline if coverage changes.") : L("，保留其余实测证据后重跑。", ". Keep the other measurements and retry."))
    );
  }
  function valueAdvice(c, key) {
    if (quick) return L("核对两份数组的采集位置、物理通道顺序和数值范围，再用同一输入复验。", "Check capture points, channel order and value ranges. Recheck on the same input.");
    if (report.mode === "input")
      return L("仅查输入未判定上游阶段。若需定位，请用完整策略比较解码、缩放和补边结果。", "Input only. Compare decoding, resizing and padding under the full policy to trace differences.");
    if (key === "decoded") return L("核对解码路径和第一处异常像素的通道顺序。", "Check decoding and channel order at the first differing pixel.");
    for (const prior of keyOrder.slice(0, keyOrder.indexOf(key))) {
      const d = c.stages[prior];
      if (d.codes.includes("MISSING")) return missingEvidence(c, prior);
      if (d.status === "INCOMPLETE") return L("先核对", "Check missing evidence at ") + stageName[prior] + L("的证据缺口，再沿处理顺序复验。", " first. Recheck stages in order.");
      if (d.status === "DIFF") return L("先复核", "Check the difference at ") + stageName[prior] + L("的差异，再用同一输入追踪到当前阶段。", " first. Trace the same input to this stage.");
    }
    if (key === "resized") return L("固定缩放尺寸，使用斜边和周期纹理对照插值设置。", "Hold size constant. Compare interpolation using slanted edges and periodic textures.");
    if (c.stages.resized.status === "SKIP") return L("如需核对缩放阶段，可", "To check resizing, ") + missingEvidence(c, "resized");
    if (key === "letterbox") return L("缩放结果已通过。分别检查画布的填充值和有效内容的复制位置。", "Resize passed. Check fill values and where content is placed on the canvas.");
    return L("补边画布已通过。核对送入模型前的通道顺序、归一化系数和张量打包方式。", "Padding passed. Check channel order, normalization and tensor layout before inference.");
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
    const stage = quick ? L("数组", "Array") : stageName[key];
    if (d.status === "PASS") {
      seen =
        stage +
        L("在本次规则下通过。", " passed under the current rules. ") +
        (m && m.max_abs ? L("仍有非零残差，最大值为 ", "The largest remaining absolute difference is ") + fmt(m.max_abs) + L("。", ". ") : "");
      limit = L("相同数值无法单独证明通道语义。预处理一致也不能证明预测一致。", "Equal values alone cannot establish channel semantics. Equal preprocessing cannot guarantee matching predictions.");
      next = L("增加非灰阶对照。若预测仍不一致，用相同输入回放两端，检查模型图、精度和后处理。", "Add a color control. If predictions differ, replay identical inputs and check model graphs, precision and postprocessing.");
    } else if (d.status === "SKIP") {
      seen = L("此处没有参与本次比较。", "This stage was skipped.");
      limit = L("不能确定这一步是否一致。", "Agreement at this stage is unknown.");
      next =
        report.mode === "input"
          ? L("若需定位上游，请先核对已有记录，按完整策略补齐缺项。", "Check existing records and supply missing stages for a full comparison.")
          : missingEvidence(c, key);
    } else if (d.status === "INCOMPLETE") {
      const who = ["ref", "cand"]
        .filter((s) => d[s + "_codes"].length)
        .map((s) => (s === "ref" ? L("参考", "Reference") : L("候选", "Candidate")) + L("端 ", " side ") + d[s + "_codes"].join(L("、", ", ")))
        .join(L("，", ", "));
      seen =
        stage +
        L("证据不足。", " has incomplete evidence. ") +
        who +
        (c.first_diff ? L("。最早已确认差异在", ". Earliest confirmed difference at ") + stageName[c.first_diff] + L("。", ". ") : L("。", ". "));
      limit = L("无法据此确认阶段一致或排除其他原因。", "Agreement is unknown and other causes remain possible.");
      next = code("SOURCE_MISMATCH")
        ? L("核对原件与套件的绑定，重新采集", "Verify source binding and recapture ") +
          ["ref", "cand"]
            .filter((side) => d[side + "_codes"].includes("SOURCE_MISMATCH"))
            .map((side) => sides[side] + L("端", " side"))
            .join(L("和", " and ")) +
          L("的同源记录。保留其他独立成立的差异。", " from the same original. Retain other independent findings.")
        : code("GEOMETRY_INVALID")
          ? L("核对实际缩放尺寸与左、上、右、下边距之和是否等于画布。", "Check that resize dimensions plus left, top, right and bottom margins match the canvas. ")
          : code("MISSING")
            ? missingEvidence(c, key)
            : L("核对文件、采集清单和数组摘要，使用完整的新采集目录重跑。", "Check files, manifests and array digests. Retry in a new capture directory.");
    } else {
      if (d.quantization && [d.quantization.ref_status, d.quantization.cand_status].some(x => ["MISMATCH","UNEXPECTED"].includes(x))) {
        seen = L("声明的量化参数与输入规则不符。", "Declared quantization parameters violate the input policy.");
        limit = L("原码一致也不能消除参数冲突。", "Equal raw codes cannot resolve a parameter conflict.");
        next = L("核对实际送模的 scale、zero_point 和策略来源。", "Check scale and zero_point at the model boundary against the policy.");
      } else if (code("ABI")) {
        seen = quick
          ? L("两份数组的类型或物理布局不同。", "Types or physical layouts differ.")
          : L("参考声明 ", "Reference declares ") +
            describeDeclaration(c, key, "ref") +
            L("，候选声明 ", ", candidate declares ") +
            describeDeclaration(c, key, "cand") +
            L("。本阶段要求 ", ". This stage requires ") +
            (key === "model_input" ? policyLabel(report) : "uint8 · HWC · BGR") + L("。", ".");
        limit = L("即使数值接近，也不能自动转换为通过。", "Similar values cannot waive a rule violation.");
        next = L("确认 CPU 入口的物理排列和声明，用非对称彩色色卡复核。", "Check actual CPU layout and declarations with an asymmetric color chart.");
      } else if (code("SHAPE") && dims(d.ref_shape) === dims(d.cand_shape)) {
        const expected = key === "decoded" ? contextOf(c)?.wh : report.policy.target_wh;
        seen = L("两端形状相同，但均不符合约定。实际宽高 ", "Shapes match each other but violate the rule. Actual dimensions ") + dims(a) + L("，要求 ", ", expected ") + dims(expected) + L("。", ". ");
        limit = L("两端相互一致不能代替尺寸检查。", "Agreement cannot substitute for checking size.");
        next =
          key === "decoded"
            ? L("核实原件尺寸与清单，确认采集点位于解码后。", "Verify original dimensions and the manifest. Confirm capture immediately after decoding. ")
            : L("检查运行期的目标画布与自动矩形补边设置，保持原策略重采。", "Check the runtime canvas and automatic rectangular padding. Retain the policy and recapture.");
      } else if (code("SHAPE")) {
        seen = stage + L("形状不同，参考 ", " shapes differ. Reference ") + dims(d.ref_shape) + L("，候选 ", ", candidate ") + dims(d.cand_shape) + L("。", ". ");
        if (a && b && !code("ABI") && a[0] === b[0] && a[1] !== b[1])
          seen += L("高度相差 ", "Height differs by ") + Math.abs(a[1] - b[1]) + L(" px。", " px.");
        limit = L("仅凭尺寸无法区分目标尺寸取整、裁剪或自动矩形补边。", "Size alone cannot distinguish rounding, cropping or automatic padding.");
        next =
          key === "resized"
            ? L("先核对两端传入 resize 的目标尺寸和取整规则。只改一个设置，重新采集并复验。", "Check resize arguments and rounding first. Change one setting, recapture and recheck.")
            : L("核对采集位置、通道轴和生效的目标画布，再按原始形状重采。", "Check capture points, channel axes and the actual canvas. Recapture without reshaping.");
      } else if (code("GEOMETRY")) {
        seen =
          L("两端有效内容范围不同。", "Valid content areas differ. ") +
          (m?.different_pixels === 0 ? L("即使像素全部相同，几何检查仍不通过。", "Geometry can fail even if all pixels match.") : "");
        limit = L("内容尺寸和边距分配需要分别核查。", "Check content size and margin allocation separately.");
        next = L("固定缩放结果，对照四边实测值。剩余边距为奇数时，检查多出的 1 px 分到哪一侧。", "Hold the resize fixed and compare measured margins. For odd padding, check which side receives the extra pixel.");
      } else if (code("NONFINITE")) {
        seen = L("检测到 NaN 或无穷值，未生成数值指标。", "NaN or infinity detected. Metrics unavailable.");
        limit = L("无法对非有限值进行可靠误差排序。", "Nonfinite values preclude reliable error ranking.");
        next = L("逐段检查除数、类型转换和输入初始化。用有限值重新采集。", "Check divisors, casts and initialization. Recapture finite inputs.");
      } else if (code("RANGE")) {
        seen = L("模型输入存在超出声明值域的值 ", "Model input exceeds the declared range ") + interval(inputRule(report).value_range) + L("。", ".");
        limit = L("超出值域本身无法说明是哪一步归一化引起。", "Range violations alone cannot identify the responsible normalization step.");
        next = L("核对实际送入的 dtype、缩放系数和偏移量，检查打包前后的值。", "Check the actual dtype, scale and offset. Inspect values before and after packing.");
      } else {
        seen =
          stage +
          L("有 ", " · ") +
          count(m?.different_pixels || 0) +
          L(" 个像素超差。", m?.different_pixels === 1 ? " pixel over tolerance. " : " pixels over tolerance. ") +
          (p?.first ? L("首次出现在 ", "First breach at ") + point(p.first) + L("。", ". ") : "");
        limit = L("差异位置不能单独确定缩放、色序或归一化的代码原因。", "Coordinates alone cannot establish the cause in resize, color order or normalization code.");
        next = valueAdvice(c, key);
      }
    }
    if (!quick && c.first_diff === "resized" && d.status === "DIFF" && key !== "resized")
      next = L("先复核最早出现差异的缩放阶段。固定两端 resize 的实际目标尺寸，再核对后续阶段。", "Inspect the first resize discrepancy. Fix both actual target sizes before checking later stages.");
    if (!quick && c.first_diff && d.status !== "INCOMPLETE")
      seen +=
        L(" 最早已确认差异在", " The first confirmed difference was at ") +
        stageName[c.first_diff] +
        L("，此前", ". ") +
        (c.last_match_before
          ? L("最后通过的位置是", "The last upstream stage to pass was ") + stageName[c.last_match_before] + L("。", ". ")
          : L("没有已通过的对照点。", "No earlier stage has a confirmed pass."));
    if (!quick && key === "resized" && code("SHAPE") && report.policy.target_wh.every((n) => n === 640)) {
      next += view.explain
        ? " " + roundingProbe
        : L(" 若已确认居中等比、无裁剪且关闭 auto，可运行 pixelaudit probe rounding -o probe.png，实测内容高度后再选择下一张。", " If centered and proportional with no crop and auto disabled, run pixelaudit probe rounding -o probe.png. Measure content height before choosing another probe.");
    }
    if (quick && report.compatible_candidate_orders?.length) {
      const trials = report.compatible_candidate_orders.map((order) => "[" + order.join(", ") + "]");
      limit =
        L("按 ", "Candidate orders ") +
        trials.join(L(" 或 ", " or ")) +
        L(" 重排候选通道后，所有值都在原容差内。试算无法确定真实色序或哪一端有误。原始判定仍为超差。", " yield values within the original tolerance. This trial cannot identify the real order or fault. The original breach stands.");
      next = view.explain
        ? L("运行 pixelaudit probe color -o chart.png，将同一张 640 × 640 色卡以恒等几何送入两端。在相同阶段分别采集并运行 pixelaudit probe color --input observed.npy。仅在色序已确认时指定 --reference。", "Run pixelaudit probe color -o chart.png. Feed the same 640 × 640 chart to both sides without geometry changes. Capture equivalent stages and run pixelaudit probe color --input observed.npy. Only set --reference for a verified order.")
        : L("运行 pixelaudit probe color -o chart.png，将色卡以恒等几何送入两端。分别采集并运行 pixelaudit probe color --input observed.npy。", "Run pixelaudit probe color -o chart.png. Feed the chart to both sides with identity geometry. Capture each side, then run pixelaudit probe color --input observed.npy.");
    }
    if (quick) limit += L(" 快速检查未核验原件和上游流程。", " The quick check excludes source identity and upstream processing.");
    if (originalOf(c)?.reason) {
      seen = sourceLine(c) + L("。", ". ");
      limit = L("附件与清单各自相符也不能证明同源。该例禁止作差，不能据此判定恢复。", "Matching attachment digests do not prove a shared source. Pairwise subtraction and recovery claims are unavailable.");
      next = EN ? nextCheck(c) : reviewOf(c).next_step;
    }
    const note = (title, body) => div("note", dom("h3", "", title), dom("p", "", body));
    box.replaceChildren(
      dom("h2", "", L("证据与下一步", "Evidence and next steps")),
      note(L("已观察", "Observed"), seen),
      note(L("尚不能确定", "Still unknown"), limit),
      note(L("建议复验", "Recommended recheck"), next),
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
    const { dtype, wh, channels, w, h, n, at, read } = await readPixels(record);
    if (generation !== seq) return;
    let mode = isDemo && active === "model_input" ? "abs" : "pair",
      channel = record.first?.[2] ?? d.metrics.max_at_xyc?.[2] ?? 0;
    const controls = div("preview-controls"),
      modes = div("seg"),
      selectChannel = dom("select", "");
    selectChannel.setAttribute("aria-label", L("查看通道", "Channel"));
    choices(
      selectChannel,
      [0, 1, 2].map((c) => [String(c), channelLabel(channels, c)]),
    );
    selectChannel.value = String(channel);
    const scale = dom("select", "");
    choices(scale, [
      ["1", L("± 100% 峰值", "± 100% peak")],
      ["0.25", L("± 25% 峰值", "± 25% peak")],
      ["0.05", L("± 5% 峰值", "± 5% peak")],
    ]);
    scale.setAttribute("aria-label", L("显示范围", "Display range"));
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
      jump(L("首次超差", "First breach"), record.first),
      jump(L("最大差", "Peak"), d.metrics.max_at_xyc),
    );
    const patch = dom("canvas", "patch");
    patch.width = patch.height = 9;
    patch.setAttribute("aria-label", L("候选局部 9 × 9", "Candidate patch 9 × 9"));
    const cursorMAE = dom("div", "cursor-mae");
    const text = dom("span", ""),
      numbers = div(
        "readings",
        div("patch-frame", patch),
        div("", small(L("候选局部 9 × 9 · 按原始通道顺序读数", "Candidate patch 9 × 9 · Original channel order")), dom("div", "", text), cursorMAE),
      );
    // Quick arrays have no declared semantic range. Use a single scale for
    // both images and their patches, never normalize either side separately.
    let low = 0,
      high = dtype === "|u1" ? 255 : 1,
      colorRange = dtype === "|u1" ? "0–255" : L("显示截取 [0,1]，读数保留原值", "Display clipped to [0,1]. Readouts keep original values");
    if (!quick && active === "model_input" && report.policy.schema === 2 && dtype !== "|u1") {
      [low, high] = inputRule(report).value_range;
      colorRange = L("按策略值域 ", "Using policy range ") + interval([low, high]) +
        L(" 统一映射，范围外仅截色。读数为原值", " for both sides. Only colors clip at the bounds. Readouts keep original values");
    }
    if (quick && dtype === "|i1") {
      low = -128;
      high = 127;
      colorRange = L("有符号原码 [-128,127]，逐值精确比较", "Signed codes [-128,127], exact comparison");
    }
    if (quick && (dtype === "<f4" || dtype === "<f2")) {
      // Only finite, comparable arrays can reach the preview.
      let min = at(0), max = at(0);
      for (let i = 1; i < 6 * n; ++i) {
        const v = at(i);
        if (v < min) min = v;
        if (v > max) max = v;
      }
      if (min < 0 || max > 1) {
        low = min;
        high = max;
        const range = [low, high].map((v) => Number(v.toPrecision(9))).join(", ");
        colorRange =
          L("两端共用显示范围 [", "Shared display range [") + range + "]" + (low === high ? L("，常数显示为中灰", ", constant values shown as gray") : "") + L("，读数保留原值", ", readouts keep original values");
      }
    }
    const sourceRGB = (s, i, c) =>
      displayByte(read(s, i, channels?.[s] === "BGR" ? 2 - c : c), low, high);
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
      cursorMAE.textContent = L("行 MAE ", "Row MAE ") + fmt(row) + L("  ·  列 MAE ", "  ·  Column MAE ") + fmt(column);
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
          ? (side ? L("候选", "Candidate") : L("参考", "Reference")) + (channels ? " · " + channels[side] : L(" · 通道 0/1/2", " · Channels 0/1/2"))
          : signed
            ? differentOrders(channels)
              ? L("通道 ", "Channel ") + channel + L(" · 候选 ", " · Candidate ") + channels[1][channel] + L(" − 参考 ", " − Reference ") + channels[0][channel]
              : L("候选 − 参考 · 通道 ", "Candidate − Reference · Channel ") + channel
            : L("最大绝对差 · 合并三通道", "Max absolute error · Three channels") +
              (differentOrders(channels) ? L(" · 候选 ", " · Candidate ") + channels[1] + L(" − 参考 ", " − Reference ") + channels[0] : "");
        const cross = div("cross"),
          frame = div("frame", canvas, cross);
        frame.style.width = "min(100%, " + (pair ? limit : displayWidth) + "px)";
        if (pair) frame.style.aspectRatio = w + " / " + h;
        else frame.style.height = displayHeight + "px";
        frame.tabIndex = 0;
        frame.setAttribute("aria-label", label + L("，方向键移动光标", ". Use arrow keys to move"));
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
        const note = w > 6 * h || h > 6 * w ? L(" · 显示短边至少 16 px", " · Short edge shown at 16 px minimum") : "";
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
          small((channels ? L("按声明色序显示", "Declared color order") : L("按通道 0、1、2 映射为 RGB，语义未知", "Channels 0, 1, 2 mapped to RGB. Semantics unknown")) + " · " + colorRange),
        );
      else {
        const ramp = div("ramp");
        ramp.style.background = signed
          ? "linear-gradient(90deg,#000,#808080,#fff)"
          : "linear-gradient(90deg,#181818,#fff)";
        legend.append(
          small(L("缩略图保留局部最大绝对差，点击读取对应原始像素", "Each cell preserves its peak. Select it to inspect the contributing pixel.")),
          signed ? "−" + fmt(range) : "0",
          ramp,
          (signed ? "+" : "") + fmt(range),
          small(
            (signed ? L("中心为 0 · ", "Center is zero · ") : "") +
              L("显示截断 ", "Display clipped ") +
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
      ["pair", L("两端原值", "Original values")],
      ["abs", L("绝对差", "Absolute error")],
      ["signed", L("带符号差", "Signed error")],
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
        L("来源与配置", "Sources and settings"),
        small(quick ? L("仅两份 NPY", "Two NPY arrays") : view.environment.length + L(" 项两端配置差异", " configuration differences")),
      ),
    );
    const table = dom("table", "");
    function row(...cells) {
      table.append(dom("tr", "", ...cells.map((x) => dom("td", "", x))));
    }
    row(L("字段", "Field"), L("参考", "Reference"), L("候选", "Candidate"));
    if (!quick) {
      for (const [k, name] of Object.entries({
        name: L("生产方", "Producer"),
        version: L("版本", "Version"),
        platform: L("平台", "Platform"),
        entry: L("入口", "Entry"),
        model_family: L("模型族", "Model family"),
        libraries: L("依赖", "Libraries"),
        settings: L("运行配置", "Settings"),
      })) {
        const get = (o) => (Array.isArray(o[k]) ? o[k].join("\n") : o[k]);
        row(name, get(r.ref_producer), get(r.cand_producer));
      }
    }
    row("SHA-256", r.ref_sha256, r.cand_sha256);
    meta.append(table);
    if (!quick) {
      meta.append(
        div("hint", L("套件  ", "Suite  "), mono(r.suite_sha256), dom("br", ""), L("策略  ", "Policy  "), mono(r.policy_sha256)),
      );
      if (view.environment.length)
        meta.append(
          div(
            "hint",
            L("两端配置差异  ", "Configuration differences  "),
            mono(view.environment.join("  ·  ")),
            L("。声明变化本身不决定通过与否。", ". Declaration changes alone cannot determine a pass."),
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
    const replay = dom("details", "", dom("summary", "", L("本机复现", "Reproduce locally"), small(L("复制命令模板", "Copy command template"))));
    const copy = btn(L("复制", "Copy"), async () => {
      try {
        await navigator.clipboard.writeText(cmd);
        copy.textContent = L("已复制", "Copied");
      } catch {
        const range = document.createRange();
        range.selectNodeContents(copy.previousElementSibling);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        copy.textContent = L("请复制选区", "Copy the selection manually");
      }
    });
    replay.append(
      div("command", mono(cmd), copy),
      small(
        L("请将首词 pixelaudit 换成已核验的程序路径，在可信解包根目录可用 ./pixelaudit。替换文件和目录，始终使用新输出路径。", "Replace pixelaudit with your verified executable. In a trusted unpacked bundle use ./pixelaudit. Replace paths and choose a fresh output. ") +
          (quick
            ? L("数组快速检查不等同于项目回归。", "A quick array check cannot validate an entire project.")
            : view.job
              ? L("请从当前构建步骤传入程序摘要，并沿用项目自己的 producer 声明、色序和布局。", "Supply program digests from this build and retain your own producer declaration, channel order and layout.")
              : L("复验需固定参考记录、套件、策略与采集覆盖。", "Keep the reference, suite, policy and capture scope fixed.")),
      ),
    );
    if (!quick && r.status === "INCOMPLETE") {
      replay.append(div("hint", L("本批证据不足，不能作为复验基线。请先补齐记录并按原策略重新比较。", "This incomplete batch cannot be a baseline. Restore the records and compare under the original policy.")));
    } else if (!quick && !view.job && !view.changes) {
      const next =
        "pixelaudit recheck --previous previous/report.json --suite suite.json --policy " +
        r.mode +
        ".json --ref reference --cand new-candidate --out fresh-check" +
        originalsFlag + explainFlag;
      const recheck = btn(L("复制复验指引", "Copy recheck instructions"), () =>
        previewCopy(
          L("快照复验指引", "Recheck snapshots"),
          L("首词使用已核验的程序路径。将占位路径替换为原套件、原策略、原参考与新候选，指定全新输出位置。", "Use a verified executable path. Supply the original suite, policy and reference, a fresh candidate and a new output path."),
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
