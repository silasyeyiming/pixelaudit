use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{fs, path::Path, process::Command};

fn check(actual: &Value, expected: &Value, path: &str) {
    match (actual, expected) {
        (Value::Object(a), Value::Object(e)) => {
            assert_eq!(a.len(), e.len(), "{path}");
            for (k, v) in e {
                check(&a[k], v, &format!("{path}.{k}"));
            }
        }
        (Value::Array(a), Value::Array(e)) => {
            assert_eq!(a.len(), e.len(), "{path}");
            for (i, v) in e.iter().enumerate() {
                check(&a[i], v, &format!("{path}.{i}"));
            }
        }
        (Value::Number(a), Value::Number(e)) => assert!(
            (a.as_f64().unwrap() - e.as_f64().unwrap()).abs() < 1e-12,
            "{path}: {a} vs {e}"
        ),
        _ => assert_eq!(actual, expected, "{path}"),
    }
}
fn hash(p: &Path) -> String {
    format!("{:x}", Sha256::digest(fs::read(p).unwrap()))
}
fn read(p: &Path) -> Value {
    serde_json::from_slice(&fs::read(p).unwrap()).unwrap()
}

#[test]
fn a1_to_a6_real_cli() {
    let dir = tempfile::tempdir().unwrap();
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden");
    let previous = dir.path().join("B-full/report.json");
    for (candidate, mode, exit) in [
        ("B", "full", 1),
        ("C", "full", 0),
        ("D", "input", 1),
        ("D", "full", 2),
        ("E", "full", 2),
    ] {
        let out = dir.path().join(format!("{candidate}-{mode}"));
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_pixelaudit"));
        cmd.current_dir(&root);
        if candidate == "C" {
            cmd.arg("recheck").arg("--previous").arg(&previous);
        } else {
            cmd.arg("compare");
        }
        let res = cmd
            .args([
                "--suite",
                "suite.json",
                "--policy",
                &format!("{mode}.json"),
                "--ref",
                "A",
                "--cand",
                candidate,
                "--json",
                "--no-html",
                "--out",
            ])
            .arg(&out)
            .output()
            .unwrap();
        assert_eq!(
            res.status.code(),
            Some(exit),
            "{}",
            String::from_utf8_lossy(&res.stderr)
        );
        let path = out.join("report.json");
        assert_eq!(res.stdout, fs::read(&path).unwrap());
        assert!(!out.join("index.html").exists());
        let mut expected = read(&root.join(format!("expected/A-{candidate}-{mode}.json")));
        expected["engine_version"] = Value::from(env!("CARGO_PKG_VERSION"));
        check(&read(&path), &expected, candidate);
        if candidate == "C" {
            let mut changes = read(&root.join("expected/B-to-C-changes.json"));
            changes["previous_sha256"] = Value::from(hash(&previous));
            changes["current_sha256"] = Value::from(hash(&path));
            check(&read(&out.join("changes.json")), &changes, "changes");
        }
    }
}
