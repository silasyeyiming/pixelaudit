//! Run one explicitly chosen, trusted CPU producer for each image. Evidence
//! packages and JSON files never name an executable. Each launch must write
//! new challenge-bound files in its own empty directory.
mod observed;
mod resident;
pub(crate) use resident::check as check_interrupted;
pub(crate) mod space;

use crate::{
    error::{Code, Result, require},
    format::*,
    images,
    npy::Array,
    storage::{self, Output},
};
use clap::Args;
use observed::Inventory;
use rustix::process::{Pid, Signal, kill_process_group};
use serde::{Deserialize, Serialize};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::Read,
    os::unix::{fs::MetadataExt, process::CommandExt},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant},
};

// An optional export request is independent of the comparison policy. Old
// producers can ignore it. Only the verified receipt establishes what arrived.
#[derive(Clone, Copy, clap::ValueEnum, Serialize)]
#[serde(rename_all = "lowercase")]
pub(crate) enum CaptureScope {
    Input,
}

#[derive(Args)]
pub struct Source {
    /// 明确指定要执行的可信程序，不经 shell
    #[arg(long)]
    pub program: PathBuf,
    /// 公开的 producer 声明，缺省时使用采集协议的通用标记
    #[arg(long)]
    pub producer: Option<PathBuf>,
    /// 送入模型的原始物理布局
    #[arg(long, value_enum, default_value = "nchw")]
    pub layout: Layout,
    #[arg(long, value_enum, default_value = "rgb")]
    pub channels: Channels,
    #[arg(long, value_enum, default_value = "bgr")]
    pub image_channels: Channels,
    /// 每张图片的最长运行时间
    #[arg(long,default_value_t=120,value_parser=clap::value_parser!(u32).range(1..=86400))]
    pub timeout: u32,
    #[arg(skip)]
    quiet: bool,
    #[arg(skip)]
    pub(crate) resident: bool,
    #[arg(skip)]
    confirmed: Option<String>,
    #[arg(skip)]
    scope: Option<CaptureScope>,
}
#[derive(Args)]
pub struct Capture {
    /// 仅适用于明确支持 resident/1 协议、确定性且可信的采集器。每端另以独立进程逐图复查，核对状态漂移
    #[arg(long)]
    pub resident: bool,
    #[arg(long)]
    pub suite: PathBuf,
    #[arg(long)]
    pub images: PathBuf,
    #[command(flatten)]
    pub source: Source,
    #[arg(short, long)]
    pub out: PathBuf,
}
impl Source {
    pub(crate) fn quiet(&mut self) {
        self.quiet = true;
    }

