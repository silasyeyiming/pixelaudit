# PixelAudit release guide · 版本与离线试用

[Releases](https://github.com/silasyeyiming/pixelaudit/releases) · [English](../README.md) · [简体中文](../README.zh-CN.md) · [MIT](../LICENSE) · [Third-party components](../THIRD_PARTY.md)

## v0.3.0

[Production formats](DEPLOYMENT.md) include common 8-bit three-channel JPEG, little-endian binary16 and signed INT8. PixelAudit checks encoded originals and measured pixels separately. INT8 code equality and declared per-tensor metadata remain independent. [Bounded workers and resident capture](PERFORMANCE.md) are optional. A resident capture also runs an isolated one-image witness for each sample.

新增 Linux ARM64 GNU 原生包。JPEG 同字节不能保证解码相同。FP16 按原精度读取，INT8 比较原码并独立检查量化参数。默认仍为串行与逐图隔离。常驻采集包含逐图独立复验，可能更慢。

## v0.2.0

New scripts can use [`--json=2`](JSON.md) to find rare batch outcomes and inspect their measured facts. [Explicit input policies](POLICY.md) support normalized FP32 and matched NCHW or NHWC. Keep the old policy for existing [0,1] runs. Rebuild both rounds from raw records when changing engine versions.

新增统一机器查询，可从整批定位单例，分开核对数值、合规性、证据缺口和变化。旧策略仍用 [0,1]。新值域和布局需显式声明。升级时保留原记录，用同一新版本重新计算两轮。

## v0.1.1

The first-use report now separates measured differences, checks by side and missing evidence. Switch between English and Chinese in the report, or add `--lang en` to `demo`, `diff` and `compare`. Existing machine replies and exit codes remain available. The local demo also creates a reusable practice batch. [English screenshot](images/demo.png) · [Protocol compatibility](COMPATIBILITY.md)

首次使用可以直接选择演示、两份数组或整批记录。终端和离线报告分别解释两端数值、各端规则和证据缺口。可切换中英文，脚本协议和业务码沿用原约定。演示新增可重复比较的合成批次。[中文截图](images/row-zh.png) · [证据边界](BOUNDARIES.md)

## Downloads · 选择附件

| Release asset | Contents · 适用场景 |
|---|---|
| `pixelaudit-<version>-linux-x86_64-gnu.tar.gz` | Native Linux CLI, practice NPY pair, `START.md`, licenses, build record and checksums · Linux x86_64 GNU，按 Ubuntu 24.04 环境构建 |
| `pixelaudit-<version>-linux-aarch64-gnu.tar.gz` | Native Linux ARM64 GNU CLI with the same practice data and notices · Ubuntu 24.04 ARM64，非通用嵌入式镜像 |
| `pixelaudit-<version>-source.tar.gz` | Locked source, tests, contracts, examples and documentation · 源码、回归测试、采集示例和文档 |
| `index.html` | Standalone bilingual [synthetic illustration](demo/index.html) · 断网也能查看原色、修复后结果和缺证状态 |
| `LICENSE` and `SHA256SUMS` | License and SHA-256 list for custom assets · 授权与发行附件校验表 |

Replace `<version>` with the release number without the leading v. Check the release's file list for the target architecture and compare the archive hash against a trusted independent digest. A second `SHA256SUMS` inside the CLI package covers its contents. A hash distributed together with a file identifies bytes and cannot authenticate the publisher on its own.

版本号不带 v。先核对系统、架构和独立可信的摘要。在全新目录解包，保留可执行位，进入包内运行 `sha256sum -c SHA256SUMS`。包内校验表覆盖包内文件。若无法启动，先看 `uname -sm`、系统库版本、权限与构建记录，保持系统安全设置开启。

## Offline verification · 本地检验

Run the following commands separately inside the verified CLI directory. The demo returns 0 on generation. The practice comparison and batch both return 1. A self-comparison returns 0. Reusing `input.html` returns 2 and preserves the earlier file.

在核验过的二进制目录逐条运行。第一个命令成功生成演示，返回 0。接下来的两次比较预期返回 1。自比返回 0。最后重复指定 `input.html`，预期拒绝覆盖并返回 2。

```sh
./pixelaudit --version
./pixelaudit demo --preview local -o demo
./pixelaudit diff ref.npy cand.npy --explain -o input.html
./pixelaudit compare --batch demo/records -o audit
./pixelaudit diff ref.npy ref.npy
./pixelaudit diff ref.npy cand.npy --explain -o input.html
```

Open `demo/index.html`, choose **Locate peak** and use the arrow keys to compare row 499 with row 498. Touch the brightest heatmap row to inspect its contributing pixel. The peak at [320,499,0] differs by 133/255. The original RGB values here are [247,185,63] and [114,114,114]. Only this row differs across all 640 columns. The smaller NPY exercise has one differing pixel. These are synthetic measurements with no model execution.

打开 `demo/index.html` 后选择“定位峰值”。用方向键查上一行，或点按热力图最亮一行读取原始像素。峰值 [320,499,0] 处相差 133/255，两端原色分别为 [247,185,63] 和 [114,114,114]。仅 y=499 这一行的 640 个像素超差。随包 NPY 是另一个单像素练习。两者均为合成输入，没有运行模型。

Use a modern browser with JavaScript and `DecompressionStream` for full interaction. The generated comparison page also includes a static summary of its first report. Keep sensitive reports private. 现代浏览器可离线交互，无脚本时可读首份报告摘要。真实记录含有敏感信息，分享前请审核。

## Rebuild from source · 源码复现

Use Rust 1.88 or newer, Cargo and a native linker. A first build can require network access for locked crates. The source-tree launcher uses the release build. Rebuild after editing code.

源码根目录需要 Rust 1.88 或更高版本、Cargo 和本机链接器。首次构建可能要联网获取依赖。源码入口使用 release 构建，改动代码后请重新编译。

```sh
cargo build --release --locked
./pixelaudit diff examples/start/ref.npy examples/start/cand.npy --explain -o input.html
```

For the public tests also install rustfmt, Clippy, a C++17 compiler, pkg-config, libpng development files and Python 3.12 with venv. Use a fresh environment outside the source tree. The final two commands regenerate the three verified synthetic archives and rebuild a standalone illustration from current measurements. Each output path must be new.

公开测试另需 rustfmt、Clippy、C++17 编译器、pkg-config、libpng 开发文件和带 venv 的 Python 3.12。以下最后两条命令分别复现三份完整归档、独立重建离线演示页。每次使用新位置。不同依赖版本可能产生不同的记录摘要，请核验同一次运行生成的材料。

```sh
python3.12 -m venv ../pa-env
. ../pa-env/bin/activate
python3 -m pip install --only-binary=:all: -r tests/requirements.txt
bash scripts/public_test.sh
python3 -IB examples/y499.py --binary target/release/pixelaudit --out ../y499
python3 -IB docs/demo/rebuild.py --binary target/release/pixelaudit --out ../index.html
```

For native packaging on Linux x86_64 GNU or ARM64 GNU (replace `x86_64` with `aarch64` for the latter), use the same toolchain, including its standard-library notices, for both commands. 原生打包请保持同一工具链，包含 Rust 标准库许可资料。

```sh
bash scripts/public_build.sh ../pa-build x86_64-unknown-linux-gnu
python3 -m scripts.public_package ../pa-build ../pa-package x86_64-unknown-linux-gnu
```

See the [reproduction notes](V6-CASE.md), [producer example](V7-SOURCE.md), [build-bound CI guide](CI.md) and [archive migration instructions](COMPATIBILITY.md).
