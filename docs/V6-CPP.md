# C++17 采集前确认 CPU 来源与可读范围

[单头文件](../adapters/cpp/pixelaudit.hpp)提供 `pixelaudit::Buffer`。它只借用内存，在函数返回前同步写完。**只有分配器或框架已确认 CPU 可读、写入已完成、调用期间数据和生命周期稳定时，才填入 `Memory::Cpu`。** 不能从地址推断这些事实。来源未明时保留 `Memory::Unknown`，设备地址标为 `Memory::Device`，两者都会在读取前被拒绝。

## 连续张量和带填充的图像

以下是可以单独编译的合成示例。在新目录运行，两个输出名都应尚未使用。

```cpp
#include "pixelaudit.hpp"
#include <array>
#include <cstdint>
#include <numeric>

int main() {
  namespace pa = pixelaudit;
  constexpr std::size_t h = 3, w = 4;
  std::array<std::uint8_t, 52> pixels{};
  std::iota(pixels.begin(), pixels.end(), 0);
  const pa::Buffer image{pa::Memory::Cpu, pa::Dtype::U8,
                         pixels.data(), pixels.size(), 20};
  pa::hwc_u8("decoded.npy", image, h, w);

  std::array<float, 3 * h * w> input{};
  input[0] = -0.5f;
  const pa::Buffer tensor{pa::Memory::Cpu, pa::Dtype::F32, input.data(),
                          input.size() * sizeof(float), w * sizeof(float)};
  pa::nchw_f32("model_input.npy", tensor, h, w);
}
```

- `data` 指向首个可见字节。`available_bytes` 从此处开始计数，裁切视图应扣除起始偏移。`step_bytes` 是相邻行首的字节距离。不要把元素数当成字节数。
- HWC 只接收三通道 uint8，每行保存 `3 × W` 字节，步长至少为此值。可读范围至少覆盖 `(H − 1) × step_bytes + 3 × W`。例中三行从 0、20、40 开始，最后读取索引 51，总共只写入 36 个可见字节。
- NCHW 只接收小端 IEEE FP32，形状 `[1,3,H,W]`，行步长为 `W × 4`，三个平面必须连续。可读容量至少为 `3 × H × W × 4`。接口无法检测未声明的平面间隔。非连续张量应回到可确认的连续 CPU 采集点。
- 两边长各为 1 至 8192，单个 NPY 连头最多 256 MiB。仅按声明打包可见数据，保留原始 dtype、通道顺序与数值。示例中的负值可用裸 `diff` 核查，正式 [0,1] 模型输入规则仍会报告值域冲突。

## 现场接入与失败处理

在[已授权的现场程序](CAPTURE.md)中通过 `pixelaudit::Live job` 取得本次上下文。调用 `job.image("decoded", image, h, w)` 或 `job.tensor(tensor, h, w)`，并使用实际中间值和实测几何。直接写 NPY 的函数适合离线快照，不产生现场回执。现场回执按原协议绑定完整 NPY，采集端随后校验原件及快照的 SHA-256。裸 `diff --answer=3` 中的 `ref.sha256` 和 `cand.sha256` 分别标识两份 NPY，无法单独证明原图来源。

错误归属、类型不符、空指针、越界尺寸、步长错误、容量不足、地址范围溢出会抛出 `std::runtime_error`。在诊断边界保留异常原因，停止该次采集。核对提供方的内存类型、实际尺寸、偏移和容量后，在新目录重新采集。若只有设备缓冲，请在受信任的业务代码中完成框架支持的同步与主机传输，明确记录新的采集点。此接口不探测设备、转换类型、自动复制设备内存或覆盖已有快照。

旧裸指针调用仍要求调用方保证可读 CPU 范围。外部缓冲包装成 `cv::Mat` 时也需要这个保证，图像接口接收二维 `CV_8UC3` 和非连续矩形视图。`Ort::Value` 路径先检查张量和 CPU 归属，再检查类型与尺寸。未选用 OpenCV 或 ONNX Runtime 时，基础接口仅依赖 C++17 标准库。若以函数指针保存旧接口，请声明完整函数指针类型来选择对应重载。