    pub fn simple(program: PathBuf, producer: Option<PathBuf>, timeout: u32) -> Self {
        Self {
            program,
            producer,
            timeout,
            quiet: false,
            resident: false,
            confirmed: None,
            scope: None,
            layout: Layout::Nchw,
            channels: Channels::Rgb,
            image_channels: Channels::Bgr,
        }
    }
    fn description(&self) -> Result<Producer> {
        let value = if let Some(path) = &self.producer {
            storage::read_json(path)?.0
        } else {
            Producer {
                name: "local".into(),
                version: "unspecified".into(),
                kind: Kind::Captured,
                platform: format!("{}-{}", std::env::consts::OS, std::env::consts::ARCH),
                entry: "image".into(),
                model_family: "unspecified".into(),
                libraries: vec![format!("pixelaudit={ENGINE}")],
                settings: vec![
                    format!(
                        "channels={}",
                        format!("{:?}", self.channels).to_ascii_uppercase()
                    ),
                    format!(
                        "layout={}",
                        format!("{:?}", self.layout).to_ascii_uppercase()
                    ),
                ],
            }
        };
        value.validate(Kind::Captured)?;
        Ok(value)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Job {
    pub revision: String,
    pub job_id: String,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Receipt {
    pub id: String,
    pub source_sha256: String,
    pub challenge: String,
    pub model_input_sha256: String,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Identity {
    pub suite_sha256: String,
    pub program_sha256: String,
    pub job: Option<Job>,
    pub cases: Vec<Receipt>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resident_check: Option<Receipt>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub resident_replays: Vec<Receipt>,
}
impl Identity {
    const CI_PREFIX: &'static str = "ci-live-";
    const ID_BYTES: usize = 64;

    // Protocol 1 reports can outlive their build.json. Reserve exactly the
    // identifier shape emitted below, not every label sharing its prefix.
    pub fn is_ci_run_id(id: &str) -> bool {
        id.len() == Self::ID_BYTES
            && id.strip_prefix(Self::CI_PREFIX).is_some_and(|suffix| {
                suffix
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            })
    }

    pub fn run_id(&self) -> Result<String> {
        if let Some(check) = &self.resident_check {
            let order = resident::verification(&self.cases);
            let mut seen: BTreeSet<_> = self.cases.iter().map(|r| r.challenge.clone()).collect();
            let mut matches = |c: &Receipt, i: usize| {
                self.cases.get(i).is_some_and(|r| {
                    c.id == r.id
                        && c.source_sha256 == r.source_sha256
                        && c.model_input_sha256 == r.model_input_sha256
                        && valid_hash(&c.challenge)
                        && seen.insert(c.challenge.clone())
                })
            };
            require(
                self.job.is_none()
                    && matches(check, 0)
                    && order.len() == self.resident_replays.len()
                    && self
                        .resident_replays
                        .iter()
                        .zip(order)
                        .all(|(c, i)| matches(c, i)),
                Code::Hash,
                "常驻采集换序复验凭据不匹配",
            )?;
        } else {
            require(
                self.resident_replays.is_empty(),
                Code::Hash,
                "采集复验凭据缺失",
            )?;
        }
        let hash = storage::sha(&storage::json(self)?);
        let prefix = if self.job.is_some() {
            Self::CI_PREFIX
        } else {
            "live-"
        };
        Ok(format!(
            "{prefix}{}",
            &hash[..Self::ID_BYTES - prefix.len()]
        ))
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    pub identity: Identity,
    pub run_sha256: String,
}
fn challenge() -> Result<String> {
    let mut bytes = [0_u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| Code::Io.err("无法创建采集随机标识"))?;
    Ok(storage::sha(&bytes))
}
pub fn fingerprint(path: &Path) -> Result<String> {
    let mut file = storage::open_file(path)?;
    let mut sha = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        sha.update(&buf[..n]);
    }
    Ok(format!("{:x}", sha.finalize()))
}

pub(crate) fn executable(path: &Path, mode: u32) -> bool {
    // A mode bit belonging to another user does not grant the caller access.
    mode & 0o111 != 0 && rustix::fs::access(path, rustix::fs::Access::EXEC_OK).is_ok()
}
pub(crate) fn inputs(images: &Path, suite: &Suite) -> Result<BTreeMap<String, PathBuf>> {
    let mut lookup: BTreeMap<String, Vec<PathBuf>> = BTreeMap::new();
    for path in images::paths(images)? {
        require(
            storage::open_file(&path)?.metadata()?.len() <= MAX_ARRAY as u64,
            Code::Limit,
            "单个图像 超过 256 MiB",
        )?;
        lookup.entry(fingerprint(&path)?).or_default().push(path);
    }
    let mut result = BTreeMap::new();
    for sample in &suite.cases {
        let file = lookup
            .get_mut(&sample.source_sha256)
            .and_then(Vec::pop)
            .ok_or_else(|| Code::SourceMismatch.err(format!("找不到原始图像 · {}", sample.id)))?;
        result.insert(sample.id.clone(), file);
    }
    require(
        lookup.values().all(Vec::is_empty),
        Code::CaseSet,
        "图片目录与套件张数不同",
    )?;
    Ok(result)
}

fn launch(
    program: &Path,
    sample: &Sample,
    nonce: &str,
    work: &Path,
    source: &Source,
) -> Result<()> {
    let start = Instant::now();
    let mut command = Command::new(program);
    const REQUEST: &str = "PIXELAUDIT_CAPTURE_SCOPE";
    // An inherited variable must not narrow a capture, --full or CI job.
    match source.scope {
        Some(CaptureScope::Input) => command.env(REQUEST, "input"),
        None => command.env_remove(REQUEST),
    };
    let mut child = command
        // Isolate this producer and its workers from the caller and other jobs.
        .process_group(0)
        .env_remove("PIXELAUDIT_RESIDENT")
        .env("PIXELAUDIT_INPUT", work.join(sample.input_name()))
        .env("PIXELAUDIT_OUTPUT", work.join("snapshots"))
        .env("PIXELAUDIT_CHALLENGE", nonce)
        .env("PIXELAUDIT_CASE", &sample.id)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(if source.quiet {
            Stdio::null()
        } else {
            Stdio::inherit()
        })
        .spawn()?;
    loop {
        if let Some(status) = resident::reap(&mut child)? {
            return require(
                status.success(),
                Code::Io,
                &format!("{} 采集程序退出异常 · {status}", sample.id),
            );
        }
        if resident::check().is_err()
            || start.elapsed() >= Duration::from_secs(source.timeout.into())
        {
            // The group leader is our own unreaped child, so the PID cannot
            // be reused. Killing only a shell could leave the actual model
            // running and connected to CI's stderr after this timeout.
            let group = Pid::from_child(&child);
            if group.is_init() || kill_process_group(group, Signal::KILL).is_err() {
                let _ = child.kill();
            }
            let _ = child.wait();
            resident::check()?;
            return Err(Code::Io
                .err(format!("{} 采集超时", sample.id))
                .at(crate::error::Failure::CaptureTimeout));
        }
        std::thread::sleep(Duration::from_millis(5));
    }
}
fn members(snapshots: &Path, nonce: &str) -> Result<BTreeSet<String>> {
    require(
        fs::symlink_metadata(snapshots)?.is_dir(),
        Code::UnsafePath,
        "采集目录已被替换",
    )?;
    let mut names = BTreeSet::new();
    for item in fs::read_dir(snapshots)? {
        let item = item?;
        let name = item.file_name();
        let name = name
            .to_str()
            .and_then(|s| s.strip_prefix(nonce))
            .and_then(|s| s.strip_prefix('.'))
            .ok_or_else(|| Code::Hash.err("快照与本次采集标识不符，拒绝旧文件"))?;
        require(
            matches!(
                name,
                "decoded.npy"
                    | "resized.npy"
                    | "letterbox.npy"
                    | "model_input.npy"
                    | "geometry.json"
                    | "quantization.json"
                    | "receipt.txt"
            ),
            Code::Schema,
            "采集程序产生未知文件",
        )?;
        let meta = fs::symlink_metadata(item.path())?;
        require(
            meta.is_file() && meta.nlink() == 1,
            Code::UnsafePath,
            "快照必须是新写入的普通文件",
        )?;
        names.insert(name.to_owned());
    }
    require(
        names.contains("model_input.npy"),
        Code::Missing,
        "程序没有写入本次模型输入",
    )?;
    Ok(names)
}

pub fn run(
    spec: &Path,
    images: &Path,
    source: &Source,
    out: &Path,
    build: Option<(Job, &str)>,
) -> Result<Record> {
    collected(spec, images, source, out, build, None).map(|(record, _)| record)
}

fn collected(
    spec: &Path,
    images: &Path,
    source: &Source,
    out: &Path,
    build: Option<(Job, &str)>,
    pair_mode: Option<Mode>,
) -> Result<(Record, Inventory)> {
    let (mut suite, suite_sha256) =
        storage::read_json::<Suite>(spec).map_err(|e| e.object("--suite"))?;
    suite.validate()?;
    require(
        suite.kind == Kind::Captured,
        Code::Schema,
        "现场采集需要 captured 套件",
    )?;
    suite.cases.sort_by(|a, b| a.id.cmp(&b.id));
    let output = Output::new(out, &[images])?;
    let producer = source.description().map_err(|e| e.object("--producer"))?;
    let program_sha256 = fingerprint(&source.program).map_err(|e| e.object("--program"))?;
    require(
        source
            .confirmed
            .as_ref()
            .is_none_or(|hash| hash == &program_sha256),
        Code::Hash,
        "确认后采集程序发生变化",
    )
    .map_err(|e| e.because(crate::error::Cause::ProgramMismatch))?;
    if let Some((_, expected)) = &build {
        require(
            valid_hash(expected) && expected == &program_sha256,
            Code::Hash,
            "本次采集程序与构建摘要不符",
        )
        .map_err(|e| e.because(crate::error::Cause::ProgramMismatch))?;
    }
    let program = source.program.canonicalize()?;
    let paths = inputs(images, &suite).map_err(|e| e.object("--images"))?;
    let mut identity = Identity {
        program_sha256,
        suite_sha256: suite_sha256.clone(),
        job: build.map(|b| b.0),
        resident_check: None,
        resident_replays: vec![],
        cases: vec![],
    };
    let mut cases = vec![];
    let mut budget = 0u64;
    let mut inventory = Inventory::default();
    let temp_dir = if pair_mode.is_some() {
        space::temporary_directory(images)?
    } else {
        std::env::temp_dir()
    };
    fs::create_dir(output.path().join("data"))?;
    let mut worker = source
        .resident
        .then(|| resident::Worker::start(&program, source))
        .transpose()?;
    let n = suite.cases.len();
    let mut seals = Vec::new();
    let mut verify = Vec::new();
    let mut step = 0;
    loop {
        resident::check()?;
        let replay = step >= n;
        if step == n && source.resident {
            verify = resident::verification(&identity.cases);
        }
        let (index, seq) = if !replay {
            (step, step)
        } else if !source.resident || step > n + verify.len() {
            break;
        } else if step == n {
            (0, n) // same-process drift check
        } else {
            let pos = step - n - 1;
            if let Some(old) = worker.take() {
                old.finish()?;
            }
            (verify[pos], 0)
        };
        step += 1;
        let sample = &suite.cases[index];
        let work = tempfile::Builder::new()
            .prefix("pa-live-")
            .tempdir_in(&temp_dir)?;
        let png = work.path().join(sample.input_name());
        let snapshots = work.path().join("snapshots");
        fs::create_dir(&snapshots)?;
        let source_bytes = {
            let data = storage::bounded(storage::open_file(&paths[&sample.id])?, MAX_ARRAY)?;
            require(
                storage::sha(&data) == sample.source_sha256 && images::matches(sample, &data)?,
                Code::SourceMismatch,
                "原件、尺寸或 JPEG 元数据与套件不同",
            )?;
            fs::write(&png, &data)?;
            data.len() as u64
        };
        let nonce = challenge()?;
        if let Some(worker) = worker.as_mut() {
            worker.request(seq, sample, &nonce, source, &png, &snapshots)?;
        } else {
            launch(&program, sample, &nonce, work.path(), source)?;
        }
        require(
            fingerprint(&png)? == sample.source_sha256,
            Code::SourceMismatch,
            "采集期间输入变更",
        )?;
        let members = members(&snapshots, &nonce)?;
        // Bind every supplied member, including the NPY header. Otherwise
        // an older snapshot with identical payload but different shape can
        // replace the producer's real observation. Order is producer-defined.
        let mut expected = Vec::new();
        let mut receipt = |name: &str, bytes: &[u8]| {
            let prefix = format!("pixelaudit.live/2 {nonce} {} {name} ", sample.id);
            let mut crc = crc32fast::Hasher::new();
            crc.update(prefix.as_bytes());
            crc.update(bytes);
            expected.push(format!("{prefix}{}\n", crc.finalize()).into_bytes());
        };
        let mut geometry_bytes = 0;
        let geometry = if members.contains("geometry.json") {
            let bytes = storage::bounded(
                storage::open_file(&snapshots.join(format!("{nonce}.geometry.json")))?,
                MAX_JSON,
            )?;
            receipt("geometry.json", &bytes);
            geometry_bytes = bytes.len() as u64;
            let g = storage::parse::<Geometry>(&bytes)?;
            require(
                g.valid() && g.evidence == Evidence::Observed,
                Code::GeometryInvalid,
                "仅接受实测几何",
            )?;
            Some(g)
        } else {
            None
        };
        let mut quantization_bytes = 0;
        let quantization = if members.contains("quantization.json") {
            let bytes = storage::bounded(
                storage::open_file(&snapshots.join(format!("{nonce}.quantization.json")))?,
                1024,
            )?;
            receipt("quantization.json", &bytes);
            quantization_bytes = bytes.len() as u64;
            let q = storage::parse::<Quantization>(&bytes)?;
            require(q.valid(), Code::Schema, "INT8 量化 scale 必须为正有限值")?;
            Some(q)
        } else {
            None
        };
        let before = budget;
        let mut read = |stage: Stage| -> Result<Option<Meta>> {
            let name = format!("{}.npy", stage.name());
            if !members.contains(&name) {
                return Ok(None);
            }
            let (layout, channels) = if stage == Stage::ModelInput {
                (source.layout, source.channels)
            } else {
                (Layout::Hwc, source.image_channels)
            };
            let a = Array::open(&snapshots.join(format!("{nonce}.{name}")), Some(layout))?;
            let quantization = if stage == Stage::ModelInput {
                quantization
            } else {
                None
            };
            require(
                quantization.is_none() || a.dtype == Dtype::I8,
                Code::Schema,
                "量化元数据仅适用于 INT8 输入",
            )?;
            receipt(&name, a.file_bytes());
            if !replay {
                budget += a.file_bytes().len() as u64;
            }
            require(budget <= MAX_TOTAL, Code::Limit, "采集超过单端 16 GiB")?;
            let file = format!("data/{index:04}-{name}");
            if !replay {
                output.write(&file, a.file_bytes())?;
            }
            Ok(Some(Meta {
                file,
                sha256: a.hash(),
                shape: a.shape,
                dtype: a.dtype,
                quantization,
                layout,
                channels,
            }))
        };
        let stages = Files {
            decoded: read(Stage::Decoded)?,
            resized: read(Stage::Resized)?,
            letterbox: read(Stage::Letterbox)?,
            model_input: read(Stage::ModelInput)?,
        };
        let path = snapshots.join(format!("{nonce}.receipt.txt"));
        let bytes = storage::bounded(storage::open_file(&path)?, 2048)?;
        let mut lines: Vec<_> = bytes.split_inclusive(|b| *b == b'\n').collect();
        expected.sort_unstable();
        lines.sort_unstable();
        require(
            lines == expected,
            Code::Hash,
            "快照与本次采集回执不符，请核对输出并使用配套的 Live v2 适配器",
        )?;
        let receipt = Receipt {
            id: sample.id.clone(),
            source_sha256: sample.source_sha256.clone(),
            challenge: nonce,
            model_input_sha256: stages
                .model_input
                .as_ref()
                .ok_or_else(|| Code::Missing.err("未捕获模型输入"))?
                .sha256
                .clone(),
        };
        if source.resident {
            let seal = storage::sha(&storage::json(&(&stages, geometry))?);
            if replay {
                require(
                    seals.get(index) == Some(&seal),
                    Code::Hash,
                    "常驻采集重放结果不一致，可能存在状态污染。请用默认逐图进程重新采集",
                )?;
                if step == n + 1 {
                    identity.resident_check = Some(receipt);
                } else {
                    identity.resident_replays.push(receipt);
                }
                continue;
            }
            seals.push(seal);
        }
        if let Some(mode) = pair_mode {
            let npy_bytes = budget - before;
            inventory.add(
                mode,
                &stages,
                geometry.is_some(),
                npy_bytes,
                source_bytes + geometry_bytes + quantization_bytes + npy_bytes + bytes.len() as u64,
            );
        }
        identity.cases.push(receipt);
        cases.push(Trace {
            id: sample.id.clone(),
            source_sha256: sample.source_sha256.clone(),
            geometry,
            stages,
        });
    }
    if let Some(worker) = worker {
        worker.finish()?;
    }
    require(
        fingerprint(&source.program)? == identity.program_sha256,
        Code::Hash,
        "采集过程中程序发生变化",
    )
    .map_err(|e| e.because(crate::error::Cause::ProgramMismatch))?;
    let run = Run {
        schema: 1,
        run_id: identity.run_id()?,
        suite_sha256,
        producer,
        cases,
    };
    let bytes = storage::json(&run)?;
    let record = Record {
        identity,
        run_sha256: storage::sha(&bytes),
    };
    let capture = storage::json(&record)?;
    output.write("capture.json", &capture)?;
    output.write("run.json", &bytes)?;
    output.commit()?;
    inventory.finish(&bytes, &capture);
    inventory.run_sha256.clone_from(&record.run_sha256);
    Ok((record, inventory))
}
#[derive(Args)]
pub struct Pair {
    /// 仅适用于明确支持 resident/1 协议、确定性且可信的采集器。每端另以独立进程逐图复查，核对状态漂移
    #[arg(long)]
    pub resident: bool,
    #[command(flatten)]
    parallel: crate::compare::Parallel,
    /// 采集和报告全部落盘后，输出单条可核查 JSON，省略 HTML
    #[arg(long, value_enum, num_args=0..=1, default_missing_value="1", require_equals=true, conflicts_with = "preview")]
    pub answer: Option<crate::AnswerVersion>,
    /// 采集后输出脱敏的批次分组摘要，省略 HTML
    #[arg(long, conflicts_with_all = ["answer", "preview"])]
    pub summary: bool,
    /// --json=2 同一份现场证据的脱敏分组结果
    #[arg(long, require_equals=true, conflicts_with_all=["summary","answer","preview"], value_parser=clap::value_parser!(u8).range(2..=2))]
    pub json: Option<u8>,
    #[arg(skip)]
    pub confirmed: Option<[String; 2]>,
    #[arg(long)]
    images: PathBuf,
    #[arg(long)]
    ref_program: PathBuf,
    #[arg(long)]
    cand_program: PathBuf,
    #[arg(long)]
    ref_producer: Option<PathBuf>,
    #[arg(long)]
    cand_producer: Option<PathBuf>,
    #[arg(short, long)]
    out: PathBuf,
    #[arg(long, default_value_t = 640)]
    width: usize,
    #[arg(long, default_value_t = 640)]
    height: usize,
    /// 同时要求解码、画布及实测几何，默认只查模型输入
    #[arg(long)]
    full: bool,
    /// 请求生产者只导出最终输入。旧程序可能仍导出全部阶段，实收见 capture-scope.json
    #[arg(long, value_enum, conflicts_with = "full")]
    capture_scope: Option<CaptureScope>,
    #[arg(long,default_value_t=120,value_parser=clap::value_parser!(u32).range(1..=86400))]
    timeout: u32,
    #[arg(long, value_enum, default_value = "none")]
    preview: crate::Preview,
}
impl Pair {
    pub fn run(self) -> Result<u8> {
        crate::require_snapshot_allowed()?;
        storage::check_destination(&self.out, &[&self.images]).map_err(|e| {
            if matches!(e.failure, crate::error::Failure::InputRead) {
                e.object("--images")
            } else {
                e
            }
        })?;
        let target = [self.width, self.height];
        let input_bytes = Capacity::input_file(target).map_err(|e| e.object("target_wh"))?;
        let (plan, capacity, largest_png) =
            images::plan(&self.images, target, !self.full, input_bytes).map_err(|e| {
                if matches!(e.failure, crate::error::Failure::InputRead) {
                    e.object("--images")
                } else {
                    e
                }
            })?;
        if plan.cases.iter().any(|s| s.jpeg.is_some()) && (self.summary || self.answer.is_some()) {
            return Err(crate::machine::unsupported());
        }
        let mode = if self.full { Mode::Full } else { Mode::Input };
        let space = space::Space::plan(
            &self.images,
            largest_png,
            Some(&self.out),
            &plan,
            &capacity,
            mode,
        )?;
        let quiet = self.answer.is_some() || self.summary || self.json.is_some();
        if !quiet {
            if !self.full {
                eprintln!(
                    "仅比较模型输入，{}。定位更早的差异需保留本轮，用相同原件另跑 --full。",
                    if self.capture_scope.is_some() {
                        "已请求仅导出输入，旧程序可能仍导出其他阶段"
                    } else {
                        "未限制生产者导出范围"
                    }
                );
            }
            space.display();
        }
        space.check()?;
        let mut a = Source::simple(self.ref_program, self.ref_producer, self.timeout);
        let mut b = Source::simple(self.cand_program, self.cand_producer, self.timeout);
        // Pin both entries before running either. Re-check independently
        // inside each capture, protecting the second side during the first.
        let preflight = |src: &mut Source, i: usize| -> Result<()> {
            src.description().map_err(|e| {
                e.object(if i == 0 {
                    "--ref-producer"
                } else {
                    "--cand-producer"
                })
            })?;
            let program = if i == 0 {
                "--ref-program"
            } else {
                "--cand-program"
            };
            let sha = fingerprint(&src.program).map_err(|e| e.object(program))?;
            require(
                executable(
                    &src.program,
                    storage::open_file(&src.program)?.metadata()?.mode(),
                ),
                Code::Io,
                "采集入口不可执行",
            )
            .map_err(|e| e.object(program))?;
            require(
                self.confirmed.as_ref().is_none_or(|pins| pins[i] == sha),
                Code::Hash,
                "确认后采集程序发生变化",
            )?;
            src.confirmed = Some(sha);
            src.quiet = quiet;
            src.resident = self.resident;
            src.scope = self.capture_scope;
            Ok(())
        };
        preflight(&mut a, 0).map_err(|e| e.capture("ref"))?;
        preflight(&mut b, 1).map_err(|e| e.capture("cand"))?;
        let root = Output::new(&self.out, &[&self.images])?;
        let spec = root.path().join("spec");
        images::publish(
            Output::new(&spec, &[&self.images])?,
            plan,
            capacity,
            !self.full,
        )?;
        let suite = spec.join("suite.json");
        let reference = root.path().join("ref");
        let candidate = root.path().join("cand");
        let (ref_record, ref_actual) =
            collected(&suite, &self.images, &a, &reference, None, Some(mode))
                .map_err(|e| e.capture("ref"))?;
        let (cand_record, cand_actual) =
            collected(&suite, &self.images, &b, &candidate, None, Some(mode))
                .map_err(|e| e.capture("cand"))?;
        let inventory = json!({
            "format": "pixelaudit.capture-scope/1", "mode": mode,
            "suite_sha256": ref_record.identity.suite_sha256,
            "capture_scope": self.capture_scope, "space": space,
            "ref":ref_actual, "cand":cand_actual,
        });
        root.write("capture-scope.json", &storage::json(&inventory)?)?;
        if !quiet {
            ref_actual.display("参考", mode);
            cand_actual.display("候选", mode);
        }
        let records = [ref_record, cand_record];
        let compare = crate::Compare {
            parallel: self.parallel,
            answer: self.answer,
            summary: self.summary,
            handoff: false,
            suite: Some(suite),
            policy: Some(spec.join(if self.full { "full.json" } else { "input.json" })),
            reference: Some(reference),
            candidate: Some(candidate),
            batch: None,
            originals: None,
            out: root.path().join("report"),
            json: self.json.map(Some),
            agent: false,
            explain: false,
            sample: None,
            confirmed: None,
            no_html: false,
            preview: self.preview,
            preview_budget_mib: None,
            preview_case: None,
        };
        crate::prepare_compare(
            compare,
            None,
            None,
            Some((self.out.join("report"), records)),
        )?
        .publish(Some(root))
    }
}
