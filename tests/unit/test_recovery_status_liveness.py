"""Exercise production heartbeat timing and v2 IPC retirement with fake time and pipes."""
import pathlib
import subprocess
import sys
import tempfile


root = pathlib.Path(sys.argv[1]).resolve()
compiler = sys.argv[2]
runtime = (root / "src/platform/windows/display_helper_v2/runtime_support.h").read_text()
start = runtime.index("  class HeartbeatMonitor {")
open_brace = runtime.index("{", start)
depth = 0
end = None
for index in range(open_brace, len(runtime)):
    if runtime[index] == "{":
        depth += 1
    elif runtime[index] == "}":
        depth -= 1
        if depth == 0:
            end = runtime.index(";", index) + 1
            break
assert end is not None, "could not extract the production HeartbeatMonitor class"
heartbeat_class = runtime[start:end]

heartbeat_fixture = r"""
#include <chrono>
#include <mutex>
#include <optional>

namespace display_helper::v2 {
  class IClock {
  public:
    virtual ~IClock() = default;
    virtual std::chrono::steady_clock::time_point now() = 0;
  };
""" + heartbeat_class + r"""
  class FakeClock final : public IClock {
  public:
    std::chrono::steady_clock::time_point now() override { return now_; }
    void sleep_for(std::chrono::milliseconds duration) { advance(duration); }
    void advance(std::chrono::steady_clock::duration duration) { now_ += duration; }
  private:
    std::chrono::steady_clock::time_point now_ {};
  };
}

int check_heartbeat() {
  using namespace std::chrono;
  display_helper::v2::FakeClock clock;
  display_helper::v2::HeartbeatMonitor heartbeat(clock);
  heartbeat.arm();
  clock.advance(seconds(31));
  if (heartbeat.check_timeout()) return 1; // Starts a 2-minute recovery deadline.
  clock.advance(seconds(60));
  heartbeat.record_liveness_ping();
  clock.advance(seconds(59));
  if (heartbeat.check_timeout()) return 2;
  clock.advance(seconds(1));
  if (!heartbeat.check_timeout()) return 3; // Liveness must not move that deadline.
  return 0;
}
"""


helper = (root / "tools/display_settings_helper_v2.cpp").read_text()
loop_start = helper.index("  auto last_connect_wait_log")
wire_start = helper.index("    auto on_message =", loop_start)
wire_end = helper.index("    std::atomic<bool> broken", wire_start)
loop_end = helper.index("  cancellation.cancel();\n  event_pump.stop();", wire_end)
# Retain real connection and teardown control flow. No wire frames are sent.
# Use fake time for the pinned source's direct sleep as well.
ipc_loop = (helper[loop_start:wire_start] + "    auto on_message = [] {};\n" +
            helper[wire_end:loop_end]).replace("std::this_thread::sleep_for(", "clock.sleep_for(")
timeout_start = helper.index("    if (heartbeat.check_timeout())")
timeout_end = helper.index("    std::optional", timeout_start)
retire_on_timeout = helper[timeout_start:timeout_end]

state_machine = (root / "src/platform/windows/display_helper_v2/state_machine.cpp").read_text()
work_start = state_machine.index("  bool StateMachine::requires_disconnect_recovery()")
work_end = state_machine.index("  bool StateMachine::should_defer_disconnect_recovery()", work_start)
work_policy = state_machine[work_start:work_end]

