#pragma once

#include <charconv>
#include <cstdint>
#include <istream>
#include <string>
#include <string_view>

namespace desktop_game {
  // An unresolved connector is unambiguous only on a single-output desktop.
  inline bool on_capture(std::string_view capture, std::string_view active, bool single_output) {
    return capture == "-" ? single_output : !capture.empty() && capture == active;
  }

  inline bool started_during_session(std::uint64_t start, std::uint64_t session_start) {
    return session_start != 0 && start >= session_start;
  }

  // Use the actual foreground process, not a launcher, window title or a
  // background Steam session. Both native and Proton games can be windowed.
  inline bool game_environment(std::istream &environment) {
    bool name = false, directory = false;
    std::string item;
    for (int i = 0; i < 8192 && std::getline(environment, item, '\0'); ++i) {
      const auto separator = item.find('=');
      if (separator == std::string::npos || separator + 1 == item.size()) continue;
      const std::string_view key(item.data(), separator);
      if (key == "SteamAppId" || key == "SteamGameId" || key == "STEAM_COMPAT_APP_ID") {
        std::uint64_t id = 0;
        const auto end = item.data() + item.size();
        const auto parsed = std::from_chars(item.data() + separator + 1, end, id);
        if (parsed.ec == std::errc {} && parsed.ptr == end && id) return true;
      }
      if (key == "LUTRIS_GAME_UUID") return true;
      if (key == "GAME_NAME") name = true;
      if (key == "GAME_DIRECTORY") directory = true;
    }
    return name && directory;
  }

  // Standalone games may have no provider metadata. Fullscreen alone (e.g.
  // a browser playing a video) or a generic graphics library is not evidence.
  inline bool game_libraries(std::istream &maps, bool fullscreen) {
    bool sdl = false, vulkan = false;
    std::string line;
    while (std::getline(maps, line)) {
      const auto slash = line.rfind('/');
      if (slash == std::string::npos) continue;
      const auto file = std::string_view(line).substr(slash + 1);
      if (file == "UnityPlayer.so" || file == "UnityPlayer.dll" || file == "libsteam_api.so" ||
          file == "steam_api64.dll" || file == "steam_api.dll" || file == "libgodot.so") return true;
      if (fullscreen) {
        if (file.starts_with("libSDL2-") || file.starts_with("libSDL3.so")) sdl = true;
        if (file.starts_with("libvulkan.so")) vulkan = true;
        if (sdl && vulkan) return true;
      }
    }
    return false;
  }
}  // namespace desktop_game
