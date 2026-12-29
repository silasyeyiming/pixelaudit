#define PIXELAUDIT_OPENCV
#include "pixelaudit.hpp"
#include <cassert>
#include <numeric>
int main(int argc, char **argv) {
  assert(argc == 2);
  cv::Mat parent(5, 8, CV_8UC3);
  std::iota(parent.data, parent.data + 120, 0);
  cv::Mat roi = parent(cv::Rect(2, 1, 4, 3));
  assert(!roi.isContinuous());
  pixelaudit::mat(argv[1], roi);
  parent.setTo(cv::Scalar::all(0));
}
