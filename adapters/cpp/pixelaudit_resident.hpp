#pragma once
// Synchronous resident/1 adapter for a trusted single-threaded producer.
// Construct a fresh Live object inside produce(). Reserve stdout for framing.
#include <array>
#include <cstdlib>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace pixelaudit {
template <class F> void serve(F produce) {
  const auto mode = std::getenv("PIXELAUDIT_RESIDENT");
  if (!mode || std::string(mode) != "1") {
    produce();
    return;
  }
  std::cout << "READY\tpixelaudit.resident/1" << std::endl;
  std::size_t seq = 0;
  char line[4097];
  const std::array<const char *, 5> keys = {
      "PIXELAUDIT_CASE", "PIXELAUDIT_CHALLENGE", "PIXELAUDIT_INPUT",
      "PIXELAUDIT_OUTPUT", "PIXELAUDIT_CAPTURE_SCOPE"};
  while (std::cin.getline(line, sizeof line)) {
    std::istringstream in(line);
    std::array<std::string, 8> parts;
    for (auto &part : parts)
      if (!std::getline(in, part, '\t') || part.empty())
        throw std::runtime_error("invalid capture frame");
    if (!in.eof() || parts[0] != "RUN" || parts[1] != std::to_string(++seq) ||
        parts[4].size() != 64 || (parts[5] != "default" && parts[5] != "input"))
      throw std::runtime_error("invalid resident request");
    for (auto k : keys)
      if (::unsetenv(k))
        throw std::runtime_error("context reset");
    std::size_t i = 0;
    for (auto index : {2, 3, 6, 7, 5}) {
      const char *key = keys[i++];
      if (index == 5 && parts[5] == "default")
        continue;
      if (::setenv(key, parts[index].c_str(), 1))
        throw std::runtime_error("context setup");
    }
    produce();
    for (auto k : keys)
      if (::unsetenv(k))
        throw std::runtime_error("context reset");
    std::cout << "DONE";
    for (int j = 1; j <= 4; ++j)
      std::cout << '\t' << parts[j];
    std::cout << std::endl;
  }
  if (!std::cin.eof())
    throw std::runtime_error("oversize resident frame");
}
} // namespace pixelaudit
