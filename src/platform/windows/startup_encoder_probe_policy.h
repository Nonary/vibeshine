#pragma once

#include <chrono>
#include <string_view>

#include "src/amf/amf_lifecycle.h"

namespace video::startup_encoder_probe_policy {
  // Keep unattended AMF validation out of the early boot window for the
  // Windows service. Explicit stream requests use the normal probe path.
  template<class MayHaveAmdGpu>
  bool should_defer_unattended_amf(
    bool launched_by_service,
    std::chrono::milliseconds uptime,
    std::string_view encoder,
    MayHaveAmdGpu may_have_amd_gpu
  ) {
    return launched_by_service &&
           uptime < std::chrono::minutes {1} &&
           amf::lifecycle::encoder_selection_policy(encoder).include_experimental &&
           (!encoder.empty() || may_have_amd_gpu());
  }

  constexpr bool should_recover_stale_display(bool probe_succeeded, bool probe_deferred) noexcept {
    return probe_succeeded || probe_deferred;
  }

  struct state {
    bool cache_successful = false;
    bool stream_active = false;
    bool shutting_down = false;
    unsigned int attempts = 0;
    unsigned int max_attempts = 0;
  };

  // A failed attempt is retryable until the explicit startup budget is
  // exhausted. Merely recording that a probe was attempted is never a
  // completion condition.
  constexpr bool should_probe(const state &value) noexcept {
    return !value.cache_successful &&
           !value.stream_active &&
           !value.shutting_down &&
           value.attempts < value.max_attempts;
  }

  constexpr bool terminal_failure(const state &value) noexcept {
    return !value.cache_successful &&
           !value.stream_active &&
           !value.shutting_down &&
           value.max_attempts != 0 &&
           value.attempts >= value.max_attempts;
  }
}  // namespace video::startup_encoder_probe_policy
