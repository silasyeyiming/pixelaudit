// Example preprocessing boundary. No model or third-party runtime is needed.
#include <iostream>
#include <pixelaudit.hpp>
#include <pixelaudit_resident.hpp>
#include <png.h>
#include <vector>

static void produce() {
  pixelaudit::Live job;
  png_image img{};
  img.version = PNG_IMAGE_VERSION;
  if (!png_image_begin_read_from_file(&img, job.input.c_str()))
    throw std::runtime_error("PNG header");
  img.format = PNG_FORMAT_RGB;
  const auto h = img.height, w = img.width;
  std::vector<png_byte> rgb(PNG_IMAGE_SIZE(img));
  if (!png_image_finish_read(&img, nullptr, rgb.data(), 0, nullptr))
    throw std::runtime_error("PNG data");
  png_image_free(&img);
  const std::size_t n = std::size_t(h) * w;
  std::vector<float> input(n * 3);
  for (std::size_t c = 0; c < 3; c++) {
#ifdef PIXELAUDIT_EXAMPLE_BGR
    const auto channel = 2 - c; // Deliberately failing CI control, never used
                                // in a real-project test.
#else
    const auto channel = c;
#endif
    for (std::size_t i = 0; i < n; i++)
      input[c * n + i] = rgb[3 * i + channel] / 255.0f;
  }
  job.tensor(input.data(), input.size(), h, w);
}

int main() try {
  pixelaudit::serve(produce);
  return 0;
} catch (const std::exception &e) {
  std::cerr << e.what() << "\n";
  return 2;
}
