"""Exercise actual legacy boot/session recovery with a recording controller.

Only OS/storage-loading collaborators are replaced. Recovery, eligibility,
stable-read/quiet-period gates, cancellation, and filesystem tier promotion are
extracted from production. Hard-coded clock/sleep leaves use a virtual clock.
--legacy-source supports before/after negative controls; --emit-only prepares
the translation unit and extraction manifest without compiling or running it.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile


def function(source, signature):
    tokens = re.findall(r"[A-Za-z_]\w*|::|[^\w\s]", signature)
    match = re.search(r"\s*".join(re.escape(token) for token in tokens), source)
    if match is None:
        raise ValueError(f"Production function not found: {signature}")
    start = match.start()
    # Default arguments such as std::stop_token st = {} contain braces before
    # the function body. Finish the parameter list before looking for it.
    end = source.index("(", start) + 1
    parentheses = 1
    while parentheses:
        parentheses += (source[end] == "(") - (source[end] == ")")
        end += 1
    end = source.index("{", end) + 1
    depth = 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
parser.add_argument("--legacy-source", type=Path)
parser.add_argument("--compiler", default="g++")
parser.add_argument("--emit-only", type=Path)
parser.add_argument("--cases", help="Comma-separated case names; defaults to every case")
args = parser.parse_args()
path = args.legacy_source or args.repo / "tools/display_settings_helper.cpp"
legacy = path.read_text()
manifest = {"source": str(path), "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "extractions": {}}


def extract(signature):
    original = function(legacy, signature)
    transformed = original.replace("std::chrono::steady_clock", "FixtureClock").replace(
        "std::this_thread::sleep_for", "fixture_sleep")
    manifest["extractions"][signature] = {
        "original_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "compiled_sha256": hashlib.sha256(transformed.encode()).hexdigest(),
        "clock_leaf_substitutions": original.count("std::chrono::steady_clock")
        + original.count("std::this_thread::sleep_for"),
    }
    return transformed


controller_methods = "\n".join(extract(signature) for signature in (
    "static std::string normalize_device_id(", "static bool contains_ci(",
    "static bool equals_ci(", "static bool is_virtual_display_device(",
    "static bool is_active_display_device(",
))
filter_call = "return found->second;"
if "filter_loaded_snapshot(" in legacy:
    controller_methods += "\n" + extract("std::optional<LoadedSnapshot> filter_loaded_snapshot(")
    filter_args = "found->second, path, missing_device"
    if "bool allow_missing_devices = false" in legacy:
        filter_args += ", allow_missing_devices"
    filter_call = f"return filter_loaded_snapshot({filter_args});"
if "live_desktop_to_preserve(" in legacy:
    controller_methods += extract(
        "std::optional<display_device::DisplaySettingsSnapshot> live_desktop_to_preserve(")
service_methods = "\n".join(extract(signature) for signature in (
    "static display_device::ActiveTopology canonical_topology(",
    "static bool equal_snapshots_strict(", "bool read_stable_snapshot(",
    "bool quiet_period(", "bool promote_current_snapshot_to_previous(",
    "void clear_session_restore_snapshots_after_golden(", "bool should_skip_golden(",
    "bool apply_golden_and_confirm(", "bool apply_session_snapshot_from_path(",
    "bool try_restore_once_if_valid(", "static void restore_poll_proc(",
))
service_methods += "\ntemplate<typename CancelPredicate>\n" + extract("static bool wait_with_cancel(")
boot = legacy[legacy.index('Display helper started in restore mode (--restore flag)'):]
assignment = re.search(r"state\.preserve_active_physical_primary\.store\([^;]+;", boot)
boot_assignment = assignment.group() if assignment else "(void) state;"
# A missing pre-fix startup flag must cause a runtime regression, not an
# extraction/compilation failure. The old recovery methods never read this stub.
field = re.search(r"std::atomic<bool> preserve_active_physical_primary\s*\{[^}]*\};", legacy)
flag_declaration = field.group() if field else "std::atomic<bool> preserve_active_physical_primary {false};"
manifest["boot_assignment"] = boot_assignment
manifest["flag_declaration"] = flag_declaration

program = r'''
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cctype>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <iterator>
#include <map>
#include <mutex>
#include <optional>
#include <set>
#include <stop_token>
#include <string>
#include <utility>
#include <vector>
#include "src/platform/windows/legacy_restore_event_policy.h"
#include "src/platform/windows/recovery_status.h"
using namespace std::chrono_literals;
namespace recovery = display_helper::recovery_status;
namespace fs = std::filesystem;
struct FixtureClock {
  static inline std::chrono::steady_clock::time_point value {};
  static auto now() { return value; }
};
void fixture_sleep(std::chrono::milliseconds duration) { FixtureClock::value += duration; }
void refresh_shell_after_display_change() {}
void delete_restore_scheduled_task() {}
struct NullLog { template<class T> NullLog &operator<<(const T &) { return *this; } };
#define BOOST_LOG(level) NullLog {}
namespace display_device {
  using ActiveTopology = std::vector<std::vector<std::string>>;
  enum class DeviceEnumerationDetail { Minimal };
  struct EnumeratedDevice {
    std::string m_device_id, m_display_name, m_friendly_name;
    struct Edid { std::string m_manufacturer_id; };
    std::optional<Edid> m_edid;
    std::optional<int> m_info;
  };
  using EnumeratedDeviceList = std::vector<EnumeratedDevice>;
  struct DisplaySettingsSnapshot {
    ActiveTopology m_topology;
    std::map<std::string, int> m_modes;
    std::map<std::string, std::optional<bool>> m_hdr_states;
    std::string m_primary_device;
    std::map<std::string, std::pair<int, int>> m_origins;
    bool operator==(const DisplaySettingsSnapshot &) const = default;
  };
  bool equalDisplayModes(const auto &a, const auto &b) { return a == b; }
}
using Snapshot = display_device::DisplaySettingsSnapshot;
Snapshot snapshot(std::initializer_list<std::string> ids) {
  Snapshot result;
  for (const auto &id : ids) { result.m_topology.push_back({id}); result.m_modes[id] = 60; }
  if (!ids.size()) return result;
  result.m_primary_device = *ids.begin();
  return result;
}
struct DisplayController {
  using layout_rotation_map_t = std::map<std::string, int>;
  struct LoadedSnapshot {
    Snapshot snapshot;
    int snapshot_version = 2;
    bool has_layout_data = false;
    layout_rotation_map_t layout_rotations;
  };
  static constexpr int snapshot_layout_version_latest = 2;
  Snapshot live;
  display_device::EnumeratedDeviceList devices;
  std::map<fs::path, LoadedSnapshot> files;
  std::vector<std::string> exclusions;
  layout_rotation_map_t live_rotations;
  std::vector<Snapshot> applied;
  mutable int captures = 0;
  mutable int enumerations = 0;
  std::function<void(int)> on_capture;
  std::function<void(int)> on_enumerate;
  bool enumeration_known = true;
  Snapshot snapshot() const {
    ++captures;
    if (on_capture) on_capture(captures);
    return live;
  }
  bool is_topology_valid(const Snapshot &s) const {
    std::set<std::string> ids;
    if (s.m_topology.empty()) return false;
    for (const auto &group : s.m_topology) {
      if (group.empty() || group.size() > 2) return false;
      for (const auto &id : group) if (id.empty() || !ids.insert(id).second) return false;
    }
    return true;
  }
  auto enumerate_nonempty_devices_known(display_device::DeviceEnumerationDetail) const
      -> std::optional<display_device::EnumeratedDeviceList> {
    ++enumerations;
    if (on_enumerate) on_enumerate(enumerations);
    if (!enumeration_known || devices.empty()) return std::nullopt;
    return devices;
  }
  auto snapshot_exclusions_copy() const { return exclusions; }
  const auto &enumerate_devices(display_device::DeviceEnumerationDetail) const { return devices; }
  auto missing_devices_for_topology(const display_device::ActiveTopology &topology) const {
    std::vector<std::string> missing;
    for (const auto &group : topology) for (const auto &id : group) {
      if (std::none_of(devices.begin(), devices.end(), [&](const auto &d) {
            return normalize_device_id(d.m_device_id) == normalize_device_id(id);
          })) missing.push_back(id);
    }
    return missing;
  }
  std::optional<LoadedSnapshot> load_display_settings_snapshot_with_metadata(
      const fs::path &path, display_device::ActiveTopology * = nullptr,
      bool *missing_device = nullptr, bool allow_missing_devices = false) const {
    (void) allow_missing_devices;
    if (missing_device) *missing_device = false;
    const auto found = files.find(path);
    if (!fs::exists(path) || found == files.end()) return std::nullopt;
    ''' + filter_call + r'''
  }
  std::optional<Snapshot> load_display_settings_snapshot(const fs::path &path) const {
    const auto loaded = load_display_settings_snapshot_with_metadata(path);
    if (!loaded) return std::nullopt;
    return loaded->snapshot;
  }
  bool validate_topology_with_os(const auto &) const { return true; }
  std::string signature(const Snapshot &) const { return "recorded"; }
  bool current_layout_matches(const layout_rotation_map_t &expected) const { return live_rotations == expected; }
  bool apply_snapshot(const Snapshot &s, const layout_rotation_map_t *rotations = nullptr) {
    applied.push_back(s); live = s;
    if (rotations) live_rotations = *rotations;
    return true;
  }
''' + controller_methods + r'''
};
struct ServiceState {
  DisplayController controller;
  fs::path session_current_path, session_previous_path, golden_path;
  std::atomic<bool> always_restore_from_golden {false}, prefer_golden_if_current_missing {true};
  std::atomic<bool> restore_requested {true}, restore_attempted_unconfirmed {false}, session_saved {true};
  std::atomic<bool> exit_after_revert {false};
  std::atomic<uint64_t> restore_cancel_generation {7};
  std::atomic<long long> last_session_restore_success_ms {0};
''' + flag_declaration + r'''
  enum class RestoreWindow { Primary, Event };
  static constexpr auto kRestoreWindowEvent = 30s;
  std::atomic<RestoreWindow> restore_active_window {RestoreWindow::Primary};
  std::atomic<long long> restore_active_until_ms {0}, last_restore_event_ms {0};
  std::atomic<uint64_t> restore_origin_epoch {3};
  std::atomic<bool> restore_stage_running {false}, restore_poll_active {true};
  std::atomic<bool> retry_revert_on_topology {false}, event_pump_running {true};
  std::atomic<bool> *running_flag = nullptr;
  struct EventPump { void stop() {} } event_pump;
  recovery::policy recovery_status;
  display_helper::legacy_restore_event_policy::deferred_physical_return_t deferred_physical_return;
  std::mutex restore_event_mutex;
  int golden_fallbacks = 0, restore_failures = 0, event_waits = 0;
  std::string unresolved_reason;
  std::function<void(int)> on_event_wait;
  void reset_pending_golden_session_fallbacks() { golden_fallbacks = 0; }
  int note_pending_golden_session_fallback() { return ++golden_fallbacks; }
  void register_unresolved_golden_restore_request(const char *reason) { unresolved_reason = reason; }
  void note_golden_restore_issue(const char *) {}
  void clear_golden_restore_status(const char *) {}
  std::set<std::string> known_present_devices() const {
    std::set<std::string> ids;
    for (const auto &device : controller.devices) ids.insert(device.m_device_id);
    return ids;
  }
  static auto steady_now_ms() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(FixtureClock::now().time_since_epoch()).count();
  }
  bool wait_for_restore_event(std::stop_token, std::chrono::milliseconds duration) {
    assert(++event_waits <= 2); // Detect a lost deadline without hanging the fixture.
    fixture_sleep(duration);
    if (on_event_wait) on_event_wait(event_waits);
    return false;
  }
  bool await_restore_backoff(std::stop_token) { return true; }
  void reset_restore_backoff() {}
  void register_restore_failure() { ++restore_failures; }
  void begin_restore_stage_reconciliation(uint64_t) {}
  bool finish_restore_stage_reconciliation(uint64_t, bool) { return false; }
  bool reconcile_deferred_physical_return(uint64_t) { return false; }
  bool deferred_physical_return_waiting_for_quiet_period() { return false; }
  uint64_t current_recovery_ticket() const { return recovery_status.ticket(); }
  bool should_exit_after_restore() const { return true; }
  void clear_restore_origin() { restore_origin_epoch.store(0); }
  void publish_recovery_status(recovery::status value, uint64_t ticket, uint64_t generation, uint64_t epoch) {
    assert(recovery_status.publish(value, ticket, generation, epoch));
  }
''' + service_methods + r'''
};
void configure_boot(ServiceState &state) {
''' + boot_assignment + r'''
}
std::string contents(const fs::path &p) {
  std::ifstream input(p);
  return {std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
}
struct Fixture {
  ServiceState state;
  fs::path directory;
  Fixture(const fs::path &root, const std::string &name) : directory(root / name) {
    FixtureClock::value = {};
    fs::create_directories(directory);
    state.session_current_path = directory / "current.json";
    state.session_previous_path = directory / "previous.json";
    state.golden_path = directory / "golden.json";
    state.controller.live = snapshot({"A", "B", "C"});
    for (const auto &id : {"A", "B", "C", "DUMMY"}) {
      state.controller.devices.push_back({id, "DISPLAY_" + std::string(id), "Physical", {}, 1});
    }
  }
  void save(const fs::path &path, const Snapshot &s, const std::string &marker) {
    state.controller.files[path] = {s, 2, true, {{"B", 90}}};
    std::ofstream(path) << marker;
  }
  bool run() { return state.try_restore_once_if_valid({}, 7); }
};
void preserves_boot_history(const fs::path &root, bool previous) {
  Fixture f(root, previous ? "previous" : "current");
  configure_boot(f.state);
  f.save(f.state.session_current_path, previous ? snapshot({"MISSING"}) : snapshot({"B", "C"}), "current-marker");
  f.save(f.state.session_previous_path, previous ? snapshot({"B", "C"}) : snapshot({"MISSING"}), "previous-marker");
  const auto before = f.state.controller.live;
  assert(f.run());
  assert(f.state.controller.applied.empty());
  assert(f.state.controller.live == before);
  assert(contents(f.state.session_current_path) == "current-marker");
  assert(contents(f.state.session_previous_path) == "previous-marker");
}
void drift_or_cancel(const fs::path &root, bool cancel) {
  Fixture f(root, cancel ? "cancel" : "drift");
  configure_boot(f.state);
  f.save(f.state.session_current_path, snapshot({"B", "C"}), "current-marker");
  f.save(f.state.session_previous_path, snapshot({"MISSING"}), "previous-marker");
  f.state.controller.on_capture = [&](int capture) {
    if (cancel) f.state.restore_cancel_generation.store(8);
    else if (capture > 1) ++f.state.controller.live.m_modes["A"];
  };
  assert(!f.run());
  assert(f.state.controller.applied.empty());
  assert(contents(f.state.session_current_path) == "current-marker");
  assert(contents(f.state.session_previous_path) == "previous-marker");
}
void invalid_saved_topology(const fs::path &root) {
  Fixture f(root, "invalid_saved");
  configure_boot(f.state);
  auto invalid = snapshot({"B", "C"});
  invalid.m_topology.push_back({"B"});
  f.save(f.state.session_current_path, invalid, "current-marker");
  f.save(f.state.session_previous_path, snapshot({"MISSING"}), "previous-marker");
  assert(!f.run());
  assert(f.state.controller.applied.empty());
  assert(contents(f.state.session_current_path) == "current-marker");
  assert(contents(f.state.session_previous_path) == "previous-marker");
}
void late_preservation_transition(const fs::path &root, const std::string &kind) {
  Fixture f(root, kind);
  configure_boot(f.state);
  const bool previous = kind == "late_virtual_previous";
  f.save(f.state.session_current_path, previous ? snapshot({"MISSING"}) : snapshot({"B", "C"}), "current-marker");
  f.save(f.state.session_previous_path, previous ? snapshot({"B", "C"}) : snapshot({"MISSING"}), "previous-marker");
  const auto add_virtual = [&] {
    f.state.controller.devices.push_back({"V", "DISPLAY_V", "Sunshine Virtual Display", {}, 1});
  };
  f.state.controller.on_capture = [&](int capture) {
    // Capture 5 is the first quiet-period read, after the expected desktop
    // already passed the initial two stable reads. This is the review repro.
    if (capture == 5) {
      if (kind == "late_virtual" || kind == "late_virtual_previous") {
        f.state.controller.live = snapshot({"A", "B", "C", "V"});
        f.state.controller.live.m_primary_device = "V";
        add_virtual();
      } else if (kind == "late_physical") {
        f.state.controller.live.m_modes["A"] = 120;
      } else if (kind == "late_cancel") {
        f.state.restore_cancel_generation.store(8);
      } else if (kind == "late_stop") {
        f.state.restore_requested.store(false);
      } else if (kind == "late_golden") {
        f.state.always_restore_from_golden.store(true);
      }
    }
    // Capture 13 is the completion eligibility read after the quiet interval.
    if (capture == 13 && kind == "late_exclusion") {
      f.state.controller.exclusions = {" a "};
    }
  };
  f.state.controller.on_enumerate = [&](int enumeration) {
    if (enumeration == 2) {
      if (kind == "virtual_during_revalidation") add_virtual();
      else if (kind == "cancel_during_revalidation") f.state.restore_cancel_generation.store(8);
    }
  };
  assert(!f.run());
  assert(f.state.controller.applied.empty());
  assert(contents(f.state.session_current_path) == "current-marker");
  assert(contents(f.state.session_previous_path) == "previous-marker");
}
void exact_restore_control(const fs::path &root, const std::string &kind) {
  Fixture f(root, kind);
  configure_boot(f.state);
  auto baseline = snapshot({"B", "C"});
  if (kind == "ordinary" || kind == "exclusive") {
    f.state.preserve_active_physical_primary.store(false);
    // Ordinary IPC REVERT also sets this: it is not proof of boot recovery.
    f.state.exit_after_revert.store(true);
    if (kind == "exclusive") baseline = snapshot({"B"});
  } else if (kind == "golden" || kind == "golden_missing") {
    f.state.always_restore_from_golden.store(true);
    if (kind == "golden") f.save(f.state.golden_path, snapshot({"B"}), "golden-marker");
  } else if (kind == "excluded") {
    f.state.controller.exclusions = {" a "};
  } else if (kind == "primary_in_baseline") {
    baseline = snapshot({"A", "B"});
  } else if (kind == "dummy" || kind == "partial_baseline") {
    f.state.controller.live = kind == "dummy" ? snapshot({"DUMMY"}) : snapshot({"DUMMY", "B"});
    baseline = snapshot({"A", "B", "C"});
    for (auto &device : f.state.controller.devices) {
      if (device.m_device_id == "A" || device.m_device_id == "C") {
        device.m_display_name.clear(); device.m_info.reset();
      }
    }
  } else if (kind == "virtual" || kind == "virtual_primary") {
    f.state.controller.devices.push_back({"V", "DISPLAY_V", "Sunshine Virtual Display", {}, 1});
    f.state.controller.live.m_topology.push_back({"V"});
    f.state.controller.live.m_modes["V"] = 60;
    if (kind == "virtual_primary") f.state.controller.live.m_primary_device = "V";
  } else if (kind == "unknown_enumeration") {
    f.state.controller.enumeration_known = false;
  } else if (kind == "missing_primary_mode") {
    f.state.controller.live.m_modes.erase("A");
  } else if (kind == "inactive_primary") {
    auto &a = f.state.controller.devices.front(); a.m_display_name.clear(); a.m_info.reset();
  } else if (kind == "invalid_live") {
    f.state.controller.live.m_topology.clear();
  } else { assert(false && "unknown control"); }
  f.save(f.state.session_current_path, baseline, "current-marker");
  f.save(f.state.session_previous_path, snapshot({"MISSING"}), "previous-marker");
  assert(f.run());
  assert(!f.state.controller.applied.empty());
  assert(f.state.controller.live == (kind == "golden" ? snapshot({"B"}) : baseline));
  assert(!fs::exists(f.state.session_current_path));
  if (kind == "golden") assert(!fs::exists(f.state.session_previous_path));
  else assert(contents(f.state.session_previous_path) == "current-marker");
  assert(f.state.always_restore_from_golden.load() == (kind == "golden" || kind == "golden_missing"));
  if (kind == "ordinary" || kind == "golden_missing") {
    assert(f.state.last_session_restore_success_ms.load() > 0);
  }
}
void restore_available_session_monitor(const fs::path &root, bool narrower_golden) {
  Fixture f(root, narrower_golden ? "narrower_golden" : "all_snapshots_missing_device");
  auto &state = f.state;
  std::erase_if(state.controller.devices, [](const auto &device) { return device.m_device_id == "B"; });
  const auto available = snapshot({"A"});
  state.controller.live = available;
  state.controller.live.m_modes.at("A") = 120;
  f.save(state.session_current_path, snapshot({"A", "B"}), "original-A+B");
  auto golden = narrower_golden ? available : snapshot({"A", "B"});
  golden.m_modes.at("A") = 75;
  f.save(state.golden_path, golden, "golden");
  if (!narrower_golden) f.save(state.session_previous_path, golden, "old-session");

  assert(f.run());
  assert(state.controller.applied == std::vector<Snapshot> {available});
  assert(state.controller.live.m_modes.at("A") == 60);
  assert(!fs::exists(state.session_current_path));
  assert(contents(state.session_previous_path) == "original-A+B");
}

void restore_available_golden_monitor(const fs::path &root) {
  Fixture f(root, "only_golden_has_available_mode");
  auto &state = f.state;
  std::erase_if(state.controller.devices, [](const auto &device) { return device.m_device_id == "B"; });
  const auto available = snapshot({"A"});
  state.controller.live = available;
  state.controller.live.m_modes.at("A") = 120;
  f.save(state.session_current_path, snapshot({"B"}), "disconnected-session");
  f.save(state.golden_path, snapshot({"A", "B"}), "golden");

  assert(f.run());
  assert(state.controller.applied == std::vector<Snapshot> {available});
  assert(contents(state.session_current_path) == "disconnected-session");
  assert(contents(state.golden_path) == "golden");
}

void partial_golden_before_previous(const fs::path &root) {
  Fixture f(root, "partial_golden_before_previous");
  auto &state = f.state;
  state.exit_after_revert.store(true);
  std::erase_if(state.controller.devices, [](const auto &device) { return device.m_device_id == "B"; });
  auto golden = snapshot({"A", "B"});
  golden.m_modes.at("A") = 75;
  auto expected = snapshot({"A"});
  expected.m_modes.at("A") = 75;
  state.controller.live = snapshot({"A"});
  state.controller.live.m_modes.at("A") = 120;
  f.save(state.golden_path, golden, "golden-A+B");
  f.save(state.session_previous_path, snapshot({"A"}), "session-A");

  assert(f.run());
  assert(state.controller.applied == std::vector<Snapshot> {expected});
  assert(state.controller.live == expected);
  assert(contents(state.session_previous_path) == "session-A");
  assert(contents(state.golden_path) == "golden-A+B");
}

void golden_restores_after_monitor_returns(const fs::path &root) {
  Fixture f(root, "golden_restores_after_monitor_returns");
  auto &state = f.state;
  std::erase_if(state.controller.devices, [](const auto &device) { return device.m_device_id == "B"; });
  const auto previous = snapshot({"A"});
  auto golden = snapshot({"A", "B"});
  golden.m_modes.at("A") = 75;
  auto available_golden = snapshot({"A"});
  available_golden.m_modes.at("A") = 75;
  state.controller.live = previous;
  state.controller.live.m_modes.at("A") = 120;
  f.save(state.session_previous_path, previous, "session-A");
  f.save(state.golden_path, golden, "golden-A+B");
  state.always_restore_from_golden.store(true);
  state.restore_active_until_ms.store(3000);
  state.recovery_status.begin(11, 7, 3);
  state.on_event_wait = [&](int wait) {
    if (wait == 1) {
      assert(state.controller.live == available_golden);
      assert(state.restore_requested.load());
      assert(contents(state.session_previous_path) == "session-A");
      state.controller.devices.push_back({"B", "", "Physical", {}, {}});
    }
  };

  ServiceState::restore_poll_proc({}, &state);

  assert(state.recovery_status.query(11, 7, 3, 7, 3, state.restore_poll_active.load(), false, false)
         == recovery::status::restored);
  assert((state.controller.applied == std::vector<Snapshot> {available_golden, golden}));
  assert(state.controller.live == golden);
  assert(!fs::exists(state.session_previous_path));
  assert(contents(state.golden_path) == "golden-A+B");
}

void golden_retry_crosses_deadline(const fs::path &root, const std::string &name) {
  Fixture f(root, name);
  auto &state = f.state;
  std::erase_if(state.controller.devices, [](const auto &device) { return device.m_device_id == "B"; });
  const auto session = snapshot({"A"});
  state.controller.live = session;
  state.controller.live.m_modes.at("A") = 120;
  f.save(state.session_previous_path, session, "session-A");
  const bool has_available_golden = name == "partial_golden_retry_crosses_deadline";
  auto golden = has_available_golden ? snapshot({"A", "B"}) : snapshot({"B"});
  auto expected = session;
  if (has_available_golden) {
    golden.m_modes.at("A") = 75;
    expected.m_modes.at("A") = 75;
  }
  f.save(state.golden_path, golden, "golden");
  state.always_restore_from_golden.store(true);
  state.restore_active_until_ms.store(2100);
  state.recovery_status.begin(11, 7, 3);

  ServiceState::restore_poll_proc({}, &state);

  assert(state.controller.applied == std::vector<Snapshot> {expected});
  assert(state.controller.live == expected);
  assert(state.last_session_restore_success_ms.load() == 0);
  assert(state.restore_failures == 2 && state.event_waits == 2);
  assert(state.unresolved_reason == "restore window exhausted");
  assert(!state.restore_requested.load() && !state.restore_poll_active.load());
  assert(state.recovery_status.query(11, 7, 3, 7, 3, state.restore_poll_active.load(), false, false)
         == recovery::status::failed);
  assert(contents(state.session_previous_path) == "session-A");
  assert(contents(state.golden_path) == "golden");
}

int main(int argc, char **argv) {
  assert(argc == 3);
  const fs::path root(argv[1]);
  const std::string name(argv[2]);
  if (name == "boot_current") preserves_boot_history(root, false);
  else if (name == "boot_previous") preserves_boot_history(root, true);
  else if (name == "drift") drift_or_cancel(root, false);
  else if (name == "cancel") drift_or_cancel(root, true);
  else if (name == "invalid_saved") invalid_saved_topology(root);
  else if (name.starts_with("late_") || name.ends_with("_during_revalidation")) late_preservation_transition(root, name);
  else if (name == "narrower_golden" || name == "all_snapshots_missing_device")
    restore_available_session_monitor(root, name == "narrower_golden");
  else if (name == "only_golden_has_available_mode") restore_available_golden_monitor(root);
  else if (name == "partial_golden_before_previous") partial_golden_before_previous(root);
  else if (name == "golden_restores_after_monitor_returns") golden_restores_after_monitor_returns(root);
  else if (name == "golden_fallback_retry_crosses_deadline" || name == "partial_golden_retry_crosses_deadline")
    golden_retry_crosses_deadline(root, name);
  else exact_restore_control(root, name);
  std::cout << name << ": pass\n";
}
'''

cases = ["boot_current", "boot_previous", "drift", "cancel", "invalid_saved", "ordinary", "exclusive",
         "golden", "golden_missing", "excluded", "primary_in_baseline", "dummy",
         "partial_baseline", "virtual", "virtual_primary", "unknown_enumeration",
         "missing_primary_mode", "inactive_primary", "invalid_live", "late_virtual",
         "late_virtual_previous", "late_physical", "late_cancel", "late_stop", "late_golden",
         "late_exclusion", "virtual_during_revalidation", "cancel_during_revalidation",
         "narrower_golden", "all_snapshots_missing_device", "only_golden_has_available_mode",
         "partial_golden_before_previous", "golden_restores_after_monitor_returns",
         "golden_fallback_retry_crosses_deadline", "partial_golden_retry_crosses_deadline"]
if args.cases:
    selected = args.cases.split(",")
    if any(name not in cases for name in selected):
        parser.error("Unknown case")
    cases = selected
if args.emit_only:
    args.emit_only.write_text(program)
    args.emit_only.with_suffix(".json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Prepared {len(cases)} cases; no compiler or test process invoked")
else:
    with tempfile.TemporaryDirectory(prefix="legacy-boot-primary-") as temporary:
        directory = Path(temporary)
        source = directory / "fixture.cpp"
        source.write_text(program)
        binary = directory / "fixture"
        subprocess.run([args.compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", str(args.repo), str(source), "-o", str(binary)], check=True)
        results = []
        for case in cases:
            result = subprocess.run([str(binary), str(directory), case], capture_output=True, text=True)
            results.append({"case": case, "exit": result.returncode,
                            "stdout": result.stdout, "stderr": result.stderr})
        print(json.dumps({"cases": len(results), "failures": sum(r["exit"] != 0 for r in results),
                          "results": results}, indent=2))
        raise SystemExit(any(result["exit"] != 0 for result in results))
