//! A stage has independent axes. A violated rule can coexist with identical
//! finite arrays. A readable declaration alone does not authorize a scan.
use crate::{
    error::Code,
    format::{Evidence, Geometry, Mode, STAGES, Stage},
    report::{CaseResult, Report, StageResult, Status},
};
use serde::Serialize;
use serde_json::{Value, json};

pub(super) fn numeric(d: &StageResult, f: &Value, source: &str) -> Value {
    let m = d.metrics.as_ref();
    let (relation, reason) = match m {
        Some(m) if m.different_elements > 0 => ("OVER_TOLERANCE", None),
        Some(m) if m.max_abs > 0. => ("WITHIN_TOLERANCE", None),
        Some(_) => ("EQUAL", None),
        None => {
            let why = if d.codes.contains(&Code::SourceMismatch) {
                "SOURCE_MISMATCH"
            } else if d.codes.contains(&Code::OriginalInvalid) {
                "ORIGINAL_INVALID"
            } else if d.status == Status::Skip {
                "SKIPPED"
            } else if d.codes.contains(&Code::Nonfinite) {
                "NONFINITE"
            } else if d.codes.iter().any(|c| c.evidence()) {
                "EVIDENCE_GAP"
            } else if d.ref_shape != d.cand_shape {
                "SHAPE_MISMATCH"
            } else {
                "PHYSICAL_ABI_MISMATCH"
            };
            ("UNAVAILABLE", Some(why))
        }
    };
    // Report-only history provides neither the count nor the first
    // overshoot. Do not substitute the number beyond tolerance.
    let nz = &f["nonzero_elements"];
    let count_source = nz.is_number().then_some("SCAN");
    let no_count = m.is_some() && nz.is_null();
    let no_coordinate =
        m.is_some_and(|m| m.different_elements > 0) && f["first_over_xyc"].is_null();
    json!({
        "source":source, "relation":relation, "reason":reason,
        "max_abs":m.map(|m|m.max_abs), "mean_abs":m.map(|m|m.mean_abs),
        "max_at_xyc":m.and_then(|m|m.max_at_xyc),
        "nonzero_elements":nz, "nonzero_source":count_source,
        "nonzero_reason":no_count.then_some("NOT_RECORDED"),
        "over_tolerance_elements":m.map(|m|m.different_elements),
        "over_tolerance_pixels":m.map(|m|m.different_pixels),
        "first_over_xyc":f["first_over_xyc"],
        "first_over_reason":no_coordinate.then_some("NOT_RECORDED")
    })
}

#[derive(Debug, Copy, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
enum State {
    Compliant,
    Conflict,
    Unknown,
    NotApplicable,
}
use State::*;

fn verify(ok: bool) -> State {
    if ok { Compliant } else { Conflict }
}

pub(super) fn coverage(stage: Stage, mode: Mode, d: &StageResult) -> &'static str {
    if !stage.active(mode) {
        return "OUT_OF_SCOPE";
    }
    match (stage == Stage::Resized, d.status) {
        (true, Status::Skip) => "OPTIONAL_SKIPPED",
        (true, Status::Incomplete) => "OPTIONAL_MISSING",
        (true, _) => "OPTIONAL_CHECKED",
        (false, Status::Incomplete | Status::Skip) => "REQUIRED_MISSING",
        (false, _) => "REQUIRED_CHECKED",
    }
}

pub(super) fn side(d: &StageResult, left: bool) -> (&[Code], Option<&[usize]>) {
    if left {
        (&d.ref_codes, d.ref_shape.as_deref())
    } else {
        (&d.cand_codes, d.cand_shape.as_deref())
    }
}

fn skipped(stage: Stage, mode: Mode, d: &StageResult) -> bool {
    !stage.active(mode)
        || (stage == Stage::Resized && (d.ref_shape.is_none() || d.cand_shape.is_none()))
}

