// Existing implementation of indicator classification, including a channel bug.
#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <iostream>
#include <onnxruntime_cxx_api.h>
#include <png.h>
#include <stdexcept>
#include <vector>

int main(int argc, char **argv) try {
  if (argc != 2)
    throw std::runtime_error("expected a PNG");
  const char *file = argv[1];
  png_image image{};
  image.version = PNG_IMAGE_VERSION;
  if (!png_image_begin_read_from_file(&image, file))
    throw std::runtime_error("PNG header");
  const std::size_t stride = image.width * 3u, h = image.height;
  if (image.width != 16 || h != 9) {
    png_image_free(&image);
    throw std::runtime_error("expected a 16x9 panel");
  }
  image.format = PNG_FORMAT_BGR;
  std::vector<std::uint8_t> frame(stride * h);
  if (!png_image_finish_read(&image, nullptr, frame.data(), 0, nullptr)) {
    png_image_free(&image);
    throw std::runtime_error("PNG data");
  }
  png_image_free(&image);
  const auto *roi = frame.data() + 3;
  const std::size_t w = stride / 3 - 2;
  std::vector<float> input(3 * h * w);
  for (std::size_t c = 0; c < 3; ++c)
    for (std::size_t y = 0; y < h; ++y)
      for (std::size_t x = 0; x < w; ++x)
        input[(c * h + y) * w + x] = roi[y * stride + 3 * x + c] / 255.0f;

  Ort::Env env;
  Ort::SessionOptions options;
  options.SetIntraOpNumThreads(1);
  auto model = std::filesystem::path(argv[0]).parent_path() / "panel.onnx";
  Ort::Session session(env, model.c_str(), options);
  std::array<int64_t, 4> shape{1, 3, int64_t(h), int64_t(w)};
  auto cpu = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
  auto tensor = Ort::Value::CreateTensor<float>(cpu, input.data(), input.size(),
                                                shape.data(), shape.size());
  const char *src = "panel", *dst = "means";
  auto scores = session.Run({}, &src, &tensor, 1, &dst, 1);
  if (scores.at(0).GetTensorTypeAndShapeInfo().GetElementCount() != 3)
    throw std::runtime_error("expected three scores");
  const auto *data = scores[0].GetTensorData<float>();
  const char *names[] = {"stop", "ready", "waiting"};
  std::cout << names[std::max_element(data, data + 3) - data] << '\n';
  return 0;
} catch (const std::exception &e) {
  std::cerr << e.what() << '\n';
  return 2;
}
