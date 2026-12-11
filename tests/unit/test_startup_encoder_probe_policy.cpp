/**
 * @file tests/unit/test_startup_encoder_probe_policy.cpp
 * @brief Cold-start encoder-cache completion contracts.
 */
#include "../tests_common.h"

#include <src/platform/windows/startup_encoder_probe_policy.h>

namespace {
  using video::startup_encoder_probe_policy::should_defer_unattended_amf;
  using video::startup_encoder_probe_policy::should_probe;
  using video::startup_encoder_probe_policy::should_recover_stale_display;
  using video::startup_encoder_probe_policy::state;
  using video::startup_encoder_probe_policy::terminal_failure;
}  // namespace

TEST(StartupEncoderProbePolicy, ColdWindowsServiceDefersNativeAmf) {
  using namespace std::chrono_literals;
  const auto no_adapter_lookup = [] {
    ADD_FAILURE() << "Explicit encoder selection should not require adapter enumeration";
    return false;
  };

  EXPECT_TRUE(should_defer_unattended_amf(true, 21s, "amdvce_experimental", no_adapter_lookup));
  EXPECT_TRUE(should_defer_unattended_amf(true, 21s, "amdvce", no_adapter_lookup));
  EXPECT_FALSE(should_defer_unattended_amf(false, 21s, "amdvce_experimental", no_adapter_lookup));
  EXPECT_FALSE(should_defer_unattended_amf(true, 60s, "amdvce_experimental", no_adapter_lookup));
  EXPECT_FALSE(should_defer_unattended_amf(true, 21s, "amdvce_ffmpeg", no_adapter_lookup));
  EXPECT_FALSE(should_defer_unattended_amf(true, 21s, "software", no_adapter_lookup));
}

TEST(StartupEncoderProbePolicy, ColdAutomaticSelectionDefersWhenAmdMayBePresent) {
  using namespace std::chrono_literals;
  EXPECT_TRUE(should_defer_unattended_amf(true, 21s, "", [] { return true; }));
  EXPECT_FALSE(should_defer_unattended_amf(true, 21s, "", [] { return false; }));
}

TEST(StartupEncoderProbePolicy, BootDeferralAllowsStaleDisplayRecovery) {
  using namespace std::chrono_literals;
  const auto may_have_amd = [] { return true; };

  const bool deferred = should_defer_unattended_amf(true, 21s, "", may_have_amd);
  ASSERT_TRUE(deferred);
  EXPECT_TRUE(should_recover_stale_display(false, deferred));
  EXPECT_TRUE(should_recover_stale_display(true, false));
  EXPECT_FALSE(should_recover_stale_display(false, false));
}

TEST(StartupEncoderProbePolicy, RunsWithoutInteractiveDesktopState) {
  const state value {
    .cache_successful = false,
    .stream_active = false,
    .shutting_down = false,
    .attempts = 0,
    .max_attempts = 2,
  };
  EXPECT_TRUE(should_probe(value));
  EXPECT_FALSE(terminal_failure(value));
}

TEST(StartupEncoderProbePolicy, FailedAttemptRemainsRetryable) {
  const state value {
    .cache_successful = false,
    .stream_active = false,
    .shutting_down = false,
    .attempts = 1,
    .max_attempts = 2,
  };
  EXPECT_TRUE(should_probe(value));
  EXPECT_FALSE(terminal_failure(value));
}

TEST(StartupEncoderProbePolicy, SuccessfulCacheCompletesStartup) {
  const state value {
    .cache_successful = true,
    .stream_active = false,
    .shutting_down = false,
    .attempts = 1,
    .max_attempts = 2,
  };
  EXPECT_FALSE(should_probe(value));
  EXPECT_FALSE(terminal_failure(value));
}

TEST(StartupEncoderProbePolicy, RetryBudgetEndsInExplicitFailure) {
  const state value {
    .cache_successful = false,
    .stream_active = false,
    .shutting_down = false,
    .attempts = 2,
    .max_attempts = 2,
  };
  EXPECT_FALSE(should_probe(value));
  EXPECT_TRUE(terminal_failure(value));
}

TEST(StartupEncoderProbePolicy, ActiveSessionOwnsRuntimeLifecycle) {
  const state value {
    .cache_successful = false,
    .stream_active = true,
    .shutting_down = false,
    .attempts = 1,
    .max_attempts = 2,
  };
  EXPECT_FALSE(should_probe(value));
  EXPECT_FALSE(terminal_failure(value));
}

TEST(StartupEncoderProbePolicy, ShutdownStopsRetryWithoutReportingProbeFailure) {
  const state value {
    .cache_successful = false,
    .stream_active = false,
    .shutting_down = true,
    .attempts = 1,
    .max_attempts = 2,
  };
  EXPECT_FALSE(should_probe(value));
  EXPECT_FALSE(terminal_failure(value));
}
