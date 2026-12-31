//! A bounded window owns at most one sample per worker. Workers borrow the
//! validated directory descriptors. Observation replay is strictly serial.
//! No second file reads, parallel reductions, or reordering of ties.
use super::*;
use crate::{diagnostics::Finished, spatial::Spatial};
use std::{fs, thread};

const MIB: u64 = 1024 * 1024;
#[derive(clap::Args, Clone, Copy, Debug)]
pub struct Parallel {
    /// 同时处理的样本数上限。默认逐张，实际在途量还受内存估算约束
    #[arg(long,default_value_t=1,value_parser=clap::value_parser!(u8).range(1..=64))]
    workers: u8,
    /// 在途样本内存预算 (MiB)，不包含模型、采集程序、最终报告与预览
    #[arg(long,value_parser=clap::value_parser!(u32).range(1..=65536))]
    memory_mib: Option<u32>,
}
impl Default for Parallel {
    fn default() -> Self {
        Self {
            workers: 1,
            memory_mib: None,
        }
    }
}

fn available() -> u64 {
    // Bound new allocations conservatively even in restricted containers.
    let read = |path: &str| fs::read_to_string(path).ok()?.trim().parse::<u64>().ok();
    let mut free = fs::read_to_string("/proc/meminfo")
        .ok()
        .and_then(|s| {
            s.lines().find_map(|l| {
                l.strip_prefix("MemAvailable:")
                    .and_then(|v| v.split_whitespace().next()?.parse::<u64>().ok())
            })
        })
        .map(|k| k.saturating_mul(1024))
        .unwrap_or(1024 * MIB);
    for (cap, used) in [
        ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
        (
            "/sys/fs/cgroup/memory/memory.limit_in_bytes",
            "/sys/fs/cgroup/memory/memory.usage_in_bytes",
        ),
    ] {
        if let (Some(c), Some(u)) = (read(cap), read(used)) {
            free = free.min(c.saturating_sub(u));
        }
    }
    free / 2
}
impl Parallel {
    fn bound(self, suite: &Suite, a: &Side, b: &Side) -> Result<usize> {
        if self.workers == 1 && self.memory_mib.is_none() {
            return Ok(1);
        }
        // One full pair of traces, including optional/skipped attachments,
        // plus header space, exact P99.9 tails, scanline working sets and stack.
        let mut cost = 0u64;
        for s in &suite.cases {
            let mut bytes = 0_u64;
            for side in [a, b] {
                if let Some(trace) = side.cases.get(&s.id) {
                    for meta in STAGES.into_iter().filter_map(|k| trace.stages.get(k)) {
                        bytes += npy::byte_count(&meta.shape, meta.dtype)? as u64 + 65546;
                    }
                }
            }
            cost = cost.max(bytes + bytes.div_ceil(32) + 16 * MIB);
        }
        let budget = self
            .memory_mib
            .map(|v| u64::from(v) * MIB)
            .unwrap_or(1024 * MIB)
            .min(available());
        let limit = (budget / cost.max(1)) as usize;
        require(
            limit > 0,
            Code::Limit,
            "单个样本超过在途内存预算。请减少输入尺寸、调整 --memory-mib 或使用默认串行路径",
        )?;
        Ok(usize::from(self.workers).min(suite.cases.len()).min(limit))
    }
}