reconnect_fixture = r"""
#include <atomic>
#include <cstdint>
#include <functional>
#include <iostream>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

using namespace std::chrono_literals;
using TimePoint = std::chrono::steady_clock::time_point;
using display_helper::v2::FakeClock;

namespace display_helper::v2 {
  struct RevertCommand {
    std::uint64_t generation, connection_epoch = 0;
    bool from_disconnect = false;
  };
  struct Message {};
  struct StateMachine {
    bool recovery_armed_ = false, display_changes_pending_recovery_ = false;
    bool transient_disconnect_settlement_requested_ = false, staged_state_reset_pending_ = false;
    bool apply_in_flight() const { return false; }
    bool restore_pending() const { return false; }
    bool begin_transient_disconnect_settlement() { return transient_disconnect_settlement_requested_; }
    bool requires_disconnect_recovery() const;
    bool can_exit_while_disconnected() const;
  };
""" + work_policy + r"""
}

struct Fixture {
  FakeClock clock;
  std::vector<TimePoint> available_at {TimePoint {}};
  std::vector<TimePoint> retired, opened;
  std::size_t connections = 0;
  unsigned recovery_requests = 0;
  bool lose_heartbeat = false;
};

namespace platf::dxgi {
  struct RawPipe { Fixture &fixture; TimePoint connected_at; };
  struct NamedPipeFactory {
    void set_client_identification_only() {}
    void set_client_data_access_only() {}
    void set_expected_server_process_id(int) {}
    bool quiet = false;
    void set_quiet_connect_failures() { quiet = true; }
    std::unique_ptr<RawPipe> create_client(Fixture &fixture) {
      const auto now = fixture.clock.now();
      fixture.opened.push_back(now);
      if (fixture.connections < fixture.available_at.size() && now >= fixture.available_at[fixture.connections]) {
        ++fixture.connections;
        return std::make_unique<RawPipe>(RawPipe {fixture, now});
      }
      if (!quiet) throw "Missing IPC listener would log an error per retry";
      fixture.clock.advance(500ms);
      return nullptr;
    }
  };
  struct FramedPipe {
    std::unique_ptr<RawPipe> pipe;
    explicit FramedPipe(std::unique_ptr<RawPipe> raw): pipe(std::move(raw)) {}
  };
  struct AsyncNamedPipe {
    std::unique_ptr<FramedPipe> framed;
    explicit AsyncNamedPipe(std::unique_ptr<FramedPipe> pipe): framed(std::move(pipe)) {}
    bool is_connected() const {
      const auto &raw = *framed->pipe;
      return raw.fixture.lose_heartbeat || raw.fixture.clock.now() < raw.connected_at + 100ms;
    }
    void wait_for_client_connection(int) {}
    void start(auto, auto, auto) {}
    void stop() { framed->pipe->fixture.retired.push_back(framed->pipe->fixture.clock.now()); }
  };
}

struct NullLog { auto &operator<<(const auto &) { return *this; } };
#define BOOST_LOG(level) NullLog {}

bool is_ipc_ingress_from_epoch(const display_helper::v2::Message &, std::uint64_t) { return false; }

int run_ipc(Fixture &fixture, display_helper::v2::StateMachine state_machine, bool borrowed) {
  auto &clock = fixture.clock;
  display_helper::v2::HeartbeatMonitor heartbeat(clock);
  std::atomic<bool> running {true}, client_connected {false};
  std::atomic<std::uint64_t> connection_epoch {0}, heartbeat_disconnect_epoch {0}, restore_origin_epoch {0};
  struct { Fixture &pipe_name; int parent_pid; } endpoint {fixture, 42}, *ipc_endpoint = &endpoint;
  struct {
    void bind(platf::dxgi::AsyncNamedPipe &, std::uint64_t) {}
    void clear(std::uint64_t) {}
  } response_pipe;
  struct { void stop() {} } event_pump;
  struct { std::uint64_t current_generation() { return 1; } } cancellation;
  struct {
    Fixture &fixture;
    auto extract_if(const std::function<bool(const display_helper::v2::Message &)> &predicate) {
      // No queued IPC ingress in this fixture.
      (void) predicate;
      return std::vector<int> {};
    }
    void push(display_helper::v2::RevertCommand revert) {
      if (revert.from_disconnect && revert.connection_epoch == 0) ++fixture.recovery_requests;
    }
  } queue {fixture};
  struct { bool active; bool inhibited() const { return active; } } borrow_mailbox {borrowed};
  auto process_queue = [&] {
    clock.advance(100ms);
    if (!fixture.retired.empty() && clock.now() >= fixture.retired.back() + 70s) {
      state_machine = {};
      borrow_mailbox.active = false;
    }
    // Test-only cap so the original unbounded loop terminates.
    if (clock.now() >= TimePoint {} + 5min) running = false;
    if (borrow_mailbox.inhibited()) return;
""" + retire_on_timeout + r"""
  };
""" + ipc_loop + r"""
  return 0;
}

int main(int argc, char **argv) {
  const std::string_view scenario = argc == 2 ? argv[1] : "";
  if (scenario == "heartbeat") return check_heartbeat();

  Fixture fixture;
  display_helper::v2::StateMachine state;
  fixture.lose_heartbeat = scenario == "idle after heartbeat timeout";
  const bool reconnect = scenario == "startup and reconnect";
  if (reconnect) fixture.available_at = {TimePoint {} + 65s, TimePoint {} + 115s};
  state.recovery_armed_ = scenario == "pending recovery";
  state.staged_state_reset_pending_ = scenario == "pending RESET";
  state.transient_disconnect_settlement_requested_ = scenario == "disconnect settlement";
  const bool borrowed = scenario == "borrowed display";
  const bool held = state.recovery_armed_ || state.staged_state_reset_pending_ ||
                    state.transient_disconnect_settlement_requested_ || borrowed;
  if (run_ipc(fixture, state, borrowed) != 0 ||
      fixture.retired.size() != fixture.available_at.size() ||
      fixture.recovery_requests != static_cast<unsigned>(state.recovery_armed_) ||
      (fixture.lose_heartbeat && fixture.retired.front() != TimePoint {} + 150s) ||
      (reconnect && fixture.retired.back() >= fixture.retired.front() + 60s)) {
    std::cerr << "Unexpected connection retirement or recovery dispatch\n";
    return 1;
  }

  const auto retired_at = fixture.retired.back();
  const auto expected_end = retired_at + (held ? 70s : 60s);
  const auto last_open = fixture.opened.back();
  const bool correct_open_window = held ? last_open >= retired_at + 60s : last_open < expected_end;
  if (fixture.clock.now() < expected_end || fixture.clock.now() >= expected_end + 1s || !correct_open_window) {
    std::cerr << "Stopped " << (fixture.clock.now() - retired_at) / 1ms
              << " ms after retirement, expected " << (expected_end - retired_at) / 1ms
              << " ms (plus an in-progress attempt); last open started at "
              << (fixture.opened.back() - retired_at) / 1ms << " ms\n";
    return 1;
  }
}
"""

