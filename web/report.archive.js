// Reject stale or inconsistent record projections before rendering.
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
    channels dtype layout range shape stage code side field observed_current observed_previous observed_dtypes`.split(/\s+/));
  const factTokens = new Set(`<f4 <f2 |u1 |i1 BGR RGB HWC NCHW NHWC ABI AGREE BASELINE_CHANGED CASE_SET COMPARABLE
    COMPLIANT CONFLICT DERIVED DIFF EQUAL EVIDENCE_GAP GEOMETRY GEOMETRY_INVALID GEOMETRY_MISSING HASH INCOMPLETE
    IO LIMIT MISSING NEW NONFINITE NOT_APPLICABLE NOT_CHECKED NOT_COMPARABLE NOT_DECLARED NOT_RECORDED
    NO_LONGER_OBSERVED NO_RECORD OBSERVED OPTIONAL_CHECKED OPTIONAL_MISSING OPTIONAL_SKIPPED ORIGINAL_INVALID
    OUT_OF_SCOPE OVER_TOLERANCE PASS PERSISTENT PHYSICAL_ABI_MISMATCH POLICY PREVIOUS_REPORT RANGE REPORT
    REPORT_ONLY REQUIRED_CHECKED REQUIRED_MISSING SCAN SCHEMA SHAPE SHAPE_MISMATCH SIDE_REPORTED SKIP SKIPPED
    SOURCE_MISMATCH SUITE UNAVAILABLE UNKNOWN UNSAFE_PATH UNVERIFIED VALUE WITHIN_TOLERANCE ZERO_MAXIMUM
    cand channels decoded derived dtype layout letterbox model_input new observed pair persistent ref quantization QUANTIZATION_MISSING
    resized resolved synthetic unchanged unverified`.split(/\s+/));
  function safeStageRow(x) {
    if (x === null || typeof x === "boolean") return true;
    if (typeof x === "number") return Number.isFinite(x);
    if (typeof x === "string") return factTokens.has(x);
    if (Array.isArray(x)) return x.every(safeStageRow);
    return Object.keys(x).every(k => {
      if (k === "jpeg") return sameJpeg(x.jpeg, x.jpeg);
      if (k === "quantization") return safeQuantization(x.quantization);
      return factKeys.has(k) && safeStageRow(x[k]);
    });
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
          if (key === "model_input" &&
              differs(stage.rules.expected, inputRule(r), ["dtype", "layout", "channels", "value_range"]))
            throw Error("inconsistent policy facts");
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
          if (key === "model_input") {
            if (!sameJpeg(item.jpeg, r.cases[n - 1].jpeg) ||
                !sameScale(stage.rules.expected.quantization, inputRule(r).quantization))
              throw Error("inconsistent typed evidence");
            checkTyped(raw, inputRule(r).quantization, stage);
          }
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
  function checkPolicy(r) {
    const rule = inputRule(r), bounds = rule?.value_range;
    if (![1, 2].includes(r.policy.schema) ||
        (r.policy.schema === 1 && r.policy.model_input !== undefined) ||
        !Array.isArray(bounds) || bounds.length !== 2 || !bounds.every(Number.isFinite) || !(bounds[0] < bounds[1]) ||
        !["NCHW", "NHWC"].includes(rule.layout) || rule.channels !== "RGB" ||
        !["<f4", "<f2", "|i1"].includes(rule.dtype) ||
        (rule.dtype === "|i1" && (!bounds.every(Number.isInteger) || bounds[0] < -128 || bounds[1] > 127)) ||
        (rule.quantization !== undefined && (rule.dtype !== "|i1" || !validScale(rule.quantization))))
      throw Error("invalid input policy");
  }
  function safeQuantization(q) {
    if (q === null || validScale(q)) return true;
    if (typeof q === "string") return ["COMPLIANT", "CONFLICT", "UNKNOWN", "NOT_APPLICABLE"].includes(q);
    return q && Object.keys(q).length === 7 && q.diagnostic_only === true &&
      ["expected", "ref", "cand"].every(k => q[k] === null || validScale(q[k])) &&
      [q.ref_status, q.cand_status].every(t => ["MATCH", "MISSING", "MISMATCH", "NOT_REQUESTED", "UNEXPECTED"].includes(t)) &&
      (q.dequantized_max_abs === null || (Number.isFinite(q.dequantized_max_abs) && q.dequantized_max_abs >= 0));
  }
  function validScale(q) {
    return q && Object.keys(q).length === 2 && Number.isFinite(q.scale) && q.scale > 0 &&
      Number.isInteger(q.zero_point) && q.zero_point >= -128 && q.zero_point <= 127;
  }
  function sameScale(a, b) {
    if (a == null || b == null) return a == null && b == null;
    return validScale(a) && validScale(b) && a.scale === b.scale && a.zero_point === b.zero_point;
  }
  function sameJpeg(a, b) {
    if (a === undefined || b === undefined) return a === b;
    const valid = t => t && Object.keys(t).length === 3 && ["baseline", "progressive"].includes(t.coding) &&
      Array.isArray(t.encoded_wh) && t.encoded_wh.length === 2 &&
      t.encoded_wh.every(v => Number.isSafeInteger(v) && v > 0) &&
      (t.exif_orientation === null || (Number.isInteger(t.exif_orientation) &&
        t.exif_orientation > 0 && t.exif_orientation <= 8));
    return valid(a) && valid(b) && a.coding === b.coding && a.exif_orientation === b.exif_orientation &&
      a.encoded_wh.every((v,i) => b.encoded_wh[i] === v);
  }
  function checkTyped(stage, expected, observed) {
    const types = stage.observed_dtypes, q = stage.quantization, copy = observed.quantization;
    if (JSON.stringify(observed.observed_dtypes) !== JSON.stringify(types) ||
        (types && (!Array.isArray(types) || types.length !== 2 ||
          !types.every(t => t === null || ["<f4", "<f2", "|u1", "|i1"].includes(t)))) ||
        (stage.metrics && types && types[0] !== types[1]))
      throw Error("inconsistent physical types");
    if (q === undefined && copy === undefined && expected === undefined) return;
    if (!q || !copy || q.diagnostic_only !== true || copy.diagnostic_only !== true ||
        !sameScale(q.expected, expected) || !["expected", "ref", "cand"].every(k => sameScale(q[k], copy[k])) ||
        q.dequantized_max_abs !== copy.dequantized_max_abs)
      throw Error("different quantization records");
    for (const side of ["ref", "cand"]) {
      const actual = q[side];
      const status = expected ? actual ? sameScale(expected, actual) ? "MATCH" : "MISMATCH" : "MISSING"
                              : actual ? "UNEXPECTED" : "NOT_REQUESTED";
      if (q[side + "_status"] !== status || copy[side + "_status"] !== status)
        throw Error("inconsistent quantization status");
    }
    const result = stage.metrics && q.ref_status === "MATCH" && q.cand_status === "MATCH"
      ? stage.metrics.max_abs * expected.scale : null;
    if ((Number.isFinite(result) ? result : null) !== q.dequantized_max_abs)
      throw Error("inconsistent dequantization diagnostic");
  }
  function checkInputPreview(v, c) {
    const record = v.preview.items[c.id + "/model_input"]?.pixels;
    if (!record) return;
    const stage = c.stages.model_input;
    const declared = v.preview.context[c.id]?.declared.model_input;
    const [w, h] = record.wh;
    if (!stage.metrics || !declared || declared.length !== 2 ||
        !Number.isSafeInteger(w) || !Number.isSafeInteger(h) || w < 1 || h < 1)
      throw Error("invalid model preview");
    for (let i = 0; i < 2; ++i) {
      const d = declared[i], shape = stage[i ? "cand_shape" : "ref_shape"];
      const dims = record.layout === "NCHW" ? [1, 3, h, w] : record.layout === "NHWC" ? [1, h, w, 3] : [h, w, 3];
      if (!d || record.layout !== d.layout || record.dtype !== d.dtype ||
          record.channels?.[i] !== d.channels || JSON.stringify(shape) !== JSON.stringify(dims))
        throw Error("model preview does not match a declaration");
    }
  }
  function checkLayoutTrial(t, stage, left, right) {
    if (!t) return;
    const [w, h] = t.wh, n = w * h;
    const point = xy => Array.isArray(xy) && xy.length === 3 &&
      xy.every((k, i) => Number.isInteger(k) && k >= 0 && k < [w, h, 3][i]);
    if (stage.metrics || !stage.codes.includes("ABI") || t.diagnostic_only !== true ||
        ![w, h].every(v => Number.isSafeInteger(v) && v > 0) ||
        left === right || t.ref_layout !== left || t.cand_layout !== right ||
        ![left, right].every(x => ["NCHW", "NHWC"].includes(x)) ||
        !Number.isFinite(t.max_abs) || t.max_abs < 0 ||
        ![t.nonzero_elements, t.different_elements, t.different_pixels].every(v => Number.isSafeInteger(v) && v >= 0) ||
        t.different_pixels > n || t.nonzero_elements > n * 3 ||
        t.different_elements > t.nonzero_elements ||
        t.different_elements < t.different_pixels || t.different_elements > t.different_pixels * 3 ||
        (t.nonzero_elements > 0) !== (t.max_abs > 0) ||
        (t.nonzero_elements ? !point(t.max_at_xyc) : t.max_at_xyc !== null) ||
        (t.different_pixels ? !point(t.first_over_xyc) : t.first_over_xyc !== null) ||
        t.status !== (t.different_pixels ? "RESIDUAL" : t.nonzero_elements ? "WITHIN_TOLERANCE" : "EXACT"))
      throw Error("invalid layout diagnostic");
    for (const [layout, shape] of [[left, stage.ref_shape], [right, stage.cand_shape]]) {
      const dims = layout === "NCHW" ? [1, 3, h, w] : [1, h, w, 3];
      if (JSON.stringify(shape) !== JSON.stringify(dims)) throw Error("layout dimensions");
    }
  }
  function indexView(v) {
    const r = JSON.parse(v.raw);
    if (r.format) {
      checkLayoutTrial(v.explain?.layout_trial, r.result, r.ref_layout, r.cand_layout);
      return;
    }
    checkPolicy(r);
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
      checkInputPreview(v, original);
      const x = trial?.layout_trial;
      const declared = v.preview.context[original.id]?.declared.model_input;
      if (x && r.policy.schema !== 2) throw Error("layout trial without policy");
      checkLayoutTrial(x, original.stages.model_input, declared?.[0]?.layout, declared?.[1]?.layout);
      if (v.reviewRows && JSON.stringify(x) !== JSON.stringify(v.reviewRows.get(n).explain?.layout_trial))
        throw Error("different layout trial");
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
        if (!sameJpeg(original.jpeg, item.jpeg) || !sameJpeg(png?.jpeg, item.original?.jpeg) ||
            item.original?.jpeg_match !== png?.jpeg_match ||
            (png?.jpeg && png.jpeg_match !== sameJpeg(png.jpeg, original.jpeg)))
          throw Error("inconsistent JPEG observations");
        checkTyped(original.stages.model_input, inputRule(r).quantization, item.stages.model_input);
        for (const k of ["reason", "decoded", "size_match", "suite_match", "ref_match", "cand_match"]) {
          if (item.original?.[k] !== png?.[k]) throw Error("original association");
        }
        if (item.explain && (item.explain.padding.status !== trial?.padding.status ||
            item.explain.fp16.status !== trial?.fp16.status)) throw Error("different trial");
      }
    }
  }
