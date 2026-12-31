# Capture one PNG with Python and C++ · 双端采集

Use this recipe to check the boundary between a preprocessor and its recorder. It uses a generated 13 × 7 PNG, two local processes, no model and no network. No setup is needed to read [Python](../examples/capture55/record.py), [C++](../examples/capture55/record.cpp) or the [driver](../examples/capture55/run.sh). To run it, first review and authorize **both** producers. Never execute arbitrary programs from an incoming batch.

## 一次完成四条路径

在完整源码或离线组合包的根目录运行。需已有 Bash、C++17 编译器、pkg-config、带简化读取接口的 libpng、Python 3、Pillow 和 NumPy。脚本使用 PATH 中的 `python3` 和 `c++`，需要时可指定 `CXX`。组合包直接使用 `./pixelaudit`，源码先构建发行程序。选择全新输出目录，路径有空格或中文时加引号。

```sh
# Source only
cargo build --locked --release
```

```sh
# Source or offline bundle, after reviewing both producers
bash examples/capture55/run.sh "capture example"
```

| Output | Expected | What to verify |
|---|---|---|
| `before.json` | DIFF · 1 | The previous C++ input uses BGR. 91 pixels, 182 elements exceed tolerance. |
| `good.json` | PASS · 0 | Reference and current RGB candidate agree in this scope. |
| `missing.json` | INCOMPLETE · 2 | Sample 1 lacks the candidate decoded attachment. The final input still passes. |
| `restored.json` | PASS · 0 | Recomputing the previous run shows the BGR → RGB correction and one resolved sample. |

The driver expects all four outcomes and exits zero only when they match. Individual calls return their business codes. It leaves the full records, two compiled producers and four result directories for inspection. The PNG is artificial even though the live captures really run. This verifies no production build, model, causality or equivalence outside the example.

## 从原始材料复查

脚本用 `init` 确定套件和原件文件名，记录参考端、旧候选、新候选三次采集。`lost` 是另存的教学副本，只漏一个已声明附件。每条命令独立执行，预期缺证的命令退出 2。保留结果目录，不覆盖已有基线。

```sh
./pixelaudit compare --batch "capture example" --answer=2 -o check-current
./pixelaudit compare --suite "capture example/suite.json" \
  --policy "capture example/policy.json" --ref "capture example/reference" \
  --cand "capture example/lost" --originals "capture example/originals" \
  --answer=2 -o check-gap
./pixelaudit recheck --previous-run "capture example/previous" \
  --batch "capture example" --answer=2 -o check-change
./pixelaudit inspect check-change --answer=2 --sample 1 --previous check-change/previous.json
```

真实项目出现缺件时，请候选端从**同次采集**找回原始文件，核对摘要，或在获授权的新目录重新采集并标明新跑次。切勿从参考端拷贝冒充。复验沿用原件、套件、策略和参考记录。只有同版旧报告时换用 `--previous old/report.json`，旧声明和旧非零数可能未知。[如何核对摘要、范围和历史](ANSWER.md)。

## Where to tap the data · 在哪一行记录

- Python uses the [adapter](../adapters/python/pixelaudit_capture.py) to pack a negative-stride HWC BGR view. `job.image(stage, bgr)` receives each actual intermediate. `job.tensor(...)` receives the contiguous little-endian FP32 NCHW input, normalized by 255.
- C++ uses the [single header](../adapters/cpp/pixelaudit.hpp). Supply the address of the first visible byte, actual height and width, byte step and accessible span starting at that address. `decoded` is contiguous. `resized` has eleven extra bytes per row. `letterbox` is an offset rectangular view inside a larger parent. Only the visible BGR bytes belong in each snapshot.
- 本例不缩放，四边补齐量为零，所以三阶段有效像素相同。接入真实流水线时，在实际解码、缩放、补边、推理前输入四处取值，并记录实际几何和通道顺序。不能为填满阶段去补造中间结果。没有早期快照时仅按输入范围核验。
- `pair` 会执行两个程序。先确认授权、入口、依赖、目标尺寸和构建，向导里仍须明确确认。已有记录时只用 `compare` 或 `recheck`。部署构建和采集身份须由各自的交付流程另外核对。

[Usage · 使用指南](USAGE.md) · [Agent](AGENT.md)

## Native FP16, INT8 and JPEG · 生产环境

The bundled example above exercises PNG and FP32. For JPEG or native half and signed input, use the [production input guide](DEPLOYMENT.md). Observe the buffer at the real inference call. Preserve the physical layout in both the writer and the command-line declaration. A JPEG input is named `source.jpg` in the private live workspace. Read `job.input` directly to avoid changing the bytes or the EXIF orientation.

### Python

`Live.tensor` accepts a CPU NumPy array. For FP16 call `job.tensor(actual_input)`. For per-tensor INT8 use both parameters from the producer.

```python
from pixelaudit_capture import Live

job = Live()
# The existing pipeline reads job.input and prepares actual_input.
job.tensor(actual_input, quantization={"scale": actual_scale, "zero_point": actual_zero_point})
```

Use a finite positive Python number and an integer zero point. Offline `Capture.tensor` accepts the same keyword plus `layout="NHWC"` or `layout="NCHW"` and `channels="RGB"`. For live capture, pass `--layout nhwc` on the capture command if the array is NHWC. The writer packs strided views without normalization or a dtype cast.

### C++17

Pass the readable CPU span starting at the first visible byte. The following snippet assumes a contiguous NHWC INT8 buffer. `step_bytes` is the byte count of one row.

```cpp
pixelaudit::Live job;
// The existing pipeline reads job.input and prepares its CPU tensor.
pixelaudit::Buffer input{pixelaudit::Memory::Cpu, pixelaudit::Dtype::I8,
                         data, available_bytes, 3 * width};
job.tensor_nhwc(input, height, width);
job.quantization(scale, zero_point);
```

- Use `Dtype::F16` for native little-endian IEEE binary16 storage. One element occupies two bytes. Use `job.tensor` for NCHW with a step of `width * item_size` or `job.tensor_nhwc` for NHWC with a step of `3 * width * item_size`. The optional `ort` convenience overload is for FP32 NCHW. Never reinterpret a device pointer or an FP32 buffer as half storage.
- 离线可调用 `nchw_f16`、`nhwc_f16`、`nchw_i8` 或 `nhwc_i8`，传入输出文件、`Buffer`、高度和宽度。每例目录放实物 `source.jpg` 或 `source.png`、`model_input.npy`。量化模式另放 `quantization.json`，例如 `{"scale":0.03125,"zero_point":-3}`。用 [pack.py](../adapters/python/pack.py) 生成运行记录。离线打包不提供本次构建的现场证明。
- [显式 BIN 导入](../adapters/python/bin_to_npy.py) 使用 `--dtype f16 --endian little` 或 `--dtype i8 --endian none`，并明确传入形状、物理布局、每维字节步长及实际前后留白。导入不会推断量化参数。
- 在线量化记录和张量使用同一个逐例挑战值并分别计算回执。各侧声明写入对应的 `run.json`，归档通过 `evidence.json` 绑定运行摘要与声明。不得根据结果倒推参数或把另一端的参数代填进来。
