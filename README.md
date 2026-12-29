# Python works. C++ disagrees. Check what reaches the model.

**PixelAudit** compares vision preprocessing records on your machine. Inspect row 499, see where padding starts, then check the result of a second run.

![PixelAudit concept illustration. A single illuminated row crosses a graphite pixel array.](docs/images/cover-en.png)

[Inspect row 499](docs/images/demo.png)　·　[Follow the four steps](docs/images/steps-en.png)

Gray levels identify regions. Open `docs/demo/index.html` and select **Show RGB** to check the original colors.

Choose English in the offline demo to inspect the mismatch, rerun and missing input without installing anything.

Two Python implementations simulate different rounding rules. Resizing 1280 × 719 to width 640 gives a height of 359.5. One implementation rounds to 360 and the other truncates to 359. The resized shapes differ, so the first measurable difference is on the padded canvas. The model inputs differ at 640 pixels in just one row. The peak is at `[320,499,0]` in `[x,y,channel]` order. No model ran in this example.

[简体中文](README.zh-CN.md) · [Reproduce the synthetic case](docs/V6-CASE.md) · [Preview notes](docs/PREVIEW.md)

## Have both input tensors?

From the source root, use Rust 1.88 or newer and a native linker. Build once, then try a **separate small practice pair**. The reference goes first.

```sh
cargo build --release --locked
./pixelaudit diff examples/start/ref.npy examples/start/cand.npy --explain -o input.html
```

For your own arrays, use a fresh output name. If you have a trusted CLI bundle, the same practice files are also available at the bundle root.

```sh
./pixelaudit diff ref.npy cand.npy --explain -o my-input.html
```

