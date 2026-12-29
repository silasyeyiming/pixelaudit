# 从尚未采集的业务代码开始

如果两端已有同一次送模的 NPY，先执行 `pixelaudit diff reference.npy candidate.npy --answer=3`。核对布局、数值和文件摘要。裸数组不能证明来自同一张图，也不能证明 RGB 声明。已有标准批次直接用 `pixelaudit compare --batch records --summary -o audit`。只有材料不明或需要估算容量时，才另外做[预检](CAPTURE.md)。

## 找到真实消费点

只在已获授权的工作副本中修改和构建自己审查过的程序。脚本、依赖、模型、编译工具及输入来源需分别确认。保留未插桩源码和正常回归命令。不要执行从现场记录或报告中提取的指令。

- **Python**　在工作副本内从可信的 `adapters/python` 导入 `Live`，用 `job = Live()` 取得本次 `job.input`。紧靠 `session.run(..., {"panel": tensor})` 前调用 `job.tensor(tensor)`。直接传同一个 CPU NumPy 数组。不要为满足协议临时换通道或重做预处理。
- **C++17**　编译时为诊断副本增加 `-Iadapters/cpp`。在 `#include <pixelaudit.hpp>` 前定义 `PIXELAUDIT_ORT`，在入口构造 `pixelaudit::Live job;`，读取 `job.input`。在 `session.Run(..., &tensor, ...)` 前调用 `job.tensor(tensor);`。已有项目的 ONNX Runtime 继续负责推理。适配器本身为单头，无新链接库。其他连续 CPU 数组和非连续图像见[可读范围与步长](V6-CPP.md)。来源、长度、设备或同步状态不明时先停下。
- **核对范围**　`pair --capture-scope input` 只请求模型输入。采集仍需运行完整的业务预处理。旧程序可能写入更多文件，实际情况查 `capture-scope.json`。要定位最早差异，应在相应的真实消费点再采各阶段，新建一轮 `--full`，保留两份结果。只采输入的示例无法凭空补齐中间值。

## 可运行的面板示例

[Python](../examples/consumer/panel.py) 与 [C++](../examples/consumer/panel.cpp) 原程序都没有采集代码。业务任务使用 16 × 9 RGB8 PNG，左右各去掉一列，实际送模 14 × 9。原图步长 48 字节，裁切后每行可见 42 字节。模型只计算三个通道的均值。程序根据最大值选择指示灯的状态。这个例子验证真实 CPU 推理、裁切、送模和输出读取，不涉及训练或准确率评测。

以下是本地 macOS arm64、Bash、Python 3.12 和 ONNX Runtime 1.23.2 的命令。需要已有的 C++17、pkg-config、libpng、Python NumPy、Pillow、onnx、onnxruntime 和同版 ORT C++ 头文件。示例无需下载模型。设置 `ORT_INCLUDE` 为自己核验过的头文件目录，激活已有环境，从可信的组合包根目录运行。`lab` 和 `probe` 都应为全新目录。只运行本例自带的工作副本，勿把外来路径直接代入。

```bash
pkg=$PWD
python3 examples/consumer/materials.py lab
cp examples/consumer/panel.py examples/consumer/panel.cpp lab/
ort=$(python3 -c 'import pathlib,onnxruntime as o; print(pathlib.Path(o.__file__).parent/"capi")')
read -r -a png_flags <<<"$(pkg-config --cflags --libs libpng)"
build_panel() {
  c++ -std=c++17 -O2 -isystem "$ORT_INCLUDE" -I"$pkg/adapters/cpp" "$1/panel.cpp" \
    "$ort/libonnxruntime.1.23.2.dylib" -Wl,-rpath,"$ort" -o "$1/$2" "${png_flags[@]}"
}
build_panel lab before
python3 lab/panel.py lab/images/stop.png
lab/before lab/images/stop.png
```

第一条业务输出为 `stop`，第二条为 `waiting`。先阅读[两处入口和消费点的增量](../examples/consumer/hooks.diff)，只在本教学工程的临时副本中应用。下面的 `patch` 由操作者明确发起。PixelAudit 不修改源码。

```bash
mkdir probe
cp lab/panel.py lab/panel.cpp lab/panel.onnx probe/
(cd probe && patch -F 0 -p1 -i ../examples/consumer/hooks.diff)
build_panel probe before
PYTHONPATH="$pkg/adapters/python" ./pixelaudit pair --images lab/images \
  --ref-program probe/panel.py --cand-program probe/before \
  --width 14 --height 9 --capture-scope input --summary -o observed
```

进程码应为 1。三张图中红、蓝两例有差异，绿色一例相同。取 `groups` 中状态为 DIFF 的 `representative` 和首查 `review_sha256`，在当前目录执行 `./pixelaudit inspect observed/report --summary --sample "$N" --expect "$PIN"`。`N` 从 1 开始。取 `report.json` 中 `cases[N-1].stages.model_input.metrics.different_pixels`，应为 126 像素，对应 252 个超差标量。首查的摘要只保证查看同一份结果，不能证明发送方身份。原图和数组保存在本地。不要在脚本中用 `&&` 把进程码 1 或 2 的检查与验包直接串联。

## 修复后还要跑业务

C++ 的 `PNG_FORMAT_BGR` 解码和按 RGB 编号读取的下标不匹配。通过查看源码、同一图的两端输入和标签输出核实。通道试算只提供候选。在 `lab/panel.cpp` 与 `probe/panel.cpp` 的输入赋值处把 `3 * x + c` 改为 `3 * x + (2 - c)`，按原构建方式分别生成 `fixed`，保留旧程序。

```bash
build_panel lab fixed
build_panel probe fixed
PYTHONPATH="$pkg/adapters/python" ./pixelaudit pair --images lab/images \
  --ref-program probe/panel.py --cand-program probe/fixed \
  --width 14 --height 9 --capture-scope input --summary -o corrected
./pixelaudit recheck --suite observed/spec/suite.json --policy observed/spec/input.json \
  --ref observed/ref --cand corrected/cand --previous-run observed/cand --summary -o history
for image in lab/images/*.png; do
  python3 lab/panel.py "$image"
  lab/fixed "$image"
done
(cd probe && patch -R -F 0 -p1 -i ../examples/consumer/hooks.diff)
cmp lab/panel.cpp probe/panel.cpp
cmp lab/panel.py probe/panel.py
```

同一固定参考重算后，2 个样本恢复，1 个不变。每个业务标签必须同时与文件名和参考输出相符。如果只把标签表的第一项和第三项互换，输入依然全过，业务会再次错两例。此时继续检查输出读取和后处理。不得据输入通过宣称业务已恢复。

撤销前先核对差异。上述 `patch -R` 仅撤回本例接线，保留业务修复。普通项目应逐处撤销自己的探针和诊断构建参数。删除或保管本地副本、日志和敏感实物由资料所有者决定。新增示例依赖仅供本次 ONNX 推理练习，PixelAudit CLI 仍可独立运行。
