# PixelAudit 0.1.0 · Technical preview

[MIT license](../LICENSE) · [Offline interactive example](demo/index.html) · [Third-party components](../THIRD_PARTY.md)

From the source root, run `cargo build --release --locked`, then `./pixelaudit diff examples/start/ref.npy examples/start/cand.npy --explain -o input.html`. Use the shorter paths below only inside an unpacked CLI bundle. Binary builds and optional files are listed here for reference. Check the actual release assets for availability.

## First local check

View the [enlarged row](images/steps-en.png) or [中文图解](images/steps-zh.png). To try a separate, smaller example in the verified extracted bundle, run `./pixelaudit diff ref.npy cand.npy --explain -o input.html`. Use a fresh name. Exit 1 is expected. The output documents a one-pixel difference across three channels. The default report omits full images. `./pixelaudit guide start --english` lists the other routes.

## 本地试用

在可信解包目录运行 `./pixelaudit diff ref.npy cand.npy --explain -o input.html`，打开 `input.html`。这个较小的练习预期退出码 1，有 1 个像素的 3 个通道不同。重名换新文件。默认报告不嵌入整图。`./pixelaudit guide start` 列出其他入口。程序面向 macOS arm64，仅本地临时签名，未经公证。实际可下载的文件以发行清单为准。源码用户请先编译，并给练习文件名加上 `examples/start/` 前缀。

## Release notes

PixelAudit checks Python and C++ vision preprocessing records locally. It separates confirmed differences from missing evidence, shows the earliest observed discrepancy and helps reviewers check a fix against prior records. The first comparison of the synthetic color-band demo shows a one-row difference on otherwise equal-size canvases.

- [Grouped summaries](V7-SUMMARY.md) show both the batch decision and observed patterns. Use `compare --batch records --summary -o audit`, then check a representative with its pinned `sample_argv`. The offline page can open a member in original report order.
- The [consumer example](V7-SOURCE.md) starts from two programs with no hooks. [Input-only capture](V7-CAPTURE.md) records the request separately from what was actually received. Older programs can still emit every stage. Producers remain isolated per image.
- The [strict CI example](CI.md) checks the preapproved report, build and declared changes before starting producers. It covers one transition. It does not authenticate a complete lineage.
- Use `compare --batch records --answer=2 -o audit` for a compact, redacted result. Use `inspect audit --answer=2 --sample 1` for one sample in report order.
- Recomputing a prior candidate can show both recorded declarations. An old same-version report alone cannot supply unrecorded values. `inspect` checks an archive and does not attest to a current deployment build.
- Existing bare `--answer` still selects version 1. For older result bundles, use their trusted original CLI locally or rebuild both runs from original records using one engine. Never edit a version to force acceptance.
- A trusted project-specific script may still be useful, particularly for independent or repeated checks. This preview makes no general claim about time savings.

[English quick start](../README.md) · [中文快速开始](../README.zh-CN.md) · [Reading the evidence](ANSWER.md) · [Capturing both sides](CAPTURE.md)

### Stage evidence

`--answer=3` adds per-stage values, rule checks, coverage, issue history and recovery messages through an explicit [new contract](ANSWER3.md). A zero numerical difference does not override a range violation. A channel permutation with a smaller residual is a diagnostic observation. This version abstains from recommending an order. `preflight` checks materials without starting producers. No new production dtype, normalization policy or JPEG verification is enabled.

## Choosing a local artifact

| Item | Intended use |
|---|---|
| macOS arm64 archive | CLI, a tiny practice pair, built-in demo, start instructions and dependency notices |
| macOS arm64 offline bundle | CLI plus bilingual instructions, optional Skill, contracts, workflows and examples |
| Source archive | Reviewed source tree, Cargo lock file, public tests, scripts and synthetic test vectors |
| `SKILL.md` or Skill ZIP | Manual reading in this session, with a trusted matching CLI. No automatic installation |
| Any Linux x86_64 musl cross-build | Internal compatibility check only. No native qualification. Omit it from a public binary release |

Compare the chosen archive against an independently obtained digest before use. On macOS, use `shasum -a 256` with the file name. `SHA256SUMS` lists the artifacts. A second checksum list inside each CLI archive covers its files. A checksum copied alongside a file does not authenticate the publisher. Use a fresh extraction directory, preserve executable permissions and leave system protections enabled.

The macOS executable has a linker-generated ad hoc signature. Developer ID signing and notarization have not been performed. A local launch cannot establish how a downloaded file will behave on another machine. No Windows binary is provided.

## Rebuilding and testing from source

The minimum Rust version is 1.88. Local checks on macOS 27.3 arm64 include compilation and the synthetic comparison with Rust 1.88.0. The candidate build uses Rust 1.101.0. The public regression environment uses Python 3.12.16, a C++17 compiler and libpng 1.6.59. The offline browser check uses Chrome 159. Other hosts and browser versions require separate verification. Build the CLI with Cargo and a native linker. Fetching locked crates may require network access on a new machine. The built-in demo from the precompiled bundle needs no network, Python, model or Agent service.

For public tests, use a clean copy, Rust with rustfmt and Clippy, a C++17 compiler, pkg-config, libpng development files and Python 3.12 with venv. Use a fresh virtual environment outside the tree. The commands below assume `pa-env` does not already exist in the parent directory.

```sh
python3.12 -m venv ../pa-env
. ../pa-env/bin/activate
python3 -m pip install --only-binary=:all: -r tests/requirements.txt
bash scripts/public_test.sh
```

The public test script builds the locked CLI, collects and runs the Python tests, runs the Rust suite, creates the local preview, and checks the five demo outcomes. The preview workflow covers push, pull request and manual runs. The separate [live capture workflow](../.github/workflows/pixelaudit.yml) binds its producer to the checkout and requires build evidence. The synthetic preview cannot authorize a deployment.

To reproduce a local macOS arm64 CLI archive, use a new destination for each operation and the same Cargo and Rust toolchain for both commands. Rust standard-library notices must be present. The first command makes a temporary clean build and emits its input and binary digests. The second checks those digests and packages the binary with the selected toolchain's notices.

```sh
bash scripts/public_build.sh ../pa-build aarch64-apple-darwin
python3 -m scripts.public_package ../pa-build ../pa-package aarch64-apple-darwin
```

## Feedback

Choose a repository Issue template for startup trouble, an unexpected result, or workflow feedback. Include only version, platform, the step that failed, a redacted code and the smallest synthetic reproduction. Keep original pictures, tensors, models, complete outputs, access tokens and internal paths private. There is no telemetry.

[Component and license review](../THIRD_PARTY.md)
