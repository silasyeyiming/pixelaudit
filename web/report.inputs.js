// Offline input readers. Never execute content from a projection.
  async function inflate(data) {
    const compressed = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
    const stream = new Blob([compressed]).stream().pipeThrough(new DecompressionStream("deflate"));
    return new Response(stream).arrayBuffer();
  }
  async function readReports(rawText) {
    const list = JSON.parse(rawText);
    if (!Array.isArray(list) || !list.length) throw Error("empty report");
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
    return list;
  }
  // Keep decoding separate from interpolation, color mapping and overlays.
  async function readPixels(record) {
    const { dtype, layout, wh, channels, data, encoding, palette } = record.pixels,
      [w, h] = wh,
      n = w * h;
    const bytes = await inflate(data);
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
    return { dtype, wh, channels, w, h, n, values, read };
  }

  // policy.schema and report.schema have distinct meanings. The latter
  // only signals an originals audit and must never select a numeric range.
  const legacyInput = {dtype: "<f4", layout: "NCHW", channels: "RGB", value_range: [0, 1]};
  const inputRule = (r) => r.policy?.schema === 2 ? r.policy.model_input : legacyInput;
  const interval = (limits) => "[" + limits.join(",") + "]";
  function displayByte(value, lo, hi) {
    if (lo === hi) return 128;
    if (value <= lo) return 0;
    if (value >= hi) return 255;
    // Even finite policy endpoints can have an infinite difference, or
    // a span so small that precomputing a gain overflows.
    const distance = hi - lo;
    const ratio = Number.isFinite(distance)
      ? (value - lo) / distance
      : (value / 2 - lo / 2) / (hi / 2 - lo / 2);
    return 255 * ratio;
  }
