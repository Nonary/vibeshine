#pragma once

#include <cmath>
#include <nlohmann/json.hpp>
#include <stdexcept>
#include <string_view>

namespace platf::linux_private_display::configuration_policy {
  inline nlohmann::json parse_kscreen_configuration(std::string_view response) {
    auto configuration = nlohmann::json::parse(response);
    if (!configuration.contains("outputs") || !configuration["outputs"].is_array()) {
      throw std::runtime_error("KScreen response has no outputs array");
    }
    for (auto &output : configuration["outputs"]) {
      if (!output.contains("connected") || !output["connected"].is_boolean() || (output.contains("enabled") && !output["enabled"].is_boolean())) {
        throw std::runtime_error("KScreen output has an invalid connected or enabled flag");
      }
      // KScreen 6.8 omits "enabled" for outputs without the Disable capability.
      // Normalize live replies only. Persisted snapshots still require both flags.
      const bool connected = output["connected"].get<bool>();
      if (!output.contains("enabled")) {
        output["enabled"] = connected;
      }
      // KScreen serializes an unset QSize as (-1, -1). An inactive output
      // has no geometry to restore, so leave its unknown size absent.
      if ((!connected || !output["enabled"].get<bool>()) && output.contains("size") && output["size"] == nlohmann::json {{"width", -1}, {"height", -1}}) {
        output.erase("size");
      }
    }
    return configuration;
  }

  // kscreen-doctor can report a rejected SetConfigOperation and still exit 0.
  inline bool command_succeeded(bool exited_successfully, std::string_view out, std::string_view err) {
    constexpr std::string_view rejection = "applying config failed";
    return exited_successfully && out.find(rejection) == out.npos && err.find(rejection) == err.npos;
  }

  inline bool usable_current_mode(bool connected, bool enabled, unsigned width, unsigned height, double refresh, double scale) {
    return connected && enabled && width > 0 && height > 0 &&
           std::isfinite(refresh) && refresh > 0 && std::isfinite(scale) && scale > 0;
  }
}  // namespace platf::linux_private_display::configuration_policy