cases = (
    "heartbeat", "idle after heartbeat timeout", "startup and reconnect",
    "pending recovery", "pending RESET", "disconnect settlement", "borrowed display",
)
with tempfile.TemporaryDirectory(prefix="vibeshine-recovery-liveness-") as temporary:
    source = pathlib.Path(temporary) / "liveness_test.cpp"
    executable = pathlib.Path(temporary) / "liveness_test"
    source.write_text(heartbeat_fixture + reconnect_fixture)
    subprocess.run([compiler, "-std=c++23", str(source), "-o", str(executable)], check=True)
    failures = 0
    for case in cases:
        result = subprocess.run([str(executable), case], timeout=5)
        failures += result.returncode != 0
        print(f"{'FAIL' if result.returncode else 'PASS'} {case}", flush=True)
    print(f"{len(cases) - failures} passed, {failures} failed, 0 skipped")


host = (root / "src/platform/windows/display_helper_integration.cpp").read_text()
host_start = host.index("  bool ensure_helper_started(\n    bool force_restart,\n    bool force_enable,")
host_end = host.index("    // Compute path to sunshine_display_helper.exe", host_start)
reset_start = host.index("  bool reset_persistence() {")
reset_end = host.index("  bool snapshot_current_display_state(", reset_start)

host_fixture = r"""
#include <cassert>
#include <chrono>
#include <functional>
#include <iostream>
#include <mutex>
#include <optional>
#include <string_view>

using namespace std::chrono_literals;
using TimePoint = std::chrono::steady_clock::time_point;
using HANDLE = const int *;
using DWORD = unsigned;
constexpr DWORD WAIT_OBJECT_0 = 0, WAIT_TIMEOUT = 258, WAIT_FAILED = ~0u;

struct Fixture {
  int child = 42;
  TimePoint now {}, pipe_ready = TimePoint::max(), exited = TimePoint::max();
  unsigned waits = 0, pings = 0, starts = 0, resets = 0, failures = 0;
  bool endpoint_cleared = false, restarted = false, unknown_after_first_wait = false;
  bool shutdown_on_ping = false, shutting_down = false;
} fixture;

struct NullLog { auto &operator<<(const auto &) { return *this; } };
#define BOOST_LOG(level) NullLog {}

DWORD WaitForSingleObject(HANDLE child, DWORD timeout) {
  assert(child == &fixture.child && timeout == 0);
  if (++fixture.waits > 1 && fixture.unknown_after_first_wait) return WAIT_FAILED;
  return fixture.now >= fixture.exited ? WAIT_OBJECT_0 : WAIT_TIMEOUT;
}
DWORD GetProcessId(HANDLE child) { return *child; }
DWORD GetLastError() { return 1; }
void GetExitCodeProcess(HANDLE, DWORD *code) { *code = 0; }
struct Process { HANDLE get_process_handle() { return &fixture.child; } };
Process helper_proc() { return {}; }
std::mutex &helper_mutex() { static std::mutex mutex; return mutex; }
std::mutex &pending_apply_execution_mutex() { static std::mutex mutex; return mutex; }
void invalidate_apply_verification() {}
bool use_legacy_helper_engine() { return false; }
std::optional<bool> g_running_helper_legacy = false;
bool dd_feature_enabled() { return true; }
bool shutdown_requested() { return fixture.shutting_down; }
bool cancellation_requested(const std::function<bool()> &cancelled) { return cancelled && cancelled(); }
bool operation_deadline_expired(TimePoint deadline) { return fixture.now >= deadline; }
bool sleep_with_cancellation(std::chrono::milliseconds delay, const std::function<bool()> &cancelled, TimePoint deadline) {
  fixture.now += delay;
  return !cancellation_requested(cancelled) && !operation_deadline_expired(deadline);
}
void terminate_helper_process() { assert(false); }
bool wait_for_process_with_cancellation(HANDLE, DWORD, const std::function<bool()> &, DWORD &, TimePoint) {
  assert(false);
  return false;
}
constexpr DWORD kHelperForceKillWaitMs = 100, kHelperPingTimeoutMs = 250, kShutdownHelperPingTimeoutMs = 100;
bool helper_start_failure_cooldown_active() { return false; }
void note_helper_start_failure(const char *) { ++fixture.failures; }
bool kill_all_helper_processes(const std::function<bool()> &cancelled, TimePoint deadline) {
  assert(fixture.endpoint_cleared && fixture.now >= fixture.exited);
  assert(!cancellation_requested(cancelled) && !operation_deadline_expired(deadline));
  ++fixture.starts;
  return true;
}
namespace platf::display_helper_client {
  void set_expected_helper_process_id(DWORD) {}
  void set_private_control_pipe_name(const char *) { fixture.endpoint_cleared = true; }
  bool send_ping() {
    ++fixture.pings;
    fixture.now += 185ms;
    if (fixture.shutdown_on_ping) fixture.shutting_down = true;
    return fixture.now >= fixture.pipe_ready && fixture.now < fixture.exited;
  }
  bool send_ping_cancellable(int, const std::function<bool()> &, TimePoint) { return send_ping(); }
  bool send_ping_fast(int, TimePoint) { assert(false); return false; }
  bool reset_connection_cancellable(const std::function<bool()> &cancelled, TimePoint deadline) {
    return !cancellation_requested(cancelled) && !operation_deadline_expired(deadline);
  }
  bool send_reset() {
    assert(fixture.restarted || (fixture.now >= fixture.pipe_ready && fixture.now < fixture.exited));
    ++fixture.resets;
    return true;
  }
}
bool ensure_helper_started(bool force_restart = false, bool force_enable = false,
                           const std::function<bool()> &cancelled = {},
                           TimePoint deadline = TimePoint::max(), bool shutdown_class = false);
""" + host[host_start:host_end] + r"""
    // Stub the platform launch/readiness path after the production restart admission.
    fixture.restarted = true;
    return true;
  }
""" + host[reset_start:reset_end] + r"""
int main(int argc, char **argv) {
  assert(argc == 2);
  const std::string_view testcase = argv[1];
  fixture.now += 59990ms;
  const bool during_probe = testcase == "DuringQueueWait";
  fixture.shutdown_on_ping = testcase == "ShutdownDuringProbe";
  const bool already_exited = testcase == "AlreadyExited";
  const bool early_reconnect = testcase == "EarlyReconnect";
  const bool expect_restart = during_probe || already_exited;
  if (during_probe || early_reconnect) fixture.pipe_ready = fixture.now;
  if (during_probe || fixture.shutdown_on_ping) fixture.exited = fixture.now + 185ms;
  if (already_exited) fixture.exited = fixture.now - 1ms;
  if (testcase == "UncertainProcessState") fixture.unknown_after_first_wait = true;

  if (testcase == "CancelledDuringProbe" || testcase == "DeadlineDuringProbe") {
    fixture.exited = fixture.now + 185ms;
    const bool cancelled = testcase == "CancelledDuringProbe";
    const auto deadline = cancelled ? TimePoint::max() : fixture.now + 300ms;
    assert(!ensure_helper_started(false, false, [&] { return cancelled && fixture.pings != 0; }, deadline));
    assert(fixture.pings == 1 && fixture.starts == 0 && !fixture.endpoint_cleared);
    return 0;
  }

  const bool sent = reset_persistence();
  if (sent != (expect_restart || early_reconnect) || fixture.starts != unsigned(expect_restart) ||
      fixture.resets != unsigned(expect_restart || early_reconnect) ||
      fixture.pings != (already_exited ? 0u : early_reconnect ? 1u : 2u) ||
      fixture.failures != unsigned(!expect_restart && !early_reconnect && !fixture.shutdown_on_ping)) {
    std::cerr << "RESET dispatches=" << fixture.resets << ", restarts=" << fixture.starts
              << ", reuse probes=" << fixture.pings << ", recorded failures=" << fixture.failures << '\n';
    return 1;
  }
}
"""

host_cases = ("DuringQueueWait", "EarlyReconnect", "AlreadyExited", "LiveUnresponsive",
              "UncertainProcessState", "CancelledDuringProbe", "DeadlineDuringProbe", "ShutdownDuringProbe")
with tempfile.TemporaryDirectory(prefix="vibeshine-display-helper-host-") as temporary:
    source = pathlib.Path(temporary) / "host_test.cpp"
    executable = pathlib.Path(temporary) / "host_test"
    source.write_text(host_fixture)
    subprocess.run([compiler, "-std=c++23", str(source), "-o", str(executable)], check=True)
    host_failures = 0
    for case in host_cases:
        result = subprocess.run([str(executable), case], timeout=5)
        host_failures += result.returncode != 0
        print(f"{'FAIL' if result.returncode else 'PASS'} HostRace.{case}", flush=True)
    print(f"{len(host_cases) - host_failures} passed, {host_failures} failed, 0 skipped")
    sys.exit(bool(failures or host_failures))
