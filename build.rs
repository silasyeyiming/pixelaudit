// Ship the original public synthetic evidence in the executable, without
// embedding any expected verdict or requiring the source tree at runtime.
use flate2::{Compression, write::ZlibEncoder};
use std::{env, fs, io::Write, path::PathBuf};
fn main() {
    let base = PathBuf::from("tests/golden");
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let mut files: Vec<String> = ["suite.json", "full.json", "input.json", "bands-719.png"]
        .into_iter()
        .map(String::from)
        .collect();
    for name in ["A", "B", "C", "D", "E"] {
        files.push(format!("{name}/run.json"));
        for item in fs::read_dir(base.join(name).join("data")).unwrap() {
            let path = item.unwrap().path();
            if path.extension().is_some_and(|ext| ext == "npy") {
                let leaf = path.file_name().unwrap().to_str().unwrap();
                assert!(matches!(
                    leaf,
                    "decoded.npy" | "resized.npy" | "letterbox.npy" | "model_input.npy"
                ));
                files.push(format!("{name}/data/{leaf}"));
            }
        }
    }
    files.sort();
    let mut index = String::from("&[\n");
    for (n, name) in files.iter().enumerate() {
        let input = base.join(name);
        println!("cargo:rerun-if-changed={}", input.display());
        let mut enc = ZlibEncoder::new(Vec::new(), Compression::fast());
        enc.write_all(&fs::read(&input).unwrap()).unwrap();
        fs::write(out.join(format!("{n}.z")), enc.finish().unwrap()).unwrap();
        index.push_str(&format!(r#"("{name}", include_bytes!("{n}.z") as &[u8]),"#));
    }
    fs::write(out.join("fixtures.rs"), index + "]").unwrap();
}