fn side_rules(
    stage: Stage,
    policy: &crate::format::Policy,
    case: &CaseResult,
    meta: &Value,
    left: bool,
    attachment_gap: bool,
) -> Value {
    let d = case.stages.get(stage);
    let geometry = if left {
        case.ref_geometry
    } else {
        case.cand_geometry
    };
    let (codes, shape) = side(d, left);
    // Geometry links the declared resize to the canvas. An absent optional
    // resize is fine. An unreadable declared resize breaks that link.
    let geometry_gap = stage == Stage::Letterbox
        && (d.codes.contains(&Code::OriginalInvalid)
            || side(&case.stages.resized, left)
                .0
                .iter()
                .any(|k| k.evidence()));
    let inactive = skipped(stage, policy.mode, d);
    // Missing or invalid geometry does not erase a separately validated
    // letterbox array. A wrong source does invalidate its rule checks.
    let trusted = shape.is_some()
        && !codes.iter().any(|k| {
            k.evidence()
                && !matches!(k, Code::GeometryInvalid)
                && !(*k == Code::Missing
                    && !attachment_gap
                    && d.quantization_missing(usize::from(!left)))
                && !(stage == Stage::Letterbox && *k == Code::Missing && !attachment_gap)
        });
    let available = trusted && !inactive;
    let auth = available && meta.is_object();
    let status_if_absent = if inactive { NotApplicable } else { Unknown };
    let abi = |field: &str, required: Value| {
        if auth {
            verify(meta[field] == required)
        } else {
            status_if_absent
        }
    };
    let [dt, layout, channels] = crate::facts::expected(policy, stage);
    let dtype = abi("dtype", dt);
    let layout = abi("layout", layout);
    let channels = abi("channels", channels);
    // Shape is the physical extent under the declared layout. A resized
    // extent is self-reported geometry, never an external target.
    let shape_contract = if stage == Stage::Resized {
        NotApplicable
    } else if available {
        verify(!codes.contains(&Code::Shape))
    } else {
        status_if_absent
    };
    let range = if stage != Stage::ModelInput || (auth && meta["dtype"] == "|u1") {
        NotApplicable
    } else if !available {
        status_if_absent
    } else if codes.contains(&Code::Range) || codes.contains(&Code::Nonfinite) {
        Conflict
    } else if auth {
        Compliant
    } else {
        Unknown
    };
    let geometry_state = if stage != Stage::Letterbox || inactive {
        NotApplicable
    } else if codes.contains(&Code::GeometryInvalid) {
        Conflict
    } else if !trusted || geometry_gap || geometry.is_none_or(|g| g.evidence == Evidence::Derived) {
        Unknown
    } else {
        Compliant
    };
    let quantization = if stage != Stage::ModelInput || d.quantization.is_none() {
        NotApplicable
    } else if !auth {
        status_if_absent
    } else if d.quantization_missing(usize::from(!left)) {
        Unknown
    } else {
        verify(meta["quantization"] == json!(policy.input().quantization))
    };
    let fields = [
        quantization,
        dtype,
        layout,
        channels,
        shape_contract,
        range,
        geometry_state,
    ];
    let status = if inactive {
        NotApplicable
    } else if fields.contains(&Conflict)
        || codes.contains(&Code::Abi)
        || codes.contains(&Code::Nonfinite)
    {
        Conflict
    } else if fields.contains(&Unknown) {
        Unknown
    } else {
        Compliant
    };
    let reason = if inactive {
        Some("NOT_CHECKED")
    } else if !trusted || geometry_gap {
        Some("EVIDENCE_GAP")
    } else if meta.is_null() {
        Some("REPORT_ONLY")
    } else if quantization == Unknown {
        Some("QUANTIZATION_MISSING")
    } else if geometry_state == Unknown {
        Some("GEOMETRY_MISSING")
    } else {
        None
    };
    let mut facts = json!({"status":status,"reason":reason,"declared":meta,
        "dtype":dtype,"layout":layout,"channels":channels,"shape":shape_contract,
        "range":range,"geometry":geometry_state});
    if d.quantization.is_some() {
        facts["quantization"] = json!(quantization);
    }
    facts
}

fn semantics(d: &StageResult, has_declarations: bool) -> &'static str {
    if d.codes.iter().any(|c| {
        matches!(
            c,
            Code::SourceMismatch | Code::CaseSet | Code::OriginalInvalid
        )
    }) || d.status == Status::Skip
    {
        "UNKNOWN"
    } else if d.codes.iter().any(|c| matches!(c, Code::Shape | Code::Abi)) {
        "NOT_COMPARABLE"
    } else if !has_declarations || d.metrics.is_none() {
        "UNKNOWN"
    } else {
        "COMPARABLE"
    }
}

