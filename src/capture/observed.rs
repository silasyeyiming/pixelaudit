//! This inventory describes the members accepted by the live verifier.
//! It is outside the report and does not change comparison or CI semantics.
use crate::format::{Files, Mode, STAGES, Stage};
use serde::Serialize;

#[derive(Serialize)]
struct Case {
    sample: usize,
    received: Vec<Stage>,
    geometry: bool,
    missing_required: Vec<&'static str>,
    npy_files: usize,
    npy_bytes: u64,
    temporary_files: usize,
    temporary_bytes: u64,
}

#[derive(Default, Serialize)]
pub(super) struct Inventory {
    pub(super) run_sha256: String,
    npy_files: usize,
    npy_bytes: u64,
    stored_files: usize,
    stored_bytes: u64,
    temporary_files: usize,
    temporary_bytes: u64,
    peak_temporary_bytes: u64,
    cases_with_extra_exports: usize,
    cases: Vec<Case>,
}

impl Inventory {
    pub(super) fn add(
        &mut self,
        mode: Mode,
        stages: &Files,
        geometry: bool,
        npy_bytes: u64,
        temporary_bytes: u64,
    ) {
        let received: Vec<_> = STAGES
            .into_iter()
            .filter(|&s| stages.get(s).is_some())
            .collect();
        let mut missing_required: Vec<_> = STAGES
            .into_iter()
            .filter(|&s| s.active(mode) && s != Stage::Resized && stages.get(s).is_none())
            .map(Stage::name)
            .collect();
        if mode == Mode::Full && !geometry {
            missing_required.push("geometry");
        }
        let npy_files = received.len();
        // One original, one receipt, plus any measured geometry and
        // challenge-bound quantization declaration.
        let quantized = stages
            .model_input
            .as_ref()
            .is_some_and(|m| m.quantization.is_some());
        let temporary_files = npy_files + 2 + usize::from(geometry) + usize::from(quantized);
        if mode == Mode::Input && (npy_files > 1 || geometry) {
            self.cases_with_extra_exports += 1;
        }
        self.npy_files += npy_files;
        self.npy_bytes += npy_bytes;
        self.temporary_files += temporary_files;
        self.temporary_bytes += temporary_bytes;
        self.peak_temporary_bytes = self.peak_temporary_bytes.max(temporary_bytes);
        self.cases.push(Case {
            sample: self.cases.len() + 1,
            received,
            geometry,
            missing_required,
            npy_files,
            npy_bytes,
            temporary_files,
            temporary_bytes,
        });
    }

    pub(super) fn finish(&mut self, run: &[u8], capture: &[u8]) {
        self.stored_files = self.npy_files + 2;
        self.stored_bytes = self.npy_bytes + run.len() as u64 + capture.len() as u64;
    }

    pub(super) fn display(&self, side: &str, mode: Mode) {
        eprintln!(
            "{side}实收 NPY {} 件，{} 字节。临时原件、快照和回执合计 {} 字节。",
            self.npy_files, self.npy_bytes, self.temporary_bytes,
        );
        if mode == Mode::Input && self.cases_with_extra_exports > 0 {
            eprintln!(
                "{} 例另交输入以外的材料，已核回执。",
                self.cases_with_extra_exports
            );
        }
    }
}
