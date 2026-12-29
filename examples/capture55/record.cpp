// CPU capture for an identity resize and a zero-margin canvas.
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <pixelaudit.hpp>
#include <png.h>
#include <vector>

int main() try {
  pixelaudit::Live job;
  png_image image{};
  image.version = PNG_IMAGE_VERSION;
  if (!png_image_begin_read_from_file(&image, job.input.c_str()))
    throw std::runtime_error("bad PNG header");
  const std::size_t h = image.height, w = image.width, row = w * 3;
  if (!w || !h || w > 8192 || h > 8192 || w * h * 12 + 128 > (256u << 20))
    throw std::runtime_error("unsupported tensor size");
  image.format = PNG_FORMAT_BGR;
  std::vector<std::uint8_t> bgr(h * row);
  if (!png_image_finish_read(&image, nullptr, bgr.data(), 0, nullptr))
    throw std::runtime_error("bad PNG pixels");
  png_image_free(&image);
  if (!job.input_only())
    job.image("decoded", bgr.data(), h, w, row, bgr.size());

  // Real width is w, independent of the parent allocation or row alignment.
  const auto pitch = row + 11;
  std::vector<std::uint8_t> aligned(h * pitch, 0xff);
  const auto step = (w + 4) * 3, offset = step + 6;
  std::vector<std::uint8_t> parent((h + 2) * step, 0xfe);
  auto *roi = parent.data() + offset;
  for (std::size_t y = 0; y < h; ++y) {
    std::copy_n(bgr.data() + y * row, row, aligned.data() + y * pitch);
    std::copy_n(aligned.data() + y * pitch, row, roi + y * step);
  }
  // Still compute and consume the actual ROI regardless of the export request.
  if (!job.input_only()) {
    job.image("resized", aligned.data(), h, w, pitch, aligned.size());
    job.image("letterbox", roi, h, w, step, parent.size() - offset);
    job.geometry(w, h, 0, 0, 0, 0);
  }

  std::vector<float> input(3 * h * w);
  for (std::size_t c = 0; c < 3; ++c) {
#ifdef OLD_BGR_EXAMPLE
    const auto src = c; // Deliberately incorrect old input for a negative control.
#else
    const auto src = 2 - c;
#endif
    for (std::size_t y = 0; y < h; ++y)
      for (std::size_t x = 0; x < w; ++x)
        input[(c * h + y) * w + x] = roi[y * step + 3 * x + src] / 255.0f;
  }
  job.tensor(input.data(), input.size(), h, w);
  return 0;
} catch (const std::exception &e) {
  std::cerr << e.what() << '\n';
  return 2;
}
