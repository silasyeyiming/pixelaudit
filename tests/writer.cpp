#include "pixelaudit.hpp"
#include <array>
#include <cassert>
#include <numeric>

int main() {
  int evaluated = 0;
  PIXELAUDIT_CAPTURE(++evaluated);
  assert(!evaluated);
  std::array<std::uint8_t, 120> raw{};
  std::iota(raw.begin(), raw.end(), 0);
  pixelaudit::hwc_u8("roi.npy", raw.data() + 30, 3, 4, 24, raw.size() - 30);
  raw.fill(0);
  std::array<float, 18> tensor{};
  std::iota(tensor.begin(), tensor.end(), 0.f);
  pixelaudit::nchw_f32("input.npy", tensor.data(), tensor.size(), 2, 3);
  tensor.fill(0);
  bool rejected = false;
  try {
    pixelaudit::hwc_u8("bad.npy", raw.data(), 4, 4, 24, 83);
  } catch (std::runtime_error &) {
    rejected = true;
  }
  assert(rejected);
  rejected = false;
  try {
    pixelaudit::nchw_f32("input.npy", tensor.data(), tensor.size(), 2, 3);
  } catch (std::runtime_error &) {
    rejected = true;
  }
  assert(rejected);
}