type Point = Option<[usize; 3]>;
enum Event {
    Audit(Stage, [Mark; 2]),
    Values {
        stage: Stage,
        arrays: [Array; 2],
        channels: [Channels; 2],
        first: Point,
        nonzero: usize,
        peak: Point,
        anomaly: bool,
        spatial: Spatial,
    },
    Finish {
        stage: Stage,
        resize_gap: bool,
        arrays: [Option<Array>; 2],
        geometry: [Option<Geometry>; 2],
    },
}
impl Event {
    fn save(o: Observation<'_>) -> Result<Self> {
        Ok(match o {
            Observation::Audit { stage, marks } => Self::Audit(stage, marks),
            Observation::Values {
                stage,
                left,
                right,
                channels,
                first,
                nonzero,
                peak,
                anomaly,
                spatial,
                ..
            } => Self::Values {
                stage,
                arrays: [left.clone(), right.clone()],
                channels,
                first,
                nonzero,
                peak,
                anomaly,
                spatial: spatial.clone(),
            },
            Observation::Finished(f) => Self::Finish {
                stage: f.stage,
                resize_gap: f.resize_gap,
                arrays: f.arrays.map(|x| x.cloned()),
                geometry: f.geometry,
            },
            _ => return Err(Code::Io.err("unexpected sample observation")),
        })
    }
    fn replay(
        &self,
        case: &CaseResult,
        policy: &Policy,
        observe: &mut impl FnMut(Observation<'_>) -> Result<()>,
    ) -> Result<()> {
        observe(match self {
            Self::Audit(stage, marks) => Observation::Audit {
                stage: *stage,
                marks: *marks,
            },
            Self::Values {
                stage,
                arrays,
                channels,
                first,
                nonzero,
                peak,
                anomaly,
                spatial,
            } => Observation::Values {
                id: &case.id,
                stage: *stage,
                left: &arrays[0],
                right: &arrays[1],
                channels: *channels,
                first: *first,
                nonzero: *nonzero,
                peak: *peak,
                anomaly: *anomaly,
                spatial,
            },
            Self::Finish {
                stage,
                resize_gap,
                arrays,
                geometry,
            } => Observation::Finished(Finished {
                stage: *stage,
                resize_gap: *resize_gap,
                result: case.stages.get(*stage),
                arrays: [arrays[0].as_ref(), arrays[1].as_ref()],
                geometry: *geometry,
                policy,
            }),
        })
    }
}

fn emit(log: String) {
    use std::io::Write;
    if !log.is_empty() {
        let _ = std::io::stderr().write_all(log.as_bytes());
    }
}

pub(super) struct Inputs<'a> {
    pub a: &'a Side,
    pub b: &'a Side,
    pub suite: &'a Suite,
    pub policy: &'a Policy,
    pub prove_capacity: bool,
    pub redact_logs: bool,
}
impl Inputs<'_> {
    pub(super) fn run(
        &self,
        settings: Parallel,
        invalid: impl Fn(usize) -> bool,
        observe: &mut impl FnMut(Observation<'_>) -> Result<()>,
    ) -> Result<Vec<CaseResult>> {
        let count = self.suite.cases.len();
        let width = settings.bound(self.suite, self.a, self.b)?;
        let mut cases = Vec::with_capacity(count);
        let pair = |index: usize| {
            let sample = &self.suite.cases[index];
            Pair {
                left: Record::new(self.a, sample, self.redact_logs),
                right: Record::new(self.b, sample, self.redact_logs),
                policy: self.policy,
                sample,
                prove_capacity: self.prove_capacity,
                original_invalid: invalid(index),
            }
        };
        let begin = |index: usize| {
            let s = &self.suite.cases[index];
            Observation::Begin {
                index,
                total: count,
                sample: s,
                records: [self.a.cases.get(&s.id), self.b.cases.get(&s.id)],
            }
        };
        if width == 1 {
            for index in 0..count {
                observe(begin(index))?;
                let mut log = String::new();
                let result = pair(index).run(&mut log, observe);
                emit(log);
                cases.push(result?);
            }
        } else {
            for offset in (0..count).step_by(width) {
                thread::scope(|scope| -> Result<()> {
                    let mut handles = Vec::new();
                    for index in offset..count.min(offset + width) {
                        let p = pair(index);
                        handles.push(thread::Builder::new().spawn_scoped(
                            scope,
                            move || -> Result<_> {
                                let mut events = Vec::with_capacity(10);
                                let mut log = String::new();
                                let case = p.run(&mut log, &mut |o| {
                                    events.push(Event::save(o)?);
                                    Ok(())
                                });
                                Ok((case, events, log))
                            },
                        )?);
                    }
                    for (i, h) in handles.into_iter().enumerate() {
                        let (case, events, log) = h
                            .join()
                            .map_err(|_| Code::Io.err("sample worker failed"))??;
                        observe(begin(offset + i))?;
                        emit(log);
                        let case = case?;
                        for e in events {
                            e.replay(&case, self.policy, observe)?;
                        }
                        cases.push(case);
                    }
                    Ok(())
                })?;
            }
        }
        Ok(cases)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn default_is_serial_and_bounded() {
        assert_eq!(Parallel::default().workers, 1);
        assert!(Parallel::default().memory_mib.is_none());
    }
}
