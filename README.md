# PixelAudit

[简体中文](README.zh-CN.md) · [Releases](https://github.com/silasyeyiming/pixelaudit/releases) · [MIT](LICENSE)

Compare the images and tensors two vision pipelines feed to a model. PixelAudit checks recorded preprocessing stages locally, shows the first observed conflict and flags evidence that still needs collecting.

## Start with what you have

Run one command from a verified **Linux x86_64 or ARM64 GNU** release directory. The binary needs no Rust, Python, network or model for these examples. Use a new output name each time.

| You have | Command | Open |
|---|---|---|
| No data yet | `./pixelaudit demo --preview local -o demo` | `demo/index.html` → **Locate peak** at y=499 |
| Two NPY files, reference first | `./pixelaudit diff ref.npy cand.npy --explain -o input.html` | `input.html` → compare the values and positions |
| A recorded batch | `./pixelaudit compare --batch records -o audit` | `audit/index.html` → check exceptions, missing evidence and a sample |

The demo generates successfully with exit **0**. Its first synthetic comparison intentionally returns **DIFF / 1**. Use `demo/records` in place of `records` for a practice batch. The bundled NPY pair is a separate one-pixel exercise with exit **1**. To check a match, compare `ref.npy` with itself and use a new output path.

Add `--lang en` before or after the command for English. The report has its own language switch. For the offline [interactive example](docs/demo/index.html), download `index.html` from the release and open it locally. **Show RGB** reveals the original colors behind the grayscale diagram. Use `--preview local` only for data you may embed in a report. The default omits full images.

**Building from source?** At the source root run `cargo build --release --locked` with Rust 1.88 or newer and a native linker. Then use the same commands, replacing the two practice filenames with `examples/start/ref.npy` and `examples/start/cand.npy`. The first build may need to download locked dependencies. [Download and rebuild guide](docs/PREVIEW.md)

New automation uses [`--json=2`](docs/JSON.md). For normalized FP32 inputs or NHWC buffers, [declare an explicit policy](docs/POLICY.md).

See [JPEG, FP16 and signed INT8](docs/DEPLOYMENT.md) for format limits and [batch options](docs/PERFORMANCE.md) for memory and repeated capture checks.

![English offline report. One resized image is a pixel shorter. The input has 640 affected pixels with a peak at x=320 and y=499.](docs/images/demo.png)

## Read the result

The [synthetic row example](docs/V6-CASE.md) resizes 1280 × 719 to width 640. Rounding 359.5 to 360 or truncating to 359 changes the first row of bottom padding. The resized shapes prevent direct subtraction. The padded canvases can be compared, and their final RGB inputs differ across one row. No model ran.

- **Values** show exact equality, residuals within tolerance or differences over tolerance. Missing values stay unknown.
- **Rules by side** catch invalid inputs even when both arrays are identical. Two equal arrays filled with −2 have **0 pixels over tolerance** and **both sides outside [0,1]** under the default batch policy. That is **DIFF / 1**.
- **Coverage** lists missing or untested evidence. Read the whole-batch status even if the selected sample passes. `PASS / 0` covers the checked scope. `DIFF / 1` confirms a violation. `INCOMPLETE / 2` can include confirmed differences. `ERROR / 2` provides no valid verdict.

## Use your own project

Capture the actual CPU buffer immediately before inference on both sides. Follow the [Python and C++ example](docs/V7-SOURCE.md) and [capture guide](docs/CAPTURE.md). Compare a batch containing `suite.json`, `policy.json`, `reference/`, `candidate/` and `originals/`. Only run producers you have inspected and are authorized to execute. The [capture scope](docs/V7-CAPTURE.md) records what each program actually returned.

Use [the compatibility guide](docs/COMPATIBILITY.md) for scripting, archive reads and reruns. See [the limits of the evidence](docs/BOUNDARIES.md), [CI checks](docs/CI.md), [channel trials](docs/CHANNEL.md) and [C++ buffer checks](docs/V6-CPP.md). An [optional Agent workflow](docs/AGENT.md) needs a trusted matching CLI. External assistants can transmit context. Keep original data and private reports local.

For startup failures or unexpected results, file an Issue with the CLI version, platform, redacted status and a minimal synthetic reproduction. [Third-party notices](THIRD_PARTY.md)
