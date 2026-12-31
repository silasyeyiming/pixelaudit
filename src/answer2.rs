//! Legacy answer/2 wire format. All query inputs come from verified facts.
use crate::{
    answer,
    facts::{Input, Query},
    format::MAX_JSON,
    inspect,
    report::Status,
};
use serde_json::{Value, json};
pub const FORMAT: &str = "pixelaudit.answer/2";
const MAX_ROWS: usize = 8;
const PAGE_BYTES: usize = 8192;
type Result<T> = std::result::Result<T, &'static str>;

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

impl Input<'_> {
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
        out["format"] = json!(FORMAT);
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
