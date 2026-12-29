# 两份练习数组 · Two practice arrays

在可信的二进制解包根目录运行下面的命令。源码里的同一对数组位于 `examples/start/`，从源码根目录操作时给两个输入都加上这个前缀。参考在前，候选在后。

Run from a trusted binary bundle. From the source root, prefix both input names with `examples/start/`. Put the reference first and the candidate second.

```sh
./pixelaudit diff ref.npy cand.npy --explain -o input.html
```

退出码 1 表示比较完成并确认有差异。打开 `input.html`。如果文件已存在，换新文件名。这两份合成数组为 NPY 1.0、C 顺序、小端 float32、NCHW，形状为 `[1,3,4,6]`。默认绝对与相对容差均为 0。仅零基坐标 `x=2, y=1` 的三个通道超差，最大绝对误差为 0.5。将第二份文件也换成 `ref.npy`，使用新输出名，应返回 0。退出码 2 请先看错误，不能据此判定一致。

Exit 1 means the comparison completed and found a difference. Open `input.html`. Use a new name if the file exists. These synthetic C-order NPY 1.0 files contain little-endian float32 in NCHW order with shape `[1,3,4,6]`. With both tolerances at zero, all three channels differ at just one pixel, zero-based `x=2, y=1`. The largest absolute difference is 0.5. Compare `ref.npy` with itself under a fresh output name for exit 0. If you get 2, resolve the error first.

本练习仅核两份数组。没有缩放和补边记录，无法据此推断原因。分阶段演示请另用 `./pixelaudit demo --preview local -o demo`。只有获准保留完整像素时才给自己的数组加 `--preview local`，报告留在本机。自有数据的布局和类型须来自实际导出代码，不要为得到通过而转型或猜测颜色顺序。

This exercise covers only the arrays. It has no resize or padding records. For the separate staged demonstration use `./pixelaudit demo --preview local -o demo`. Enable `--preview local` on your inputs only with permission to retain pixels. Keep the report local. Verify the actual layout and type in your exporter.

## 复现练习 · Recreate the pair

在包含此目录的源码或离线组合包根目录，先检查生成器，再用 Python 3 标准库生成。已有同名文件时停止。清单 `entries.json` 给出中英入口，`./pixelaudit guide start --english` 可离线查看。

Review the generator in the source or full offline package. It uses the Python 3 standard library and refuses to replace existing inputs. The bilingual command list in `entries.json` is also available through `./pixelaudit guide start --english`.

```sh
python3 -I -B examples/start/generate.py --out scratch
```

## 双端探针练习 · Wiring exercise

`consumer.patch` 限教学副本。假定工程已具备两个 Live 入口、同一 PNG 的读取流程以及现成的适配器，尚未记录张量。随包 `examples/reference.py` 和 `examples/candidate.cpp` 已有探针，不可直接套用补丁。仅为重建练习题，可在获准的空白副本中把 Python 的 `job.tensor(tensor)` 换为 `assert np.isfinite(tensor).all()`，把 C++ 的 `job.tensor(input.data(), input.size(), h, w);` 换为 `if (input.size() != n * 3) return 2;`，保留缩进。保存这两份练习题备份。

The patch is for an isolated teaching copy that already has Live transport and PNG preprocessing. The shipped examples have both probes. To prepare the exercise only, make the two substitutions above in a disposable copy, preserve indentation and save backups. Inspect the patch. It adds one capture immediately before each existing check. The checks do not perform inference.

仅在练习副本根目录审阅并应用 `patch -F 0 -p1 < examples/start/consumer.patch`。上下文不符、出现偏移或文件有其他改动就停止。确认只有两处预期新增后，按本地许可重新编译并核对实际输入尺寸。用 `./pixelaudit guide connect --form connection.json` 填写六项。核对两端程序摘要和所有参数后，由授权人输入 `RUN`。取消用 q。若之后无其他改动，经许可用 `patch -R -F 0 -p1 < examples/start/consumer.patch` 撤回，再逐字节核对备份。已生成的程序和报告另行保管。

Review and apply the commands above only in the teaching copy. Stop on offsets, mismatches or unrelated changes. After authorized compilation, verify all six fields and both executable hashes before consenting with `RUN`. Use q to cancel. Revert only this patch with permission, check both files against the backups, and retain generated reports and executables separately. For a real CPU inference boundary see [the consumer example](../../docs/V7-SOURCE.md).
