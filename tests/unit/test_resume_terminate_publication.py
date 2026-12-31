#!/usr/bin/env python3
"""Run request reads of app_resume_terminate against concurrent config applies.

Compiles the production reset helper, remote control parser and publication,
hot-apply lock entry, display transition, and remote_session decisions. Runs
the nvhttp busy-state check, catalogue projection and cached-tile launch gate.
Exercises the save decision with in-memory files. HTTP transport, JSON and
display side effects are not compiled. Unrelated config fields are value-initialized.

Deterministic pauses check every stage of an apply that overlaps a request:
requests never wait for the apply write gate and never see the reset default
or a half-applied value. Free-running applies then race request reads, under
ThreadSanitizer when the compiler and host can run it.
"""
import os
import pathlib
import subprocess
import sys
import tempfile

root = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[2]
compiler = sys.argv[2] if len(sys.argv) > 2 else "c++"
config = (root / "src/config.cpp").read_text(encoding="utf-8")
nvhttp = (root / "src/nvhttp.cpp").read_text(encoding="utf-8")
http = (root / "src/confighttp.cpp").read_text(encoding="utf-8")


def between(source, start, end):
    first = source.index(start)
    return source[first:source.index(end, first)]


def function(source, first):
    begin = source.index(first)
    depth = 0
    for end in range(source.index("{", begin), len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if depth == 0:
            return source[begin:end + 1] + "\n"
    raise ValueError("unterminated function")


hot_policy = function(http, "    bool is_rtx_hdr_live_key(") + function(http, "    bool can_hot_apply_during_session(")
save = function(http, "  static void save_and_apply_config(")
post = function(http, "  void saveConfig(")
removed_keys = between(post, "      const auto previous = config::parse_config(", "      save_and_apply_config(")
for handler in (post, function(http, "  void patchConfig(")):
    assert "save_and_apply_config(" in handler
parser = between(config, "  bool endline(char ch)", "  void string_f(")
publication_state = between(config, "    std::atomic<remote_control_settings_t> g_remote_controls", "\n") + "\n"
getter = function(config, "  remote_control_settings_t get_remote_control_settings() {")
reset = function(config, "    void reset_runtime_config_to_defaults() {")
apply_entry = between(config, "  remote_control_settings_t apply_config(", "#ifndef __ANDROID__")
helpers = between(config, "  void string_f(", "  void string_restricted_f(")
to_bool = function(config, "  bool to_bool(std::string &boolean) {")
bool_f = function(config, "  void bool_f(std::unordered_map<std::string, std::string> &vars, const std::string &name, bool &input) {")
parse = between(config, "    remote_control_settings_t remote_controls;", '    generic_f(vars, "dd_configuration_option"')
apply_return = between(config, "    return remote_controls;", "\n  }")
startup = between(config, "      const auto remote_controls = apply_config(", "      config_loaded = true;")
hot_entry = between(config, "  void apply_config_now(const display_transition::before_mutation_f &before_display_mutation) {", "    try {")
hot_install = between(config, "      remote_control_settings_t remote_controls;", "        if (sunshine.session_history_enabled")
hot_finish = between(config, "      display_transition::apply(", "    } catch")
deferred_state = between(config, "    std::atomic<bool> g_deferred_reload", "\n") + "\n"
deferred_reload = function(config, "  void mark_deferred_reload(") + function(config, "  void maybe_apply_deferred(")
toggle_apply = function(config, "  void apply_app_resume_terminate_now(")
assert config.count("g_remote_controls.store(") == 3
assert startup.count("g_remote_controls.store(") == hot_finish.count("g_remote_controls.store(") == 1

# Match the request code itself so wrapping the calls or editing comments is harmless.
serverinfo = between(nvhttp, "  void serverinfo(", '    tree.put("root.currentgame"')
serverinfo = serverinfo[serverinfo.index("const auto remote_controls ="):]
applist = between(nvhttp, "auto projection = remote_session::project(", ";") + ";\n"
launch = nvhttp[nvhttp.index("  void launch("):]
launch_gate = between(launch, "const auto remote_controls =", "const auto decision = remote_session::dispatch(")
terminate_check = between(launch, "remote_session::requires_termination_confirmation(", ") {")
for name, statement in {"serverinfo": serverinfo, "applist": applist, "launch": launch_gate}.items():
    # Each request path must read the published value, never the reset-in-progress config objects.
    assert statement.count("config::get_remote_control_settings()") == 1, name
    assert "config::video" not in statement, name
assert launch_gate.count("        return;\n") == 1
launch_gate = launch_gate.replace("        return;\n", "        return false;\n")

program = r'''
#include "src/config.h"
#include "src/config_key.h"
#include "src/utility.h"
#include "src/remote_session.h"
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <iostream>
#include <mutex>
#include <optional>
#include <set>
#include <shared_mutex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <vector>
#define BOOST_LOG(level) std::cerr
using namespace std::literals;
// Scheduling hooks are fixture-only. Production has no hooks or extra locks.
std::function<void(int)> apply_test_hook = [](int) {};
namespace proc::catalog { struct config_apply_scope { ~config_apply_scope() {} }; }
namespace config {
std::shared_mutex g_apply_gate;
std::mutex g_apply_mutex;
std::unordered_map<std::string, std::string> fixture_hot_vars;
''' + publication_state + getter + deferred_state + r'''
video_t video {}, default_video {};
audio_t audio {}, default_audio {};
stream_t stream {}, default_stream {};
input_t input {}, default_input {};
frame_limiter_t frame_limiter {}, default_frame_limiter {};
rtss_t rtss {}, default_rtss {};
lossless_scaling_t lossless_scaling {}, default_lossless_scaling {};
sunshine_t sunshine {}, default_sunshine {};
''' + reset + parser + helpers + to_bool + bool_f + r'''
// The production entry calls the full production reset before this option block.
''' + apply_entry + r'''
  (void) control_peer_timeout;
  apply_test_hook(1); // actual reset completed; the setting is still local/default
''' + parse + r'''
  apply_test_hook(2); // actual parse completed; not yet published
  apply_test_hook(3); // stand-in for the omitted unrelated parse/side effects
''' + apply_return + r'''
}
void load_at_startup(std::unordered_map<std::string, std::string> vars) {
''' + startup + r'''
}
bool active_stream = true;
bool has_active_stream_sessions() { return active_stream; }
// Only the idle display-recovery case reaches the revert callback. Failures
// propagate to the fixture in place of the production logging handler.
''' + hot_entry + r'''
    auto vars = fixture_hot_vars; // each reload reads the same saved file until the next write
''' + hot_install + r'''
        apply_test_hook(4); // settings reload after apply_config returns
        return display_transition::state_t {!active_stream, true, true, false};
      };
      auto revert_after_configuration = [](const auto &) { apply_test_hook(5); };
''' + hot_finish + r'''
    apply_test_hook(6); // published while the writer still holds the gate
  }
''' + deferred_reload + r'''
std::unordered_map<std::string, std::string> command_line_overrides;
void merge_config_overrides(std::unordered_map<std::string, std::string> &vars,
                            const std::unordered_map<std::string, std::string> &overrides) {
  for (const auto &[key, value] : overrides) vars[key] = value;
}
''' + toggle_apply + r'''
}
using config::has_active_stream_sessions;
namespace file_handler {
std::string persisted;
bool fail_write = false;
std::string read_file(const char *) { return persisted; }
int write_file(const char *, const std::string &contents) {
  if (fail_write) return -1;
  persisted = contents;
  config::fixture_hot_vars = config::parse_config(contents);
  return 0;
}
}
namespace nlohmann { using json = std::unordered_map<std::string, bool>; }
using resp_https_t = nlohmann::json *;
using req_https_t = int;
void bad_request(resp_https_t response, req_https_t, const char *) { (*response)["status"] = false; }
void send_response(resp_https_t response, nlohmann::json output) { *response = std::move(output); }
#ifdef _WIN32
void reconcile_vulkan_hdr_layer_from_body(const nlohmann::json &) {}
#endif
''' + hot_policy + save + r'''
// The HTTP adapters supply the serialized file after merging a PATCH, or
// the replacement file for POST. Include removed keys only for POST.
auto save_settings(std::set<std::string> changed_keys, const std::string &contents, bool replace = false) {
  nlohmann::json response;
  const std::string config_file = "fixture";
  if (replace) {
''' + removed_keys + r'''
  }
  save_and_apply_config(&response, 0, {}, config_file, contents, changed_keys);
  return response;
}

struct tree_t {
  void put(const char *, int) {}
  void put(const char *, const char *) {}
};
struct remote_role_gate_snapshot_t {
  remote_session::owner_t owner;
  bool active {};
};

const remote_session::app_t game_app {42, "game-uuid", "Game", false};
const std::vector<remote_session::app_t> configured {game_app, {77, "other-uuid", "Other", false}};
// Another client owns the running game; the caller is a second paired device.
const remote_session::game_t running_game {.running = true, .owner_uuid = "owner", .generation = 1, .app = game_app};
const remote_session::caller_t viewer {.uuid = "viewer", .paired = true, .may_view = true, .may_launch = true, .may_terminate = true};
const std::vector<remote_session::control_e> controls {
  remote_session::control_e::resume, remote_session::control_e::terminate,
  remote_session::control_e::running_game, remote_session::control_e::input, remote_session::control_e::monitor,
};

struct scenario_t {
  const char *name;
  remote_role_gate_snapshot_t remote_gate;
};
const std::vector<scenario_t> scenarios {
  {"no remote session", {}},
  {"another client's remote session", {.owner = {}, .active = true}},
  {"caller's Remote Input", {.owner = {.role = remote_session::role_e::input}, .active = true}},
  {"caller's Remote Monitor", {.owner = {.role = remote_session::role_e::monitor, .retained = true, .ready = true}, .active = true}},
};

struct view_t {
  bool free {};
  std::int32_t current_game {};
  std::vector<std::int32_t> ids;
  bool operator==(const view_t &) const = default;
  bool shows(std::initializer_list<std::int32_t> any) const {
    return std::any_of(ids.begin(), ids.end(), [&](auto id) { return std::find(any.begin(), any.end(), id) != any.end(); });
  }
};
view_t summarize(const remote_session::projection_t &projection) {
  view_t view {projection.free, projection.current_game, {}};
  for (const auto &entry : projection.catalogue) view.ids.push_back(entry.id);
  return view;
}

// Each function below is one request, built around the production statement.
bool serverinfo_busy(const remote_role_gate_snapshot_t &remote_gate) {
  const auto &caller = viewer;
  const auto &game = running_game;
  const int pair_status = 1;
  tree_t tree;
''' + serverinfo + r'''
  return expose_active_game;
}
view_t applist_view(const remote_role_gate_snapshot_t &remote_gate) {
  const auto &caller = viewer;
  const auto &game = running_game;
  const auto &remote_configured_apps = configured;
''' + applist + r'''
  return summarize(projection);
}
bool launch_allowed(remote_session::control_e synthetic_control, const remote_role_gate_snapshot_t &remote_gate,
                    bool *confirmation = nullptr) {
  const auto &owner = remote_gate.owner;
  tree_t tree;
''' + launch_gate + r'''
  if (synthetic_control == remote_session::control_e::terminate && confirmation) {
    const bool caller_owns_active_game = false;
    *confirmation = ''' + terminate_check + r''';
  }
  return true;
}

struct decisions_t {
  bool busy {};
  view_t view;
  std::vector<bool> launch;
  bool operator==(const decisions_t &) const = default;
};
decisions_t expected(const scenario_t &scenario, bool value) {
  const auto &gate = scenario.remote_gate;
  decisions_t result {
    remote_session::exposes_active_game(viewer, running_game, gate.owner, gate.active, false, value),
    summarize(remote_session::project(viewer, running_game, gate.owner, configured, gate.active, value)),
    {},
  };
  for (const auto control : controls) result.launch.push_back(remote_session::control_enabled(control, gate.owner.role, value, gate.active));
  return result;
}

// Every request sees exactly this completed value.
void check(const scenario_t &scenario, bool value) {
  const auto want = expected(scenario, value);
  assert(serverinfo_busy(scenario.remote_gate) == want.busy);
  assert(applist_view(scenario.remote_gate) == want.view);
  for (std::size_t i = 0; i != controls.size(); ++i) assert(launch_allowed(controls[i], scenario.remote_gate) == want.launch[i]);
}
// While values alternate, each request sees one completed value or the other.
void check_either(const scenario_t &scenario) {
  const auto on = expected(scenario, true), off = expected(scenario, false);
  const auto busy = serverinfo_busy(scenario.remote_gate);
  assert(busy == on.busy || busy == off.busy);
  const auto view = applist_view(scenario.remote_gate);
  assert(view == on.view || view == off.view);
  for (std::size_t i = 0; i != controls.size(); ++i) {
    const auto allowed = launch_allowed(controls[i], scenario.remote_gate);
    assert(allowed == on.launch[i] || allowed == off.launch[i]);
  }
}

void prepare_settings(const std::optional<std::string> &value) {
  config::fixture_hot_vars = {{"realtime_stats_enabled", "true"}};
  if (value) {
    config::fixture_hot_vars.emplace("app_resume_terminate", *value);
    config::fixture_hot_vars.emplace("remote_monitor_confirm_app_replacement", *value);
    config::fixture_hot_vars.emplace("remote_monitor_terminate_on_first_request", *value == "true" ? "false" : "true");
  }
}

void check_snapshot(std::optional<bool> expected_value = {}) {
  const auto settings = config::get_remote_control_settings();
  if (expected_value) assert(settings.app_resume_terminate == *expected_value);
  // The fixture alternates two policies. No request may observe a mix.
  assert(settings.confirm_app_replacement == settings.app_resume_terminate);
  assert(settings.terminate_on_first_request != settings.app_resume_terminate);
}

void apply(const std::optional<std::string> &value) {
  prepare_settings(value);
  config::apply_config_now({});
}

// Pause a real apply at `stage` while requests run against it.
void overlap(int stage, bool before, const std::optional<std::string> &next, bool expected_before,
             bool expected_after, bool fail = false) {
  config::active_stream = stage != 5;
  apply(before ? "true" : "false");
  check(scenarios.front(), before);
  std::mutex mutex;
  std::condition_variable cv;
  bool reached = false, proceed = false, caught = false;
  apply_test_hook = [&](int current) {
    if (current != stage) return;
    std::unique_lock lock(mutex);
    reached = true;
    cv.notify_one();
    cv.wait(lock, [&] { return proceed; });
    if (fail) throw std::runtime_error("fixture late apply failure");
  };
  // An unrelated key comes along so a save that leaves the setting alone is covered too.
  prepare_settings(next);
  std::thread writer([&] {
    try { config::apply_config_now({}); }
    catch (const std::runtime_error &) { caught = true; }
  });
  {
    std::unique_lock lock(mutex);
    cv.wait(lock, [&] { return reached; });
  }
  // The writer owns the apply gate; requests neither wait for it nor see a partial value.
  assert(!config::g_apply_gate.try_lock_shared());
  check_snapshot(expected_before);
  for (const auto &scenario : scenarios) check(scenario, expected_before);
  {
    std::lock_guard lock(mutex);
    proceed = true;
  }
  cv.notify_one();
  writer.join();
  apply_test_hook = [](int) {};
  assert(caught == fail);
  check_snapshot(expected_after);
  for (const auto &scenario : scenarios) check(scenario, expected_after);
}

// Free-running applies race request threads across every scenario.
std::uint64_t hammer(const std::vector<std::string> &values, bool either, int applies, bool toggle_only = false) {
  constexpr int reader_count = 3;
  std::atomic_bool run {true};
  std::atomic<int> ready {0};
  std::atomic<std::uint64_t> reads {0};
  std::vector<std::thread> readers;
  for (int r = 0; r != reader_count; ++r) {
    readers.emplace_back([&, r] {
      bool counted = false;
      for (std::size_t i = r; run.load(std::memory_order_acquire); ++i) {
        const auto &scenario = scenarios[i % scenarios.size()];
        if (toggle_only) {
          const auto settings = config::get_remote_control_settings();
          assert(settings.confirm_app_replacement && !settings.terminate_on_first_request);
        } else {
          check_snapshot();
        }
        if (either) check_either(scenario);
        else check(scenario, false);
        reads.fetch_add(1, std::memory_order_relaxed);
        if (!counted) {
          counted = true;
          ready.fetch_add(1, std::memory_order_release);
        }
      }
    });
  }
  while (ready.load(std::memory_order_acquire) != reader_count) std::this_thread::yield();
  for (int i = 0; i != applies; ++i) {
    const auto &value = values[i % values.size()];
    if (toggle_only) config::apply_app_resume_terminate_now("app_resume_terminate = " + value);
    else apply(value);
  }
  run.store(false, std::memory_order_release);
  for (auto &reader : readers) reader.join();
  assert(reads.load() > 0);
  return reads.load();
}

int main() {
  // Before the first apply the setting reads as its default.
  check_snapshot(true);
  check(scenarios.front(), true);
  config::load_at_startup({{"app_resume_terminate", "false"}});
  check(scenarios.front(), false);
  // /serverinfo also serves public HTTP discovery. It must not disclose the
  // active application's ID and UUID to callers without a paired identity.
  assert(!remote_session::exposes_active_game({}, running_game, {}, false, false, false));

  // A previously deferred save is on disk, but must not become live just
  // because the user toggles catalogue entries in a separate PATCH.
  const std::string pending = "remote_monitor_terminate_on_first_request = true\n"
                              "remote_monitor_confirm_app_replacement = false\n";
  const std::string enabled = "app_resume_terminate = true\n";
  const std::string disabled = "app_resume_terminate = false\n";
  const std::set<std::string> toggle {"app_resume_terminate"};
  assert(save_settings({"remote_monitor_terminate_on_first_request", "remote_monitor_confirm_app_replacement"},
                       pending + disabled).at("deferred"));
  config::video.qp = 42;
  file_handler::fail_write = true;
  assert(!save_settings(toggle, pending + enabled).at("status"));
  check(scenarios.front(), false);
  file_handler::fail_write = false;
  assert(save_settings(toggle, pending + enabled).at("appliedNow"));
  check(scenarios.front(), true);
  assert(!config::get_remote_control_settings().terminate_on_first_request);
  assert(save_settings(toggle, pending + disabled).at("appliedNow"));
  check(scenarios.front(), false);
  assert(save_settings(toggle, pending).at("appliedNow"));
  check(scenarios.front(), true);
  config::command_line_overrides = {{"app_resume_terminate", "off"}};
  assert(save_settings(toggle, pending + enabled).at("appliedNow"));
  check(scenarios.front(), false);
  config::command_line_overrides.clear();
  assert(save_settings(toggle, pending + disabled).at("appliedNow"));
  assert(config::video.qp == 42 && config::g_deferred_reload.load());
  assert(!config::get_remote_control_settings().terminate_on_first_request);

  // Both settings UIs can batch the toggle with another live key. A full
  // reload for that key must leave both deferred confirmation rules alone.
  const std::string stats = "realtime_stats_enabled = true\n";
  const auto mixed = save_settings({"app_resume_terminate", "realtime_stats_enabled"}, pending + enabled + stats);
  assert(mixed.at("appliedNow") && !mixed.at("deferred"));
  config::maybe_apply_deferred();
  assert(config::g_deferred_reload.load());
  check(scenarios.front(), true);
  assert(!config::get_remote_control_settings().terminate_on_first_request);
  assert(config::get_remote_control_settings().confirm_app_replacement);
  config::active_stream = false;
  config::maybe_apply_deferred();
  assert(!config::g_deferred_reload.load());
  assert(config::get_remote_control_settings().terminate_on_first_request);
  assert(!config::get_remote_control_settings().confirm_app_replacement);
  config::active_stream = true;
  assert(save_settings(toggle, pending + disabled + stats).at("appliedNow"));
  check(scenarios.front(), false);

  // Replacing the file also removes the confirmation rules, so the toggle must
  // wait for the full reload. Dropping just the toggle restores its default.
  assert(save_settings(toggle, enabled, true).at("deferred"));
  check(scenarios.front(), false);
  assert(save_settings({}, "", true).at("appliedNow"));
  check(scenarios.front(), true);
  assert(config::get_remote_control_settings().terminate_on_first_request);
  assert(!config::get_remote_control_settings().confirm_app_replacement);
  config::active_stream = false;
  config::maybe_apply_deferred();
  check_snapshot(true);
  config::active_stream = true;
  assert(save_settings({"port", "app_resume_terminate"}, disabled + "port = 1234\n").at("restartRequired"));
  check(scenarios.front(), true);

  // Confirmation rules can also be configured independently of visibility.
  const auto &gate = scenarios.front().remote_gate;
  assert(remote_session::arm_or_confirm_app_replacement(viewer.uuid, running_game.generation, 77) ==
         remote_session::app_replacement_confirmation_e::prompt);
  config::fixture_hot_vars = {{"remote_monitor_confirm_app_replacement", "false"},
                              {"remote_monitor_terminate_on_first_request", "true"}};
  config::apply_config_now({});
  assert(!serverinfo_busy(gate));
  bool confirm = true;
  assert(launch_allowed(remote_session::control_e::terminate, gate, &confirm) && !confirm);
  remote_session::clear_app_replacement_confirmation(viewer.uuid);
  config::fixture_hot_vars = {{"app_resume_terminate", "false"}};
  config::apply_config_now({});
  for (const auto &scenario : scenarios) check(scenario, false);
  assert(launch_allowed(remote_session::control_e::terminate, scenarios[1].remote_gate, &confirm) && confirm);
  assert(remote_session::arm_or_confirm_app_replacement(viewer.uuid, running_game.generation, 77) ==
         remote_session::app_replacement_confirmation_e::prompt);
  apply(std::nullopt);
  assert(serverinfo_busy(gate));
  assert(launch_allowed(remote_session::control_e::terminate, gate, &confirm) && confirm);
  remote_session::clear_app_replacement_confirmation(viewer.uuid);

  // The setting must change what a second device sees when no remote session
  // is active, or the race checks below could not tell the values apart.
  const auto on = expected(scenarios.front(), true), off = expected(scenarios.front(), false);
  assert(!on.busy && off.busy);
  assert(on.view.shows({remote_session::resume_id, remote_session::secondary_resume_id}));
  assert(on.view.shows({remote_session::terminate_id, remote_session::secondary_terminate_id}));
  assert(!off.view.shows({remote_session::resume_id, remote_session::secondary_resume_id,
                          remote_session::terminate_id, remote_session::secondary_terminate_id}));
  assert(on.launch[0] && on.launch[1] && !off.launch[0] && !off.launch[1]);
  // While any Remote Input or Remote Monitor is active, the pair is back regardless.
  for (std::size_t i = 1; i != scenarios.size(); ++i) {
    assert(expected(scenarios[i], true) == expected(scenarios[i], false));
  }

  for (int stage : {1, 2, 3, 4, 5}) {
    // A save that keeps the setting off never shows the reset default (on).
    overlap(stage, false, "false", false, false);
    overlap(stage, false, std::nullopt, false, true);  // removing the key restores the default
    overlap(stage, false, "true", false, true);
    overlap(stage, true, "false", true, false);
    overlap(stage, true, "off", true, false);
    // A failed apply leaves the last completed value in place.
    overlap(stage, false, "true", false, false, true);
    overlap(stage, true, "false", true, true, true);
  }
  // The release store is the cutover, even before the writer releases the gate.
  overlap(6, false, "true", true, true);
  overlap(6, true, "false", false, false);
  overlap(6, false, "false", false, false);

  apply("false");
  const auto steady = hammer({"false", "no"}, false, 5000);
  const auto toggling = hammer({"true", "false"}, true, 5000);
  apply("true");
  const auto patches = hammer({"false", "true"}, true, 5000, true);
  std::printf("toggle-only reads=%llu\n", (unsigned long long) patches);
  std::printf("steady reads=%llu toggling reads=%llu\n", (unsigned long long) steady, (unsigned long long) toggling);
}
'''

TSAN_PROBE = r'''
#include <atomic>
#include <thread>
int main() {
  std::atomic<int> value {0};
  std::thread worker([&] { value.store(1, std::memory_order_release); });
  worker.join();
  return value.load(std::memory_order_acquire) == 1 ? 0 : 1;
}
'''


def thread_sanitizer_flags(directory):
    """Use ThreadSanitizer only where this compiler can build and run it."""
    probe = pathlib.Path(directory) / "tsan_probe.cpp"
    binary = pathlib.Path(directory) / "tsan_probe"
    probe.write_text(TSAN_PROBE)
    flags = ["-fsanitize=thread", "-g"]
    try:
        subprocess.run([compiler, "-std=c++23", "-pthread", *flags, str(probe), "-o", str(binary)],
                       check=True, capture_output=True, timeout=120)
        subprocess.run([str(binary)], check=True, capture_output=True, timeout=30)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return []
    return flags


with tempfile.TemporaryDirectory(prefix="resume-terminate-publication-") as directory:
    sanitizer = thread_sanitizer_flags(directory)
    src = pathlib.Path(directory) / "test.cpp"
    remote_session = pathlib.Path(directory) / "remote_session.o"
    binary = pathlib.Path(directory) / "test"
    src.write_text(program, encoding="utf-8")
    common = [compiler, "-std=c++23", "-O1", "-pthread", *sanitizer, "-I", str(root)]
    # Production remote_session.cpp builds with the project's own warning set.
    subprocess.run([*common, "-c", str(root / "src/remote_session.cpp"), "-o", str(remote_session)], check=True)
    subprocess.run([*common, "-Wall", "-Wextra", "-Werror", "-Wno-missing-field-initializers",
                    str(src), str(remote_session), "-o", str(binary)], check=True)
    # halt_on_error turns any reported race into a failing exit status.
    env = dict(os.environ, TSAN_OPTIONS="halt_on_error=1 second_deadlock_stack=1") if sanitizer else None
    subprocess.run([str(binary)], check=True, timeout=120, env=env)
print("app_resume_terminate publication: staged overlaps, failed applies and concurrent request reads passed"
      + (" under ThreadSanitizer" if sanitizer else " (ThreadSanitizer unavailable for this compiler)"))
