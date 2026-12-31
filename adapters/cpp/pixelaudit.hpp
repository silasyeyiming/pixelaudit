#pragma once
// PixelAudit | synchronous CPU snapshots, NPY v1, C++17.
// Define PIXELAUDIT_ENABLE=1 in diagnostic builds. Optional adapters only
// compile with PIXELAUDIT_OPENCV / PIXELAUDIT_ORT. The writer never owns,
// converts or modifies the inference buffer.
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iomanip>
#include <limits>
#include <locale>
#include <sstream>
#include <stdexcept>
#include <string>
#include <type_traits>

#ifdef PIXELAUDIT_OPENCV
#include <opencv2/core.hpp>
#endif
#ifdef PIXELAUDIT_ORT
#include <onnxruntime_cxx_api.h>
#endif

namespace pixelaudit {
// The provider must establish CPU accessibility and lifetime. A raw address
// cannot establish either. Capacity starts at the first visible byte, including
// for a view into a larger allocation. Neither field is inferred from shape.
enum class Memory { Unknown, Cpu, Device };
enum class Dtype { Unknown, U8, F32, F16, I8 };
struct Buffer {
  Memory memory = Memory::Unknown;
  Dtype dtype = Dtype::Unknown;
  const void *data = nullptr;
  std::size_t available_bytes = 0;
  std::size_t step_bytes = 0;
};

namespace detail {
inline void check(bool ok, const char *msg) {
  if (!ok)
    throw std::runtime_error(msg);
}
inline void dimensions(std::size_t h, std::size_t w) {
  check(h && w && h <= 8192 && w <= 8192, "invalid image dimensions");
}
inline void source(const Buffer &b, Dtype expected) {
  check(b.memory == Memory::Cpu, "requires confirmed readable CPU memory");
  check(b.dtype == expected,
        expected == Dtype::U8    ? "expected uint8 HWC"
        : expected == Dtype::F32 ? "expected FP32 tensor"
        : expected == Dtype::F16 ? "expected binary16 tensor"
        : expected == Dtype::I8  ? "expected signed INT8 tensor"
                                 : "expected a supported dtype");
  check(b.data != nullptr, "null CPU buffer");
}
inline void write(const std::string &file, const void *cpu, std::size_t rows,
                  std::size_t row_bytes, std::size_t step,
                  std::size_t available, const std::string &dtype,
                  const std::string &shape) {
  check(cpu && rows && row_bytes && step >= row_bytes, "invalid host buffer");
  check(available >= row_bytes && (rows - 1) <= (available - row_bytes) / step,
        "truncated or overflowing host buffer");
  constexpr auto span_max = (std::numeric_limits<std::ptrdiff_t>::max)();
  constexpr auto addr_max = (std::numeric_limits<std::uintptr_t>::max)();
  check(available <= static_cast<std::size_t>(span_max) &&
            step <= static_cast<std::size_t>(span_max) &&
            available - 1 <= addr_max - reinterpret_cast<std::uintptr_t>(cpu),
        "host buffer address range overflows");
  auto dict = "{'descr': '" + dtype + "', 'fortran_order': False, 'shape': (" +
              shape + "), }";
  dict.append((64 - (11 + dict.size()) % 64) % 64, ' ');
  dict.push_back('\n');
  check(rows <= ((256u << 20) - 10 - dict.size()) / row_bytes,
        "NPY exceeds 256 MiB");
  const unsigned char magic[] = {0x93,
                                 'N',
                                 'U',
                                 'M',
                                 'P',
                                 'Y',
                                 1,
                                 0,
                                 static_cast<unsigned char>(dict.size()),
                                 static_cast<unsigned char>(dict.size() >> 8)};
  check(file.find('\0') == std::string::npos, "invalid filename");
  auto *out = std::fopen(file.c_str(), "wbx");
  check(out != nullptr,
        "cannot create new snapshot (existing file or I/O error)");
  bool ok = std::fwrite(magic, 1, sizeof magic, out) == sizeof magic &&
            std::fwrite(dict.data(), 1, dict.size(), out) == dict.size();
  const auto *data = static_cast<const unsigned char *>(cpu);
  for (std::size_t i = 0; ok && i < rows; ++i)
    ok = std::fwrite(data + i * step, 1, row_bytes, out) == row_bytes;
  ok = std::fclose(out) == 0 && ok;
  if (!ok) {
    std::remove(file.c_str());
    throw std::runtime_error("cannot finish snapshot");
  }
}
} // namespace detail

inline void hwc_u8(const std::string &file, const Buffer &b, std::size_t h,
                   std::size_t w) {
  detail::source(b, Dtype::U8);
  detail::dimensions(h, w);
  detail::write(file, b.data, h, w * 3, b.step_bytes, b.available_bytes, "|u1",
                std::to_string(h) + ", " + std::to_string(w) + ", 3");
}
namespace detail {
// Preserve original bytes, including NaN payloads and signed zeros. F16 means
// IEEE 754 binary16 bits in CPU memory, never a float32 buffer to be cast.
inline void tensor(const std::string &file, const Buffer &b, std::size_t h,
                   std::size_t w, Dtype expected, bool nhwc) {
  static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559,
                "requires IEEE float32");
  source(b, expected);
  dimensions(h, w);
  check(expected == Dtype::F32 || expected == Dtype::F16 ||
            expected == Dtype::I8,
        "expected FP32, binary16 or signed INT8");
  if (expected != Dtype::I8) {
    const std::uint16_t one = 1;
    check(*reinterpret_cast<const unsigned char *>(&one) == 1,
          "requires little endian CPU");
  }
  const auto width = expected == Dtype::F32   ? 4u
                     : expected == Dtype::F16 ? 2u
                                              : 1u;
  const auto dtype = expected == Dtype::F32   ? "<f4"
                     : expected == Dtype::F16 ? "<f2"
                                              : "|i1";
  check(b.step_bytes == w * width * (nhwc ? 3u : 1u),
        "expected contiguous tensor rows and planes");
  const auto size = 3 * h * w * width;
  const auto hw = std::to_string(h) + ", " + std::to_string(w);
  write(file, b.data, 1, size, size, b.available_bytes, dtype,
        nhwc ? "1, " + hw + ", 3" : "1, 3, " + hw);
}
} // namespace detail