pub(super) fn first(c: &CaseResult) -> (Option<Stage>, Option<Stage>) {
    let numeric = STAGES.into_iter().find(|&s| {
        c.stages
            .get(s)
            .metrics
            .as_ref()
            .is_some_and(|m| m.different_elements > 0)
    });
    let contract = STAGES.into_iter().find(|&s| {
        c.stages.get(s).codes.iter().any(|&k| {
            matches!(
                k,
                Code::Shape
                    | Code::Abi
                    | Code::Nonfinite
                    | Code::Range
                    | Code::Geometry
                    | Code::GeometryInvalid
            )
        })
    });
    (numeric, contract)
}

fn geometry(g: Option<Geometry>, proven: bool) -> Value {
    let Some(g) = g else { return Value::Null };
    let [x, y, _, _] = g.pad_ltrb;
    let [w, h] = g.resized_wh;
    json!({"origin":if g.evidence==Evidence::Derived{"DERIVED"}else{"SIDE_REPORTED"},
        "evidence":g.evidence,"resized_wh":g.resized_wh,"pad_ltrb":g.pad_ltrb,
        "valid_xyxy_exclusive":(proven && g.evidence!=Evidence::Derived).then_some([x,y,x+w,y+h])})
}

pub(super) fn round(r: &Report, i: usize, rec: &Value, old: bool, ledger: &Value) -> Value {
    let c = &r.cases[i];
    let f = &rec[if old { "prior" } else { "current" }];
    let (first_numeric, first_contract) = first(c);
    let mut stages = json!({});
    for stage in STAGES {
        let key = stage.name();
        let d = c.stages.get(stage);
        let declarations = &f[key];
        let [dtype, layout, channels] = crate::facts::expected(&r.policy, stage);
        let (wh, origin) = match stage {
            Stage::Decoded => (rec["source_wh"].clone(), "SUITE"),
            Stage::Resized => (Value::Null, "NOT_APPLICABLE"),
            _ => (json!(r.policy.target_wh), "POLICY"),
        };
        stages[key] = json!({
            "status":d.status,"codes":d.codes,"ref_codes":d.ref_codes,"cand_codes":d.cand_codes,
            "coverage":coverage(stage,r.mode,d),"numeric":numeric(d,declarations,if old{"PREVIOUS_REPORT"}else{"REPORT"}),
            "semantics":semantics(d,declarations.is_object()),
            "rules":{
                "expected":{"dtype":dtype,"layout":layout,"channels":channels,"wh":wh,"wh_source":origin,
                    "value_range":r.policy.range(stage).map(|range| if r.policy.schema == 1 {json!([0,1])} else {json!(range)})},
                "ref":side_rules(stage,&r.policy,c,&declarations["ref"],true,ledger["ref"]["gaps"][key].is_object()),
                "cand":side_rules(stage,&r.policy,c,&declarations["cand"],false,ledger["cand"]["gaps"][key].is_object())
            }
        });
        if let Some(types) = d.observed_dtypes {
            stages[key]["observed_dtypes"] = json!(types);
        }
        if let Some(info) = d.quantization {
            stages[key]["quantization"] = json!(info);
            stages[key]["rules"]["expected"]["quantization"] = json!(info.expected);
        }
    }
    let lb = &c.stages.letterbox;
    let valid = |name: &str| stages["letterbox"]["rules"][name]["geometry"] == "COMPLIANT";
    let geometry_relation = if !Stage::Letterbox.active(r.mode) {
        "NOT_APPLICABLE"
    } else if lb.codes.contains(&Code::Geometry) {
        "CONFLICT"
    } else if !valid("ref") || !valid("cand") {
        "UNKNOWN"
    } else {
        "AGREE"
    };
    let geometry = json!({"relation":geometry_relation,"ref":geometry(c.ref_geometry,valid("ref")),
            "cand":geometry(c.cand_geometry,valid("cand"))});
    let mut data = json!({"status":c.status,"first_diff":c.first_diff,"first_numeric":first_numeric,
        "first_contract":first_contract,"final_input":c.final_input,"stages":stages,
        "geometry":geometry});
    if let Some(jpeg) = c.jpeg {
        data["jpeg"] = json!(jpeg);
    }
    data
}
