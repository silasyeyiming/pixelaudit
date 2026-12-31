//! Optional, synchronous live/2 transport. The child only sees a path for
//! the current case. All receipts, arrays and file checks stay in collected().
use super::*;
use std::sync::{
    Arc, OnceLock,
    atomic::{AtomicBool, Ordering},
};
use std::{
    io::{ErrorKind, Write},
    net::Shutdown,
    os::{fd::OwnedFd, unix::net::UnixStream},
    process::Child,
};

static STOP: OnceLock<Arc<AtomicBool>> = OnceLock::new();
const TICK: Duration = Duration::from_millis(100);

pub(super) fn interrupts() -> Result<()> {
    use signal_hook::{
        consts::{SIGHUP, SIGINT, SIGTERM},
        flag,
    };
    if STOP.get().is_none() {
        let stop = Arc::new(AtomicBool::new(false));
        for sig in [SIGINT, SIGHUP, SIGTERM] {
            flag::register(sig, stop.clone())?;
        }
        STOP.set(stop)
            .map_err(|_| Code::Io.err("重复初始化中断处理"))?;
    }
    check()
}
pub(crate) fn check() -> Result<()> {
    require(
        !STOP.get().is_some_and(|s| s.load(Ordering::Acquire)),
        Code::Io,
        "采集已取消，未发布结果",
    )
}

// Signal handlers only set an atomic flag. Bound every blocking read so
// normal stack unwinding can discard scratch files and reap the entire group.
fn read_until(stream: &mut UnixStream, buf: &mut [u8], end: Instant) -> Result<usize> {
    loop {
        check()?;
        stream.set_read_timeout(Some(remaining(end)?.min(TICK)))?;
        match stream.read(buf) {
            Ok(n) => return Ok(n),
            Err(e)
                if matches!(
                    e.kind(),
                    ErrorKind::TimedOut | ErrorKind::WouldBlock | ErrorKind::Interrupted
                ) =>
            {
                continue;
            }
            Err(e) => return Err(transport(e)),
        }
    }
}
// Keep the leader waitable until the final group cleanup. This prevents
// PID reuse even if its helpers closed stdio and outlived a successful exit.
pub(super) fn reap(child: &mut Child) -> std::io::Result<Option<std::process::ExitStatus>> {
    use rustix::process::{WaitId, WaitIdOptions, waitid};
    let pid = Pid::from_child(child);
    let opts = WaitIdOptions::EXITED | WaitIdOptions::NOHANG | WaitIdOptions::NOWAIT;
    if waitid(WaitId::Pid(pid), opts)?.is_none() {
        return Ok(None);
    }
    if !pid.is_init() {
        match kill_process_group(pid, Signal::KILL) {
            Ok(()) | Err(rustix::io::Errno::SRCH) => (),
            // Darwin returns EPERM when the group consists solely of the
            // already exited leader. There is then no live signal target.
            #[cfg(target_os = "macos")]
            Err(rustix::io::Errno::PERM) => (),
            Err(e) => return Err(e.into()),
        }
    }
    child.wait().map(Some)
}

// A different traversal in a second long-lived process cannot rule out
// calibration cached from the first input. Every witness uses the ordinary
// one-shot ABI, one fresh process per sample, in reverse capture order.
pub(super) fn verification(cases: &[Receipt]) -> Vec<usize> {
    (0..cases.len()).rev().collect()
}

const READY: &str = "READY\tpixelaudit.resident/1\n";
const MAX_FRAME: usize = 4096;
fn timeout() -> crate::error::Error {
    Code::Io
        .err("常驻采集超时")
        .at(crate::error::Failure::CaptureTimeout)
}
fn transport(e: std::io::Error) -> crate::error::Error {
    match e.kind() {
        ErrorKind::TimedOut | ErrorKind::WouldBlock => timeout(),
        _ => Code::Io.err("常驻采集连接中断，丢弃本次记录"),
    }
}
fn remaining(end: Instant) -> Result<Duration> {
    end.checked_duration_since(Instant::now())
        .filter(|n| !n.is_zero())
        .ok_or_else(timeout)
}

