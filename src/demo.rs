use crate::{
    compare,
    error::{Code, Result},
    html::{self, Preview, View},
    storage::{self, Output},
};
use flate2::read::ZlibDecoder;
use std::{fs, io::Read, path::Path};

const FILES: &[(&str, &[u8])] = include!(concat!(env!("OUT_DIR"), "/fixtures.rs"));

pub fn run(out: &Path, local: bool, explain: bool, guided: bool) -> Result<()> {
    let root = Output::new(out, &[])?;
    let data = root.path().join("evidence");
    for &(name, packed) in FILES {
        let mut bytes = vec![];
        ZlibDecoder::new(packed).read_to_end(&mut bytes)?;
        let file = data.join(name);
        fs::create_dir_all(file.parent().unwrap())?;
        fs::write(file, bytes)?;
    }
    let mut views = vec![];
    let mut first = None;
    for (name, mode) in [
        ("B", "full"),
        ("D", "input"),
        ("C", "full"),
        ("E", "full"),
        ("D", "full"),
    ] {
        let dest = root.path().join(format!("A-{name}-{mode}"));
        fs::create_dir(&dest)?;
        let mut analysis = crate::analysis::Index::new(&dest);
        analysis.trials.configure(explain, guided);
        let mut preview = Preview::new(local);
        let r = compare::compare(
            &data.join("suite.json"),
            &data.join(format!("{mode}.json")),
            &data.join("A"),
            &data.join(name),
            compare::Options::default(),
            |o| {
                analysis.observe(&o, true)?;
                preview.observe(o);
                Ok(())
            },
        )?;
        first.get_or_insert(r.status);
        let bytes = storage::json(&r)?;
        fs::write(dest.join("report.json"), &bytes)?;
        let changes = if name == "C" {
            let (old, hash) = storage::read_json(&root.path().join("A-B-full/report.json"))?;
            let changes = r.changes_from(&old, hash, storage::sha(&bytes))?;
            let encoded = storage::json(&changes)?;
            analysis.changes_sha256 = Some(storage::sha(&encoded));
            fs::write(dest.join("changes.json"), encoded)?;
            Some(changes)
        } else {
            None
        };
        let command = if changes.is_some() {
            "recheck"
        } else {
            "compare"
        };
        fs::write(dest.join("attachments.json"), analysis.attachments(&bytes)?)?;
        if let Some(detail) = analysis.trials.finish(&r, &bytes)? {
            fs::write(dest.join("explain.json"), detail)?;
        }
        let handoffs = crate::agent::handoffs(&r, changes.as_ref(), &analysis);
        let summary =
            crate::agent::project(command, &r, &bytes, changes.as_ref(), false, &analysis);
        let view = View::project(
            &r,
            &bytes,
            changes,
            preview,
            summary,
            handoffs,
            analysis.trials.doc.take(),
        )?;
        analysis.save(&r, &bytes)?;
        views.push(view);
    }
    let first = first.ok_or_else(|| Code::Missing.err("没有教学样本"))?;
    root.write("index.html", html::render(&views)?.as_bytes())?;
    root.commit()?;
    eprintln!(
        "已生成 {} 份合成报告（生成成功 0）· {}",
        views.len(),
        out.join("index.html").display()
    );
    let verdict = match first {
        crate::report::Status::Diff => "检测到差异",
        crate::report::Status::Pass => "本次通过",
        _ => "证据不足",
    };
    eprintln!("首例{verdict}（{} / {}）。", first.name(), first.exit());
    Ok(())
}
