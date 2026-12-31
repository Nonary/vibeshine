/**
 * @file tests/unit/test_lossless_scaling.cpp
 */
#include "../tests_common.h"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <system_error>
#include <vector>

#include <src/utility.h>
#include <tools/playnite_launcher/lossless_scaling_policy.h>

namespace {

  using playnite_launcher::lossless::policy::restart_state;

  TEST(LosslessScalingRuntime, EnablesScalingWithoutFrameGeneration) {
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_enable_runtime(true, false));
  }

  TEST(LosslessScalingRuntime, PreservesLegacyFrameGenerationActivation) {
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_enable_runtime(false, true));
  }

  TEST(LosslessScalingRuntime, StaysDisabledWithoutEitherFeature) {
    EXPECT_FALSE(playnite_launcher::lossless::policy::should_enable_runtime(false, false));
  }

  TEST(LosslessScalingRestart, LaunchesWhenNoHelperRunning) {
    restart_state state;
    state.stopped = false;
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_launch_new_instance(state, false));
  }

  TEST(LosslessScalingRestart, SkipsWhenExistingHelperRunning) {
    restart_state state {.running_process_count = 1};
    state.stopped = false;
    EXPECT_FALSE(playnite_launcher::lossless::policy::should_launch_new_instance(state, false));
  }

  TEST(LosslessScalingRestart, LaunchesAfterStop) {
    restart_state state {.running_process_count = 1};
    state.stopped = true;
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_launch_new_instance(state, false));
  }

  TEST(LosslessScalingRestart, ForceLaunchOverridesState) {
    restart_state state {.running_process_count = 1};
    state.stopped = false;
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_launch_new_instance(state, true));
  }

  TEST(LosslessScalingFocusCandidate, FilteredCandidateRequiresWindow) {
    EXPECT_FALSE(playnite_launcher::lossless::policy::should_accept_focus_candidate(true, true, false));
  }

  TEST(LosslessScalingFocusCandidate, FilteredCandidateAcceptsMatchingWindowedProcess) {
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_accept_focus_candidate(true, true, true));
  }

  TEST(LosslessScalingFocusCandidate, FilteredCandidateRejectsPathMismatch) {
    EXPECT_FALSE(playnite_launcher::lossless::policy::should_accept_focus_candidate(true, false, true));
  }

  TEST(LosslessScalingFocusCandidate, UnfilteredCandidateStillRequiresWindow) {
    EXPECT_FALSE(playnite_launcher::lossless::policy::should_accept_focus_candidate(false, false, false));
    EXPECT_TRUE(playnite_launcher::lossless::policy::should_accept_focus_candidate(false, false, true));
  }

  TEST(LosslessScalingFilter, NormalizesAndJoinsExecutableNames) {
    EXPECT_EQ(
      playnite_launcher::lossless::policy::build_executable_filter({L"Re9.exe", L"helper.EXE"}),
      L"re9.exe;helper.exe"
    );
  }

  TEST(LosslessScalingFilter, KeepsResolvedOutsideExecutableInProfileFilterOnly) {
    namespace fs = std::filesystem;
    using playnite_launcher::lossless::policy::build_executable_filter;
    using playnite_launcher::lossless::policy::collect_executable_names;
    using playnite_launcher::lossless::policy::collect_executable_names_for_wait;

    const auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto root = fs::temp_directory_path() / ("lossless-scaling-filter-" + std::to_string(stamp));
    ASSERT_TRUE(fs::create_directory(root));
    auto cleanup = util::fail_guard([&] {
      std::error_code ec;
      fs::remove_all(root, ec);
    });

    const auto working_dir = root / "working";
    const auto game_exe = root / "bin" / "Game.EXE";
    ASSERT_TRUE(fs::create_directory(working_dir));
    ASSERT_TRUE(fs::create_directory(game_exe.parent_path()));
    ASSERT_TRUE(std::ofstream(working_dir / "Launcher.exe").is_open());
    ASSERT_TRUE(std::ofstream(game_exe).is_open());

    EXPECT_EQ(build_executable_filter(collect_executable_names(working_dir, game_exe)), L"game.exe");
    EXPECT_EQ(build_executable_filter(collect_executable_names(working_dir, std::nullopt)), L"launcher.exe");

    EXPECT_TRUE(collect_executable_names_for_wait(working_dir, game_exe).empty());
    const std::vector<std::wstring> installed_names {L"Launcher.exe"};
    EXPECT_EQ(collect_executable_names_for_wait(working_dir, working_dir / "Launcher.exe"), installed_names);
    EXPECT_EQ(collect_executable_names_for_wait(working_dir, std::nullopt), installed_names);
  }

  TEST(LosslessScalingLaunchExe, GameTargetDoesNotOverrideLosslessScalingPath) {
    auto selected = playnite_launcher::lossless::policy::select_launch_executable({
      .lossless_scaling = L"custom-lossless.exe",
      .game = L"game.exe",
    });
    ASSERT_TRUE(selected.has_value());
    EXPECT_EQ(*selected, L"custom-lossless.exe");
  }

  TEST(LosslessScalingLaunchExe, MissingLosslessScalingPathDoesNotLaunchGame) {
    auto selected = playnite_launcher::lossless::policy::select_launch_executable({
      .lossless_scaling = std::nullopt,
      .game = L"game.exe",
    });
    EXPECT_FALSE(selected.has_value());
  }

}  // namespace
