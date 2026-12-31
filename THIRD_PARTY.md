# Third-party materials and project licensing

PixelAudit's original software and accompanying documentation are available under the MIT License. See LICENSE in the root of this distribution. Third-party components retain their own licenses and notices.

## What is in the binary

PixelAudit is built from Rust sources using the versions and registry checksums in `Cargo.lock`. Each CLI archive includes the following files.

- `notices/packages.json` lists the target-specific packages resolved from the lock file, dependency license expressions, upstream crate checksums and corresponding notice files. The list can include build-time dependencies.
- `notices/` contains the upstream copyright, notice and license files from those packages. Some notices contain their original authors' names and public contact information.
- `notices/rust/COPYRIGHT-library.html` and adjacent license texts come from the Rust toolchain used to build the executable. `build.json` records the compiler, target, CLI digest and build-input fingerprint.
- Native Linux GNU archives link against the system libraries listed in `build.json`. The highest required GLIBC symbol version describes the linked executable. Runtime tests target Ubuntu 24.04. The archive does not bundle the operating system libraries.
- The Linux musl cross-build is for internal compatibility testing only. It has no native qualification. Review the static runtime, including libc and unwinding components, separately before considering redistribution.

The project license applies to PixelAudit. See the dependency inventory and the accompanying notices for the third-party components included in each binary distribution.

## Synthetic data and optional tools

The demo uses the project's supplied D2 synthetic vectors. Four solid color bands form a 1280 × 719 image. The test runs use a 640 × 640 canvas, two rounding choices and deliberately omitted stages. The source distribution carries 31 files under `tests/golden`. Of those, 25 go into the executable. The remaining six are expected comparison and change records used by tests. The four measurement diagrams use the same synthetic source. Gray tones label regions without changing the recorded RGB values. The two cover illustrations use an AI-generated conceptual pixel array and are not measurement plots. The two 416-byte practice files under `examples/start/` can be regenerated with Python's standard library. Their copies at the top level of the CLI packages are byte-identical. No customer photograph, inference model, model weights or private replay archive is bundled.

Optional tests and examples may use a C++ compiler, libpng, pkg-config, Python, NumPy, Pillow, pytest and jsonschema. They are installed separately and are not bundled as runtimes. The core demo requires only the executable and a local browser.

The optional `examples/consumer/` inference exercise also needs ONNX, ONNX Runtime and matching C/C++ headers. These are separate from the public test requirements. See `docs/V7-SOURCE.md` for the tested environment. The ONNX exercise uses `examples/consumer/hooks.diff`. No runtime, SDK or prebuilt model for it is included.

The separate `examples/start/consumer.patch` is for the teaching copy described in `examples/start/README.md`. The copy starts with two Live connectors and no tensor hooks. Optional interactive browser tests use Playwright and Chrome. Neither tool is required to run the regular public suite.

PixelAudit 原创软件及随附文档采用 MIT 许可。第三方组件保留各自的许可与声明。