pub(super) struct Worker {
    child: Child,
    stream: UnixStream,
    limit: Duration,
    reaped: bool,
}
impl Drop for Worker {
    fn drop(&mut self) {
        if !self.reaped {
            let group = Pid::from_child(&self.child);
            if group.is_init() || kill_process_group(group, Signal::KILL).is_err() {
                let _ = self.child.kill();
            }
            let _ = self.child.wait();
        }
    }
}
impl Worker {
    pub(super) fn start(program: &Path, source: &Source) -> Result<Self> {
        interrupts()?;
        let (stream, producer) = UnixStream::pair()?;
        let limit = Duration::from_secs(source.timeout.into());
        let end = Instant::now() + limit;
        let child = Command::new(program)
            .process_group(0)
            .env("PIXELAUDIT_RESIDENT", "1")
            .env_remove("PIXELAUDIT_CAPTURE_SCOPE")
            .env_remove("PIXELAUDIT_INPUT")
            .env_remove("PIXELAUDIT_OUTPUT")
            .env_remove("PIXELAUDIT_CHALLENGE")
            .env_remove("PIXELAUDIT_CASE")
            .stdin(Stdio::from(OwnedFd::from(producer.try_clone()?)))
            .stdout(Stdio::from(OwnedFd::from(producer)))
            .stderr(if source.quiet {
                Stdio::null()
            } else {
                Stdio::inherit()
            })
            .spawn()?;
        let mut w = Self {
            child,
            stream,
            limit,
            reaped: false,
        };
        w.expect(READY, end)?;
        Ok(w)
    }
    fn expect(&mut self, expected: &str, end: Instant) -> Result<()> {
        let mut response = [0u8; MAX_FRAME];
        let mut used = 0;
        loop {
            let read = read_until(&mut self.stream, &mut response[used..], end)?;
            require(read > 0, Code::Io, "采集器提前关闭或响应过长")?;
            used += read;
            require(
                expected.as_bytes().starts_with(&response[..used]),
                Code::Hash,
                "常驻采集协议、样本序号、摘要或挑战不匹配",
            )?;
            if used == expected.len() {
                return Ok(());
            }
        }
    }
    pub(super) fn request(
        &mut self,
        index: usize,
        sample: &Sample,
        nonce: &str,
        source: &Source,
        input: &Path,
        out: &Path,
    ) -> Result<()> {
        let path = |p: &Path| {
            p.to_str()
                .filter(|s| !s.contains(['\t', '\r', '\n']))
                .map(str::to_owned)
                .ok_or_else(|| Code::UnsafePath.err("常驻采集目录须为单行 UTF-8 路径"))
        };
        let scope = if source.scope.is_some() {
            "input"
        } else {
            "default"
        };
        let header = format!(
            "{}\t{}\t{nonce}\t{}",
            index + 1,
            sample.id,
            sample.source_sha256
        );
        let packet = format!("RUN\t{header}\t{scope}\t{}\t{}\n", path(input)?, path(out)?);
        require(packet.len() <= MAX_FRAME, Code::Limit, "常驻采集路径过长")?;
        let end = Instant::now() + self.limit;
        self.stream.set_write_timeout(Some(self.limit))?;
        self.stream
            .write_all(packet.as_bytes())
            .map_err(transport)?;
        self.expect(&format!("DONE\t{header}\n"), end)
    }
    pub(super) fn finish(mut self) -> Result<()> {
        let end = Instant::now() + self.limit;
        self.stream.shutdown(Shutdown::Write).map_err(transport)?;
        require(
            read_until(&mut self.stream, &mut [0u8; 1], end)? == 0,
            Code::Hash,
            "多余的常驻采集响应",
        )?;
        loop {
            check()?;
            if let Some(status) = reap(&mut self.child)? {
                self.reaped = true;
                return require(status.success(), Code::Io, "常驻采集器退出异常");
            }
            std::thread::sleep(remaining(end)?.min(Duration::from_millis(5)));
        }
    }
}
