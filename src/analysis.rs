//! This index is separate from the locked protocol-1 verdict. Keep all
//! profiles accessible without retaining unbounded axes in RAM or HTML.
use crate::{
    compare::Observation,
    error::{Code, Result, require},
    format::MAX_JSON,
    report::{Report, Status},
    spatial::{Region, Spatial},
    storage,
};
use serde::Serialize;
use std::{collections::BTreeMap, fs, path::Path};

#[derive(Serialize)]
#[serde(untagged)]
enum Profile {
    Inline(Spatial),
    Shard { file: String, sha256: String },
}
/// Keep a bounded location even when a long profile is sharded out to disk.
/// The peak region does not represent pixels from other components.
#[derive(Serialize)]
pub struct Focus {
    first_at_xyc: Option<[usize; 3]>,
    region_count: usize,
    peak_region: Option<Region>,
}
impl Focus {
    pub fn new(first_at_xyc: Option<[usize; 3]>, s: &Spatial) -> Self {
        Self {
            first_at_xyc,
            region_count: s.region_count,
            peak_region: s.regions.first().cloned(),
        }
    }
}
type Locations = BTreeMap<&'static str, Focus>;
#[derive(Serialize, Default)]
pub struct Counts {
    pub total: usize,
    pub passed: usize,
    pub incomplete: usize,
    pub confirmed_diff: usize,
    pub input_diff: usize,
    pub incomplete_with_diff: usize,
}
impl Counts {
    pub fn from_report(r: &Report) -> Self {
        let mut counts = Counts::default();
        for case in &r.cases {
            counts.total += 1;
            counts.passed += usize::from(case.status == Status::Pass);
            counts.incomplete += usize::from(case.status == Status::Incomplete);
            counts.confirmed_diff += usize::from(case.first_diff.is_some());
            counts.input_diff +=
                usize::from(case.stages.model_input.codes.iter().any(|c| !c.evidence()));
            counts.incomplete_with_diff +=
                usize::from(case.status == Status::Incomplete && case.first_diff.is_some());
        }
        counts
    }
}
#[derive(Serialize)]
pub struct Index<'a> {
    format: &'static str,
    report_sha256: String,
    summary: Counts,
    cases: BTreeMap<String, BTreeMap<&'static str, Profile>>,
    #[serde(skip)]
    locations: BTreeMap<String, Locations>,
    #[serde(skip)]
    pub audit: crate::audit::Audit,
    #[serde(skip)]
    pub trials: crate::diagnostics::Trials,
    #[serde(skip)]
    pub changes_sha256: Option<String>,
    #[serde(skip)]
    root: &'a Path,
    #[serde(skip)]
    used: usize,
    #[serde(skip)]
    shards: usize,
}
fn encode(v: &impl Serialize) -> Result<Vec<u8>> {
    let mut bytes = serde_json::to_vec(v).map_err(|_| Code::Schema.err("无法编码空间分析"))?;
    bytes.push(b'\n');
    require(bytes.len() <= MAX_JSON, Code::Limit, "分析索引过大")?;
    Ok(bytes)
}
impl<'a> Index<'a> {
    pub fn new(root: &'a Path) -> Self {
        Self {
            format: "pixelaudit.analysis/1",
            report_sha256: String::new(),
            summary: Counts::default(),
            cases: BTreeMap::new(),
            locations: BTreeMap::new(),
            audit: crate::audit::Audit::default(),
            trials: crate::diagnostics::Trials::default(),
            changes_sha256: None,
            root,
            used: 0,
            shards: 0,
        }
    }
    pub fn focus(&self, id: &str) -> &Locations {
        static EMPTY: Locations = Locations::new();
        self.locations.get(id).unwrap_or(&EMPTY)
    }
    pub fn attachments(&mut self, bytes: &[u8]) -> Result<Vec<u8>> {
        self.audit.encode(bytes)
    }
    pub fn observe(&mut self, o: &Observation<'_>, retain_profiles: bool) -> Result<()> {
        match o {
            Observation::Finished(obs) => self.trials.record(obs),
            Observation::Audit { stage, marks } => self.audit.record(*stage, *marks),
            Observation::Extra {
                side,
                position,
                stage,
                mark,
            } => self.audit.extra(*side, *position, *stage, *mark),
            Observation::Begin {
                sample, records, ..
            } => {
                self.audit.begin(*records);
                self.audit.source_wh.push(sample.wh);
                self.trials.begin(*records);
                self.cases.insert(sample.id.clone(), BTreeMap::new());
            }
            Observation::Values {
                id,
                stage,
                spatial,
                first,
                nonzero,
                ..
            } => {
                self.audit.measured(*stage, *nonzero, *first);
                if first.is_some() {
                    self.locations
                        .entry((*id).to_owned())
                        .or_default()
                        .insert(stage.name(), Focus::new(*first, spatial));
                }
                if !retain_profiles {
                    return Ok(());
                }
                let bytes = encode(spatial)?;
                let p = if self.used + bytes.len() <= 4 << 20 {
                    self.used += bytes.len();
                    Profile::Inline((*spatial).clone())
                } else {
                    if self.shards == 0 {
                        fs::create_dir(self.root.join("profiles"))?;
                    }
                    self.shards += 1;
                    let file = format!("profiles/{:04}-{}.json", self.shards, stage.name());
                    fs::write(self.root.join(&file), &bytes)?;
                    Profile::Shard {
                        file,
                        sha256: storage::sha(&bytes),
                    }
                };
                self.cases.get_mut(*id).unwrap().insert(stage.name(), p);
            }
        }
        Ok(())
    }
    pub fn save(mut self, r: &Report, report: &[u8]) -> Result<Counts> {
        self.report_sha256 = storage::sha(report);
        self.summary = Counts::from_report(r);
        fs::write(self.root.join("analysis.json"), encode(&self)?)?;
        Ok(self.summary)
    }
}