// A physical [1,3,N,3] may describe either layout. Declare the same layout
// to the encoder, capture/pack command and comparison policy.
inline void nchw_f32(const std::string &file, const Buffer &b, std::size_t h,
                     std::size_t w) {
  detail::tensor(file, b, h, w, Dtype::F32, false);
}
inline void nhwc_f32(const std::string &file, const Buffer &b, std::size_t h,
                     std::size_t w) {
  detail::tensor(file, b, h, w, Dtype::F32, true);
}
inline void nchw_f16(const std::string &file, const Buffer &b, std::size_t h,
                     std::size_t w) {
  detail::tensor(file, b, h, w, Dtype::F16, false);
}
inline void nhwc_f16(const std::string &file, const Buffer &b, std::size_t h,
                     std::size_t w) {
  detail::tensor(file, b, h, w, Dtype::F16, true);
}
inline void nchw_i8(const std::string &file, const Buffer &b, std::size_t h,
                    std::size_t w) {
  detail::tensor(file, b, h, w, Dtype::I8, false);
}
inline void nhwc_i8(const std::string &file, const Buffer &b, std::size_t h,
                    std::size_t w) {
  detail::tensor(file, b, h, w, Dtype::I8, true);
}
// Original signatures contractually require a known, readable CPU span.
inline void hwc_u8(const std::string &file, const std::uint8_t *cpu,
                   std::size_t h, std::size_t w, std::size_t step_bytes,
                   std::size_t available_bytes) {
  hwc_u8(file, {Memory::Cpu, Dtype::U8, cpu, available_bytes, step_bytes}, h,
         w);
}
inline void nchw_f32(const std::string &file, const float *cpu,
                     std::size_t elements, std::size_t h, std::size_t w) {
  detail::dimensions(h, w);
  detail::check(elements == 3 * h * w, "expected a contiguous 1x3xHxW tensor");
  nchw_f32(file,
           {Memory::Cpu, Dtype::F32, cpu, elements * sizeof(float),
            w * sizeof(float)},
           h, w);
}
inline void nhwc_f32(const std::string &file, const float *cpu,
                     std::size_t elements, std::size_t h, std::size_t w) {
  detail::dimensions(h, w);
  detail::check(elements == 3 * h * w, "expected a contiguous 1xHxWx3 tensor");
  nhwc_f32(file,
           {Memory::Cpu, Dtype::F32, cpu, elements * sizeof(float),
            3 * w * sizeof(float)},
           h, w);
}
#ifdef PIXELAUDIT_OPENCV
inline void mat(const std::string &file, const cv::Mat &m) {
  detail::check(m.dims == 2 && !m.empty() && m.type() == CV_8UC3 &&
                    m.rows > 0 && m.cols > 0 && m.dataend >= m.data,
                "expected CV_8UC3");
  hwc_u8(file, m.data, static_cast<std::size_t>(m.rows),
         static_cast<std::size_t>(m.cols), m.step[0],
         static_cast<std::size_t>(m.dataend - m.data));
}
#endif
#ifdef PIXELAUDIT_ORT
inline void ort(const std::string &file, const Ort::Value &value) {
  detail::check(value != nullptr && value.IsTensor() &&
                    value.GetTensorMemoryInfo().GetDeviceType() ==
                        OrtMemoryInfoDeviceType_CPU,
                "requires a CPU tensor, device memory is unsupported");
  const auto info = value.GetTensorTypeAndShapeInfo();
  const auto dims = info.GetShape();
  detail::check(info.GetElementType() == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT &&
                    dims.size() == 4 && dims[0] == 1 && dims[1] == 3 &&
                    dims[2] > 0 && dims[2] <= 8192 && dims[3] > 0 &&
                    dims[3] <= 8192,
                "expected FP32 NCHW");
  nchw_f32(file, value.GetTensorData<float>(), info.GetElementCount(),
           static_cast<std::size_t>(dims[2]),
           static_cast<std::size_t>(dims[3]));
}
#endif
// One child invocation for pair/capture/ci. Only the explicitly executed
// program should construct a Live instance. It never starts a subprocess.
class Live {
  static std::string field(const char *name) {
    const auto *value = std::getenv(name);
    detail::check(value && *value, "missing PixelAudit live context");
    return value;
  }
  std::string stem;
  const std::string nonce = field("PIXELAUDIT_CHALLENGE");
  static bool input_request() {
    const auto *scope = std::getenv("PIXELAUDIT_CAPTURE_SCOPE");
    if (!scope)
      return false;
    detail::check(std::string(scope) == "input", "unsupported capture scope");
    return true;
  }
  const bool requested_input = input_request();
  bool export_image(const std::string &stage) const {
    detail::check(stage != "model_input", "use tensor() for model input");
    // The regular writer validates the stage via path(). Apply the same
    // check even when the caller has requested no output for this stage.
    if (requested_input)
      (void)path(stage);
    return !requested_input;
  }
  mutable bool started = false;
  // CRC catches accidental replacement after the writer runs. The live
  // launcher separately binds the executable and NPY via SHA-256.
  void receipt(const std::string &member) const {
    static constexpr auto table = [] {
      std::array<std::uint32_t, 256> t{};
      for (std::uint32_t i = 0; i < 256; i++) {
        auto v = i;
        for (int j = 0; j < 8; j++)
          v = (v >> 1) ^ ((v & 1) ? 0xedb88320u : 0u);
        t[i] = v;
      }
      return t;
    }();
    std::uint32_t crc = 0xffffffffu;
    auto add = [&](const void *src, std::size_t size) {
      auto p = static_cast<const unsigned char *>(src);
      for (std::size_t i = 0; i < size; i++)
        crc = table[(crc ^ p[i]) & 255] ^ (crc >> 8);
    };
    const auto prefix =
        "pixelaudit.live/2 " + nonce + " " + case_id + " " + member + " ";
    add(prefix.data(), prefix.size());
    // Cover the on-disk NPY header and all rows, including packed ROIs,
    // without ever materializing another complete image.
    auto *src = std::fopen((stem + member).c_str(), "rb");
    detail::check(src, "cannot read live snapshot");
    std::array<unsigned char, 16384> block;
    while (auto n = std::fread(block.data(), 1, block.size(), src))
      add(block.data(), n);
    const bool complete = std::feof(src) && !std::ferror(src);
    detail::check(std::fclose(src) == 0 && complete,
                  "cannot read live snapshot");
    const auto data = prefix + std::to_string(~crc) + "\n";
    auto *dest =
        std::fopen((stem + "receipt.txt").c_str(), started ? "ab" : "wbx");
    detail::check(dest, "cannot create capture receipt");
    auto n = std::fwrite(data.data(), 1, data.size(), dest);
    detail::check(std::fclose(dest) == 0 && n == data.size(),
                  "cannot finish capture receipt");
    started = true;
  }

public:
  // Limit diagnostic exports only. Keep the entire business pipeline intact.
  bool input_only() const noexcept { return requested_input; }
  const std::string input = field("PIXELAUDIT_INPUT");
  const std::string case_id = field("PIXELAUDIT_CASE");
  Live() {
    detail::check(nonce.size() == 64 &&
                      nonce.find_first_not_of("0123456789abcdef") ==
                          std::string::npos,
                  "invalid live challenge");
    stem = field("PIXELAUDIT_OUTPUT") + "/" + nonce + ".";
  }
  std::string path(const std::string &stage) const {
    detail::check(stage == "model_input" || stage == "decoded" ||
                      stage == "resized" || stage == "letterbox",
                  "unknown snapshot");
    return stem + stage + ".npy";
  }
  void tensor(const float *cpu, std::size_t elements, std::size_t h,
              std::size_t w) const {
    nchw_f32(path("model_input"), cpu, elements, h, w);
    receipt("model_input.npy");
  }
  void tensor(const Buffer &b, std::size_t h, std::size_t w) const {
    detail::tensor(path("model_input"), b, h, w, b.dtype, false);
    receipt("model_input.npy");
  }
  void tensor_nhwc(const float *cpu, std::size_t elements, std::size_t h,
                   std::size_t w) const {
    nhwc_f32(path("model_input"), cpu, elements, h, w);
    receipt("model_input.npy");
  }
  void tensor_nhwc(const Buffer &b, std::size_t h, std::size_t w) const {
    detail::tensor(path("model_input"), b, h, w, b.dtype, true);
    receipt("model_input.npy");
  }
#ifdef PIXELAUDIT_ORT
  void tensor(const Ort::Value &input_tensor) const {
    ort(path("model_input"), input_tensor);
    receipt("model_input.npy");
  }
#endif
  void image(const std::string &stage, const std::uint8_t *cpu, std::size_t h,
             std::size_t w, std::size_t step_bytes,
             std::size_t available_bytes) const {
    if (!export_image(stage))
      return;
    hwc_u8(path(stage), cpu, h, w, step_bytes, available_bytes);
    receipt(stage + ".npy");
  }
  void image(const std::string &stage, const Buffer &b, std::size_t h,
             std::size_t w) const {
    if (!export_image(stage))
      return;
    hwc_u8(path(stage), b, h, w);
    receipt(stage + ".npy");
  }
#ifdef PIXELAUDIT_OPENCV
  void image(const std::string &stage, const cv::Mat &m) const {
    if (!export_image(stage))
      return;
    mat(path(stage), m);
    receipt(stage + ".npy");
  }
#endif
  // Emit the producer's actual per-tensor parameters. The verifier requires
  // a signed INT8 model_input and checks the declaration against both sides.
  template <typename Z> void quantization(double scale, Z zero_point) const {
    static_assert(std::is_integral_v<Z> && !std::is_same_v<Z, bool>,
                  "zero_point must be an integer");
    detail::check(std::isfinite(scale) && scale > 0,
                  "scale must be finite and positive");
    if constexpr (std::is_signed_v<Z>) {
      const std::intmax_t z = zero_point;
      detail::check(z >= -128 && z <= 127, "zero_point outside INT8");
    } else {
      detail::check(static_cast<std::uintmax_t>(zero_point) <= 127,
                    "zero_point outside INT8");
    }
    std::ostringstream json;
    json.imbue(std::locale::classic());
    json << "{\"scale\":"
         << std::setprecision(std::numeric_limits<double>::max_digits10)
         << scale << ",\"zero_point\":" << static_cast<int>(zero_point)
         << "}\n";
    detail::check(json.good(), "cannot encode quantization");
    const auto data = json.str();
    auto *dest = std::fopen((stem + "quantization.json").c_str(), "wbx");
    detail::check(dest, "cannot create quantization");
    auto n = std::fwrite(data.data(), 1, data.size(), dest);
    detail::check(std::fclose(dest) == 0 && n == data.size(),
                  "cannot write quantization");
    receipt("quantization.json");
  }
  void geometry(std::size_t w, std::size_t h, std::size_t left, std::size_t top,
                std::size_t right, std::size_t bottom) const {
    detail::dimensions(h, w);
    detail::check(left <= 8192 && top <= 8192 && right <= 8192 &&
                      bottom <= 8192,
                  "invalid padding");
    if (input_only())
      return;
    auto *dest = std::fopen((stem + "geometry.json").c_str(), "wbx");
    detail::check(dest, "cannot create measured geometry");
    auto n = std::fprintf(dest,
                          "{\"resized_wh\":[%zu,%zu],\"pad_ltrb\":[%zu,%zu,%zu,"
                          "%zu],\"evidence\":\"observed\"}\n",
                          w, h, left, top, right, bottom);
    detail::check(std::fclose(dest) == 0 && n > 0,
                  "cannot write measured geometry");
    receipt("geometry.json");
  }
};
} // namespace pixelaudit

#if defined(PIXELAUDIT_ENABLE) && PIXELAUDIT_ENABLE
#define PIXELAUDIT_CAPTURE(...)                                                \
  do {                                                                         \
    __VA_ARGS__;                                                               \
  } while (false)
#else
#define PIXELAUDIT_CAPTURE(...)                                                \
  do {                                                                         \
  } while (false)
#endif
