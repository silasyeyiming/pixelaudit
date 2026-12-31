//! Version 2 machine output. Authority for a decision is the measured report,
//! never a projection, a smaller page, or a what-if trial.
use crate::{
    answer3,
    error::{Cause, Code, Error},
    facts::{Input, Query},
    report::Report,
    summary,
};
use serde_json::{Value, json};
pub const FORMAT: &str = "pixelaudit.json/2";

// Only for routing syntax failures. Respect the positional separator and
// never pass an unrecognized argument through to a diagnostic.
pub fn request() -> Option<&'static str> {
    let mut cmd = "unknown";
    let mut requested = false;
    let mut args = std::env::args_os()
        .skip(1)
        .take_while(|arg| arg != "--")
        .peekable();
    let mut command_seen = false;
    while let Some(arg) = args.next() {
        if !command_seen {
            if arg == "--lang" {
                if args
                    .peek()
                    .is_some_and(|x| !x.as_encoded_bytes().starts_with(b"-"))
                {
                    args.next();
                }
                continue;
            }
            if arg.as_encoded_bytes().starts_with(b"--lang=") {
                continue;
            }
            command_seen = true;
            cmd = match arg.to_str().unwrap_or_default() {
                "diff" => "diff",
                "compare" => "compare",
                "recheck" => "recheck",
                "preflight" => "preflight",
                "inspect" => "inspect",
                "ci" => "ci",
                "pair" => "pair",
                _ => "unknown",
            };
        }
        requested |= arg.as_encoded_bytes().starts_with(b"--json=");
    }
    requested.then_some(cmd)
}

pub fn extended(r: &Report) -> bool {
    r.policy.schema > 1
        || r.cases.iter().any(|case| {
            case.jpeg.is_some()
                || crate::format::STAGES
                    .iter()
                    .any(|&name| case.stages.get(name).observed_dtypes.is_some())
        })
}
pub fn unsupported() -> Error {
    Code::Schema
        .err("This output cannot represent the declared input rules. 请改用 --json=2")
        .because(Cause::UnsupportedVersion)
        .object("--json=2")
}
pub fn legacy_error(command: Option<&str>) -> u8 {
    let mut out = crate::recovery::failure(command.unwrap_or("unknown"), &unsupported());
    out["error"]["reason"] = json!("EXTENDED_POLICY");
    out["next_step"] = json!(
        "旧格式无法表达本次输入规范。请改用 --json=2。 Use --json=2 for the declared input rules."
    );
    // This is a refusal, not a result encoded in a legacy success shape.
    crate::emit_agent(&out, 2)
}
pub fn envelope(mut doc: Value) -> Value {
    doc["format"] = json!(FORMAT);
    doc
}
pub fn failure(cmd: &str, err: &Error) -> Value {
    envelope(crate::recovery::failure(cmd, err))
}
pub fn read_failure(tag: &str) -> Value {
    let mut v = match tag {
        "SAMPLE_PIN_REQUIRED" | "CURSOR_PIN_REQUIRED" | "CURSOR_MISMATCH" => {
            summary::read_failure(tag)
        }
        _ => crate::recovery::read_failure(tag),
    };
    if let Some(s) = v["next_step"].as_str() {
        v["next_step"] = json!(
            s.replace("--summary", "--json=2")
                .replace("--answer=3", "--json=2")
        );
    }
    envelope(v)
}
fn bind(out: &mut Value, r: &Report) {
    let p = &r.policy;
    let input = p.input();
    out["policy_sha256"] = json!(r.policy_sha256);
    out["policy"] = json!({"schema":p.schema, "mode":p.mode, "target_wh":p.target_wh,
        "atol":p.atol,"rtol":p.rtol,"model_input":input});
}
pub fn build(doc: Value, r: &Report) -> Value {
    let mut out = envelope(doc);
    bind(&mut out, r);
    out
}
pub fn project(input: &Input<'_>, q: Query, cursor: Option<&str>) -> Result<Value, &'static str> {
    if input.command == "inspect" && q.sample.is_some() && !q.pinned {
        return Err("SAMPLE_PIN_REQUIRED");
    }
    if q.sample.is_some() && input.history() == "UNVERIFIED" {
        return Err("HISTORY_REQUIRED");
    }
    let mut out = if q.sample.is_some() || q.all || q.after.is_some() {
        if cursor.is_some() {
            return Err("INVALID_ARGUMENT");
        }
        answer3::project(input, q)?
    } else {
        let mut overview = summary::project(
            input,
            summary::Query {
                sample: None,
                pinned: q.pinned,
                cursor,
            },
        )?;
        overview["report_sha256"] = input.review["report_sha256"].clone();
        overview["evidence_sha256"] = input.review["evidence_sha256"].clone();
        overview["originals"] = input.review["originals"].clone();
        overview
    };
    if let Some(brief) = input.review.get("brief_status") {
        out["brief_status"] = brief.clone();
    }
    if let Some(rows) = out
        .pointer_mut("/focus/items")
        .and_then(Value::as_array_mut)
    {
        for row in rows {
            let i = row["sample"]
                .as_u64()
                .and_then(|n| n.checked_sub(1))
                .ok_or("INVALID_ARGUMENT")? as usize;
            if let Some(trial) = input.review["cases"][i]["explain"].get("layout_trial") {
                row["current"]["layout_trial"] = trial.clone();
            }
            if let Some(prior) = input.prior
                && let Some(trial) = prior.trials["cases"][i].get("layout_trial")
                && row["previous"].is_object()
            {
                row["previous"]["layout_trial"] = trial.clone();
            }
        }
    }
    for p in ["/page/next_argv", "/sample_argv", "/focus/next_argv"] {
        if let Some(arg) = out
            .pointer_mut(p)
            .and_then(Value::as_array_mut)
            .and_then(|a| a.get_mut(3))
        {
            *arg = json!("--json=2");
        }
    }
    bind(&mut out, input.report);
    Ok(envelope(out))
}