Open `input.html` for the source exercise or `my-input.html` for the second command. Exit **1** means the comparison found a difference. The bundled practice pair differs at one pixel in three channels. Compare `ref.npy` with itself using `-o same.html` for a matching control. If a file exists, keep it and use `-o input-new.html`. See [build requirements](#build-from-source). [Practice files and generator](examples/start/README.md)

- Use NPY 1.0, C order, one three-channel image, HWC / NCHW / NHWC, uint8 or little-endian float32. If ambiguous, verify the actual axes and pass `--layout`. Quote spaces and prefix a leading dash with `./`.
- Both tolerances default to zero for `diff`. The 640 × 640 example uses `atol=1e-6` and `rtol=0`. Bare tensors cannot establish provenance, color order or the cause of a difference.
- The report omits full images by default. Use `--preview local` only with permission to embed pixels, subject to the preview budget. Keep the whole file private.

## See the staged example

```sh
./pixelaudit demo --preview local -o demo
```

Open `demo/index.html`. Exit **0** means the demo was created. Its first comparison deliberately shows **DIFF / 1**. Choose `-o demo-new` if the directory exists. The interactive report starts on the model input and absolute difference for the demo. An ordinary report keeps its original stage selection. For read-only verification, first create an ordinary comparison from `demo/evidence`. Demo subfolders lack a complete review index.

## Choose a route

Run `./pixelaudit guide start --english` for the same entries offline. Start a new directory for each write. Replace example paths with trusted local paths.

| Materials | Command | Expect | Output | Recovery |
|---|---|---|---|---|
| records containing suite.json, policy.json, reference/, candidate/ and originals/ | `./pixelaudit compare --batch records -o audit` | Exit 0 for pass, 1 for differences, 2 for missing evidence or an error. Check status and scope. | audit/index.html and audit/report.json | Restore missing files from the same batch. If occupied, use -o audit-new. |
| The same batch, to find outliers first | `./pixelaudit compare --batch records --summary -o compact` | Check operation_status, verdict and remaining groups. Keep review_sha256. | JSON on stdout and the compact/ archive, no HTML | Restore missing attachments. For a page, run plain compare in a fresh output directory. |
| An existing complete audit directory | `./pixelaudit inspect audit --summary` | read_status=OK confirms the read. The original verdict sets the exit code. | Read-only JSON on stdout, no new files | Use the one-based report position. Pass the first review_sha256 to --expect. If it differs, retrieve the matching archive. |
| Prior candidate previous and new records using the same reference and policy | `./pixelaudit recheck --previous-run previous --batch records -o after` | Recompute the prior run and compare changes. The current status sets exit 0, 1 or 2. | after/index.html and after/changes.json | Read with inspect after --summary --previous after/previous.json. Across engine versions recompute from the original records. |
| Source only, locate the Python and C++17 CPU buffers right before inference | `./pixelaudit guide connect` | Read the wiring instructions and exit. Only after authorization, verify both executables and hashes before typing RUN. | Terminal guidance. Authorized capture writes report/index.html and capture-scope.json in the chosen directory | Without authorization enter q to cancel. Rewire only in a permitted copy. |

A comparison can return **PASS / 0** within the checked scope, **DIFF / 1** for a confirmed violation, **INCOMPLETE / 2** for gaps or **ERROR / 2** when the operation fails. Check the status. A batch can contain both missing evidence and confirmed differences, even in one sample. A successful read retains the original business code. A missing measurement stays unknown.

The aligned rerun passes for this synthetic example only. If the final input is missing, collect it again. Even identical inputs can lead to different boxes when the inverse coordinate mapping is wrong. Check the model output, postprocessing and business regression separately.

## Find a rare pattern

For the compact run above, inspect the JSON first. Check the batch decision and errors before looking at the groups. The first group can represent a single unusual sample. Use the one-based report position (ordered by sample ID, possibly different from the suite listing) and the returned `review_sha256` with `./pixelaudit inspect compact --summary --sample "$N" --expect "$PIN"`. A trusted independent pin is required to verify the source. [Summary fields and references](docs/V7-SUMMARY.md)

Use the ordinary comparison above for `audit/index.html`. The group list hides sample IDs by default. The file itself may still contain sensitive information. A shared pattern describes matching observations only. It cannot establish a shared cause or identical spatial distribution.

For a recheck archive, supply `--previous after/previous.json` when reading `after`. A SHA-256 returned locally binds subsequent reads to that file. Authenticate the source separately using a trusted independent digest. An earlier report alone requires the same engine. Preserve both sets of records to rebuild with one version.

## Start with source code

Use [the Python and C++ consumer example](docs/V7-SOURCE.md) to record the CPU tensor immediately before model execution. `./pixelaudit guide connect` shows the two hooks before asking for programs and authorization. With trusted instrumented producers, `pair --capture-scope input` requests only the model inputs. Check [what each side actually wrote](docs/V7-CAPTURE.md) in `capture-scope.json`. Use [the reviewed practice patch](examples/start/README.md) only in a copy of the teaching project. `guide pair` checks inputs but leaves producer exports unrestricted. `guide connect` requests inputs only. Older producers can still save intermediate images. Confirm both producers’ behavior before authorization. Direct `pair` launches both programs. Verify authorization before use and rerun the business check after a fix.

## Check the evidence behind a verdict

If the material is unclear, run `./pixelaudit preflight compare --batch records --answer=3` to check a batch without launching any producers. For a per-stage view, use `./pixelaudit compare --batch records --answer=3 -o details`. Read the [stage facts and migration guide](docs/ANSWER3.md). Two identical model inputs can both violate the allowed range. An early mismatch can coexist with matching final inputs.

For a local example with an independent recomputation, see [the 640-pixel row](docs/V6-CASE.md). Also available are [channel residuals](docs/CHANNEL.md), [CPU buffer checks](docs/V6-CPP.md) and [build-bound CI recovery](docs/CI.md).

## Ask a coding Agent

> Use local PixelAudit to check the two records I specify. Report the verdict, evidence location, gaps and next step. Write new reports only to the empty directory I designate. Ask before running producers, editing the project or uploading data.

For the compatible answer/2 interface use `./pixelaudit compare --batch records --answer=2 -o audit`. To read an existing report use `./pixelaudit inspect audit --answer=2`. Keep a trusted project script when the task calls for independent verification. The [optional SKILL.md](skills/pixelaudit/SKILL.md) can be read once in your session. A standalone file, a Skill ZIP and an offline bundle are packaging options. Each requires a trusted matching CLI. The tool does not install skills or change global configuration. [Agent workflow](docs/AGENT.md)

Extract the separate Skill ZIP into a fresh `skills/` directory. The result is `skills/pixelaudit/SKILL.md`, as in the offline bundle. Extracting beside the executable would cause a name conflict with the `pixelaudit/` folder.

A repair is a separate request. Agree on permitted files, scope and verification first. Do not change the policy or the supplied evidence to obtain a pass.

## Build from source

In a fresh source directory use Rust 1.88 or newer, Cargo and a native linker. This is the declared minimum. See [preview notes](docs/PREVIEW.md) for tested environments. The first build may need network access for locked dependencies.

```sh
cargo build --release --locked
./target/release/pixelaudit --version
./pixelaudit demo --preview local -o demo
```

Expect `pixelaudit 0.1.0`. Rebuild after changing source. In a source checkout, `scripts/public_test.sh` runs format checks, Clippy, Rust and Python tests, a synthetic demo and a smoke test. See `tests/requirements.txt` and the public CI workflow for development dependencies. The separate [live CI example](.github/workflows/pixelaudit.yml) requires the actual checked-out revision and a trusted build.

## Scope, privacy and feedback

- The formal comparison targets static RGB8 PNGs, CPU single-image preprocessing and C-order NPY v1.0. The model input contract is RGB, NCHW, FP32 in [0,1]. The image stages use BGR, HWC, uint8. There is no model accuracy assessment. Use a modern browser with JavaScript and `DecompressionStream` enabled for local reports.
- Read older archives with their trusted original CLI or rebuild both runs from raw records using the same new engine. Do not edit version fields. The legacy bare `--answer` still selects `pixelaudit.answer/1`.
- This preview targets macOS arm64 for the offline binary. No native Linux or Windows binary support is claimed. If startup fails, check `uname -sm`, executable permissions and a trusted package checksum. Do not disable system protections.
- The CLI has no telemetry. Reports may contain IDs, hashes and measured values. `--preview local` embeds pixels. Capture saves raw arrays. A connected Agent may send context outside your machine. Share only approved, redacted evidence.
- In the repository’s Issues section, choose startup, unexpected result or workflow feedback. Include the CLI version, platform, operation, redacted status and a minimal synthetic reproducer. Keep photos, model files, raw arrays, full output folders, internal paths and secrets private.

PixelAudit is licensed under the [MIT License](LICENSE). See [third-party notices](THIRD_PARTY.md).

If you want to find this check again during your next investigation, you can star the repository on GitHub.
