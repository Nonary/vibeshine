"""Exercise production Playnite reconnect and pipe access with controlled Win32 calls."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import re

parser = argparse.ArgumentParser()
parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
args = parser.parse_args()
root = args.repo.resolve()
source = (root / 'src/platform/windows/ipc/pipes.cpp').read_text()
header = (root / 'src/platform/windows/ipc/pipes.h').read_text()
ipc = (root / 'src/platform/windows/playnite_ipc.cpp').read_text()
access_policy = (root / 'src/platform/windows/ipc/pipe_client_access.h').read_text()
access_policy = access_policy.replace('#pragma once', '').replace('#include <windows.h>', '')


def function(text, marker):
    start = text.index(marker)
    opening = text.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


def factory_declarations(name):
    start = header.index("  class " + name + ":")
    declarations = re.findall(
        r"    (?:std::unique_ptr<INamedPipe> create_client|winrt::file_handle create_client_pipe)\([^;]+;",
        header[start:header.index("\n  };", start)],
    )
    return "\n".join(declarations).replace(" override;", ";")


def factory_definitions(name):
    marker = f"  std::unique_ptr<INamedPipe> {name}::create_client("
    return function(source, marker + "const std::string &pipeName)") + "\n" + function(source, marker + "\n")


named_setter = function(source, '  void NamedPipeFactory::set_client_identification_only()')
data_setter = function(source, '  void NamedPipeFactory::set_client_data_access_only()')
anonymous_setter = function(source, '  void AnonymousPipeFactory::set_client_identification_only()')
named_quiet = function(source, '  void NamedPipeFactory::set_quiet_connect_failures()')
anonymous_quiet = function(source, '  void AnonymousPipeFactory::set_quiet_connect_failures()')
pipe_open = function(source, '  winrt::file_handle NamedPipeFactory::create_client_pipe(')
client_wait = function(source, '    int client_wait_ms(')
stop = function(ipc, "  void IpcClient::stop()")
connect = function(ipc, "  std::unique_ptr<platf::dxgi::INamedPipe> IpcClient::connect_to_plugin(unsigned long &error_out)")
run = function(ipc, "  void IpcClient::run()")
retry = "\n".join(function(ipc, "  void IpcClient::" + name + "(") for name in (
    "sleep_while_running", "wait_before_retry", "note_connect_failure", "note_connect_success",
))
constants = ipc[ipc.index("    inline constexpr std::chrono::milliseconds kRetryInitialDelay"):ipc.index("  }  // namespace")]
missing_policy = re.search(r"  enum class MissingPipePolicy \{[^}]+\};", header)
field = '\n    '.join(re.search(pattern, header).group() for pattern in [
    r'DWORD _client_security_flags\s*=\s*[^;]+;',
    r'bool _client_data_access_only\s*=\s*[^;]+;',
    r'bool _quiet_connect_failures\s*=\s*[^;]+;',
    r'mutable DWORD _last_connect_error\s*=\s*[^;]+;',
])
pipe_types = "\n".join(function(header, marker) + ";" for marker in (
    "  enum class PipeResult {", "  class INamedPipe {", "  struct AnonConnectMsg {",
))
receive_methods = "\n".join(function(source, f"  PipeResult WinPipe::{name}(") for name in (
    "receive", "receive_latest", "handle_receive_error", "handle_pending_receive_operation",
))
handshake_methods = "\n".join(function(source, marker) for marker in (
    "    std::wstring validated_data_pipe_name(",
    "  std::unique_ptr<INamedPipe> AnonymousPipeFactory::handshake_client(",
    "  AnonymousPipeFactory::HandshakeMessageResult AnonymousPipeFactory::receive_handshake_message(",
    "  bool AnonymousPipeFactory::send_handshake_ack(",
    "  std::unique_ptr<INamedPipe> AnonymousPipeFactory::connect_to_data_pipe(",
)).replace("std::this_thread::sleep_for(", "fake_sleep(")
prefetched_pipe = function(source, "  class PrefetchedPipe:") + ";"
fixture = r'''
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <optional>
#include <random>
#include <span>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

using namespace std::chrono_literals;
using DWORD = uint32_t;
using ULONG = DWORD;
using ULONGLONG = uint64_t;
constexpr DWORD SECURITY_SQOS_PRESENT = 0x100000;
constexpr DWORD SECURITY_IDENTIFICATION = 0x10000;
constexpr DWORD FILE_FLAG_OVERLAPPED = 0x40000000;
constexpr DWORD GENERIC_READ = 0x80000000, GENERIC_WRITE = 0x40000000, OPEN_EXISTING = 3;
constexpr DWORD FILE_READ_DATA = 1, FILE_WRITE_DATA = 2, FILE_READ_ATTRIBUTES = 0x80, SYNCHRONIZE = 0x00100000;
constexpr DWORD ERROR_PIPE_BUSY = 231, ERROR_FILE_NOT_FOUND = 2, ERROR_SUCCESS = 0;
constexpr DWORD ERROR_ACCESS_DENIED = 5, ERROR_SEM_TIMEOUT = 121;
using BOOL = int;
constexpr BOOL FALSE = 0, TRUE = 1;
constexpr DWORD WAIT_OBJECT_0 = 0, WAIT_TIMEOUT = 258;
constexpr DWORD ERROR_IO_PENDING = 997, ERROR_OPERATION_ABORTED = 995;
constexpr DWORD ERROR_BROKEN_PIPE = 109, ERROR_PIPE_NOT_CONNECTED = 233, ERROR_NO_DATA = 232;
@PIPE_ACCESS_POLICY@
namespace winrt {
struct file_handle {
    uintptr_t value = 0;
    explicit operator bool() const { return value != 0; }
    uintptr_t get() const { return value; }
};
}
static std::vector<DWORD> opens;
static std::vector<DWORD> accesses;
static std::chrono::steady_clock::time_point now {}, ready_at {}, end_at {};
static DWORD last_error = 0, open_error = 0;
static unsigned errors = 0, probes = 0;
static bool vanish_on_open = false;
static constexpr wchar_t data_name[] = L"{01234567-89AB-CDEF-0123-456789ABCDEF}";
static std::chrono::steady_clock::time_point handshake_at {};
static unsigned acks = 0, data_opens = 0, late_completions = 0;
static bool handshake_consumed = false;
static std::function<void()> on_read_completed;
static auto fake_now() { return now; }
struct Log {
    explicit Log(std::string_view level) { if (level == "error") ++errors; }
    auto &operator<<(const auto &) { return *this; }
};
#define BOOST_LOG(level) Log(#level)
ULONGLONG GetTickCount64() { return (now.time_since_epoch() / 1ms); }
DWORD GetLastError() { return last_error; }
bool is_control(const wchar_t *name) { return std::wstring_view(name).ends_with(L"Sunshine.PlayniteExtension"); }
int WaitNamedPipeW(const wchar_t *name, DWORD delay) {
    ++probes;
    if (is_control(name) && now < ready_at) {
        last_error = ERROR_FILE_NOT_FOUND;
        return FALSE;
    }
    if (open_error == ERROR_PIPE_BUSY) {
        now += std::chrono::milliseconds(delay);
        last_error = ERROR_SEM_TIMEOUT;
        return FALSE;
    }
    return 1;
}
void Sleep(DWORD ms) { now += std::chrono::milliseconds(ms); }
uintptr_t CreateFileW(const wchar_t *name, DWORD access, DWORD, void *, DWORD, DWORD flags, void *) {
    opens.push_back(flags);
    accesses.push_back(access);
    if (is_control(name) && (now < ready_at || vanish_on_open)) {
        last_error = ERROR_FILE_NOT_FOUND;
    } else {
        last_error = open_error;
    }
    if (last_error) return 0;
    if (std::wstring_view(name).ends_with(data_name)) {
        ++data_opens;
        assert(acks == 1);
        return 2;
    }
    return 1;
}
int GetNamedPipeServerProcessId(uintptr_t, ULONG *pid) { *pid = 42; return 1; }
std::wstring utf8_to_wide(std::string_view s) { return {s.begin(), s.end()}; }
std::string wide_to_utf8(std::wstring_view s) { return {s.begin(), s.end()}; }
void fake_sleep(std::chrono::milliseconds delay) { now += delay; }

namespace platf::dxgi {
@CLIENT_WAIT@
@MISSING_POLICY@
@PIPE_TYPES@
@ACK_MESSAGE@

struct io_context {
    std::span<uint8_t> buffer;
    bool cancelled = false;
    bool is_valid() const { return true; }
    io_context *get() { return this; }
    io_context *event() { return this; }
};

BOOL ReadFile(uintptr_t handle, uint8_t *dst, DWORD capacity, DWORD *, io_context *ctx) {
    assert(handle == 1);
    ctx->buffer = {dst, capacity};
    last_error = ERROR_IO_PENDING;
    return FALSE;
}

DWORD WaitForSingleObject(io_context *, DWORD timeout) {
    const auto deadline = now + std::chrono::milliseconds(timeout);
    if (!handshake_consumed && handshake_at <= deadline) {
        now = std::max(now, handshake_at);
        return WAIT_OBJECT_0;
    }
    now = deadline;
    return WAIT_TIMEOUT;
}

BOOL CancelIoEx(uintptr_t, io_context *ctx) {
    // Model completion between the wait timing out and the cancel reaching the I/O.
    if (!handshake_consumed && handshake_at <= now + 100us) {
        now = handshake_at;
        ++late_completions;
        return FALSE;
    }
    ctx->cancelled = true;
    return TRUE;
}

BOOL GetOverlappedResult(uintptr_t, io_context *ctx, DWORD *transferred, BOOL) {
    if (ctx->cancelled) {
        last_error = ERROR_OPERATION_ABORTED;
        return FALSE;
    }
    AnonConnectMsg msg {};
    std::copy(std::begin(data_name), std::end(data_name), msg.pipe_name);
    assert(!handshake_consumed && handshake_at <= now && ctx->buffer.size() >= sizeof(msg));
    std::memcpy(ctx->buffer.data(), &msg, sizeof(msg));
    *transferred = sizeof(msg);
    handshake_consumed = true;
    if (on_read_completed) on_read_completed();
    return TRUE;
}

struct WinPipe : INamedPipe {
    winrt::file_handle _pipe;
    std::atomic<bool> _connected {true};
    WinPipe(winrt::file_handle pipe, bool): _pipe(pipe) {}
    bool send(std::span<const uint8_t> bytes, int) override {
        assert(_pipe.get() == 1 && bytes.size() == 1 && bytes.front() == ACK_MSG);
        ++acks;
        return true;
    }
    PipeResult receive(std::span<uint8_t>, size_t &, int) override;
    PipeResult receive_latest(std::span<uint8_t>, size_t &, int) override;
    PipeResult handle_receive_error(io_context &, int, std::span<uint8_t>, size_t &);
    PipeResult handle_pending_receive_operation(io_context &, int, std::span<uint8_t>, size_t &);
    void disconnect() override { _connected = false; }
    bool is_connected() override { return _connected.load(); }
    void wait_for_client_connection(int) override {}
};
@PREFETCHED_PIPE@
@RECEIVE_METHODS@
class NamedPipeFactory {
public:
    @FIELD@
    DWORD _expected_server_process_id = 0;
    void set_client_identification_only();
    void set_client_data_access_only();
    void set_quiet_connect_failures();
    DWORD last_connect_error() const { return _last_connect_error; }
@NAMED_DECLARATIONS@
};
class AnonymousPipeFactory {
public:
    NamedPipeFactory _pipe_factory;
    void set_client_identification_only();
    void set_quiet_connect_failures();
    DWORD last_connect_error() const { return _pipe_factory.last_connect_error(); }
@ANON_DECLARATIONS@
    using Cancel = const std::function<bool()> &;
    using Time = std::chrono::steady_clock::time_point;
    enum class HandshakeMessageResult { Message, Inline, Failed };
    std::unique_ptr<INamedPipe> handshake_client(std::unique_ptr<INamedPipe>, Cancel, Time);
    HandshakeMessageResult receive_handshake_message(std::unique_ptr<INamedPipe> &, AnonConnectMsg &,
                                                     std::vector<uint8_t> &, Cancel, Time) const;
    bool send_handshake_ack(std::unique_ptr<INamedPipe> &, Cancel, Time) const;
    std::unique_ptr<INamedPipe> connect_to_data_pipe(const std::string &, Cancel, Time);
};
struct AsyncNamedPipe {
    explicit AsyncNamedPipe(std::unique_ptr<INamedPipe>) {}
    bool start(auto, auto, auto) { return true; }
    void stop() {}
};
@NAMED_SETTER@
@DATA_SETTER@
@ANONYMOUS_SETTER@
@QUIET@
@PIPE_OPEN@
@NAMED_DEFINITIONS@
@ANON_DEFINITIONS@
@HANDSHAKE_METHODS@
}

@CONSTANTS@
class IpcClient {
public:
    std::chrono::milliseconds retry_delay_ {0};
    void sleep_while_running(std::chrono::milliseconds duration);
    void note_connect_failure(const char *, unsigned long);
    void note_connect_success();
    unsigned failed_attempts_ = 0, failures_since_summary_ = 0;
    std::chrono::steady_clock::time_point last_failure_summary_ {};
    void wait_before_retry();
    std::string control_name_;
    bool failing_ = false;
    static constexpr auto kControlPipeName = "Sunshine.PlayniteExtension";
    std::atomic<bool> running_ {true}, broken_ {false}, active_ {false};
    std::mutex pipe_mutex_;
    struct {
        std::function<void()> on_wait;
        bool notified = false;
        void notify_all() { notified = true; }
        void wait_for(std::unique_lock<std::mutex> &lock, std::chrono::milliseconds delay, auto stopped) {
            if (stopped()) return;
            if (on_wait) {
                lock.unlock();
                on_wait();
                lock.lock();
            }
            if (!notified || !stopped()) now += delay;
        }
    } retry_cv_;
    std::thread worker_;
    std::string recv_buffer_;
    std::unique_ptr<platf::dxgi::AsyncNamedPipe> pipe_;
    std::function<void()> connected_handler_, disconnected_handler_;
    bool present = true, no_playnite_logged_ = false;
    bool is_playnite_running() {
        if (now >= end_at) running_.store(false);
        return present && running_.load();
    }
    void accumulate_and_dispatch_lines(std::span<const uint8_t>) {}
    void serve_connected_loop() { running_.store(false); }
    void run();
    void stop();
    std::unique_ptr<platf::dxgi::INamedPipe> connect_to_plugin(unsigned long &error_out);
};
@STOP@
@CONNECT@
@RUN@
@RETRY@

int main(int argc, char **argv) {
    assert(argc == 2);
    const std::string_view testcase = argv[1];
    platf::dxgi::NamedPipeFactory other;
    IpcClient playnite;
    unsigned long error = 0;
    if (testcase == "backoff") {
        auto expected_delay = kRetryInitialDelay;
        for (int attempt = 0; attempt < 20; ++attempt) {
            const auto start = now;
            playnite.wait_before_retry();
            assert(now - start >= expected_delay / 2 && now - start <= expected_delay);
            expected_delay = std::min(expected_delay * 2, kRetryMaxDelay);
            assert(playnite.retry_delay_ == expected_delay);
        }
        playnite.retry_delay_ = 0ms;
        const auto start = now;
        playnite.wait_before_retry();
        assert(now - start >= 125ms && now - start <= 250ms);
        return 0;
    }
    if (testcase == "identification") {
        assert(other.create_client("other"));
        assert(opens.back() == FILE_FLAG_OVERLAPPED);
        assert(playnite.connect_to_plugin(error));
        assert(opens.size() == 3);
        const auto identification = FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION;
        assert(opens[1] == identification && opens[2] == identification);
        assert(other.create_client("other-again") && opens.back() == FILE_FLAG_OVERLAPPED);
        assert(accesses.size() == 4);
        for (const auto access : accesses) assert(access == (GENERIC_READ | GENERIC_WRITE));
        platf::dxgi::NamedPipeFactory restricted;
        restricted.set_client_data_access_only();
        assert(restricted.create_client("data-only"));
        assert(accesses.back() == (FILE_READ_DATA | FILE_WRITE_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE));
        assert(other.create_client("default-after-data-only") && accesses.back() == (GENERIC_READ | GENERIC_WRITE));
        open_error = ERROR_ACCESS_DENIED;
        assert(!playnite.connect_to_plugin(error) && opens.back() == identification && errors == 1 && error == open_error);
        return 0;
    }
    if (testcase == "other caller reports missing") {
        ready_at = now + 1s;
        assert(!other.create_client("Sunshine.PlayniteExtension") && errors > 0 && opens.size() > 1);
        return 0;
    }
    if (testcase == "listener disappears after probe") {
        vanish_on_open = true;
        return !playnite.connect_to_plugin(error) && error == ERROR_FILE_NOT_FOUND && errors == 0 && opens.size() == 1 ? 0 : 1;
    }

    if (testcase == "busy listener") {
        open_error = ERROR_PIPE_BUSY;
        assert(!playnite.connect_to_plugin(error) && errors == 0 && error == ERROR_PIPE_BUSY && opens.size() > 1 && acks == 0);
        return 0;
    }
    if (testcase == "HandshakeCancelled") {
        handshake_at = now + 50100us;
        on_read_completed = [&] { playnite.running_.store(false); };
        assert(!playnite.connect_to_plugin(error) && late_completions == 1 && handshake_consumed);
        return acks == 0 && data_opens == 0 ? 0 : 1;
    }
    for (const auto &[name, delay] : std::array{
             std::pair{"HandshakeAt25000us", 25000us}, std::pair{"HandshakeAt50100us", 50100us},
             std::pair{"HandshakeAt75000us", 75000us}, std::pair{"HandshakeAt100100us", 100100us},
             std::pair{"HandshakeAt150100us", 150100us}, std::pair{"HandshakeAt200100us", 200100us}}) {
        if (testcase != name) continue;
        handshake_at = now + delay;
        const auto pipe = playnite.connect_to_plugin(error);
        const auto *data_pipe = dynamic_cast<platf::dxgi::WinPipe *>(pipe.get());
        const auto expected_late = delay % 50ms == 100us ? 1u : 0u;
        if (data_pipe && data_pipe->_pipe.get() == 2 && acks == 1 && data_opens == 1 &&
            handshake_consumed && late_completions == expected_late) return 0;
        std::cerr << "late completions=" << late_completions << ", ACKs=" << acks
                  << ", data opens=" << data_opens << '\n';
        return 1;
    }

    if (testcase == "stop wakes retry") {
        ready_at = now + 1h;
        end_at = ready_at;
        playnite.retry_cv_.on_wait = [&] { playnite.stop(); };
        playnite.run();
        return !playnite.running_.load() && opens.empty() && errors == 0 && now.time_since_epoch() == 0ms ? 0 : 1;
    }

    playnite.present = testcase != "no Playnite process";
    const auto listener_delay = testcase == "28-second handoff" ? 28s :
                                testcase == "long outage" ? 155s : 3600s;
    const bool reconnect = listener_delay < 5min;
    ready_at = now + listener_delay;
    end_at = now + 5min;
    const auto expected_connect = ready_at;
    unsigned connects = 0;
    playnite.connected_handler_ = [&] { ++connects; };
    playnite.run();
    const bool correct = reconnect ?
        connects == 1 && opens.size() == 2 && errors == 0 && now >= expected_connect && now <= expected_connect + 500ms :
        connects == 0 && opens.empty() && errors == 0 && (playnite.present || probes == 0);
    if (!correct) {
        std::cerr << "connections=" << connects << ", opens=" << opens.size() << ", errors=" << errors << '\n';
    }
    return correct ? 0 : 1;
}
'''
for marker, value in [
    ("FIELD", field), ("PIPE_ACCESS_POLICY", access_policy),
    ("MISSING_POLICY", missing_policy.group() if missing_policy else ""),
    ("NAMED_DECLARATIONS", factory_declarations("NamedPipeFactory")),
    ("ANON_DECLARATIONS", factory_declarations("AnonymousPipeFactory")),
    ("NAMED_SETTER", named_setter), ("DATA_SETTER", data_setter), ("ANONYMOUS_SETTER", anonymous_setter),
    ("CONSTANTS", constants),
    ("QUIET", "\n".join((named_quiet, anonymous_quiet, function(source, "    bool is_expected_connect_failure(")))),
    ("PIPE_OPEN", pipe_open), ("CLIENT_WAIT", client_wait), ("PIPE_TYPES", pipe_types),
    ("ACK_MESSAGE", re.search(r"constexpr uint8_t ACK_MSG = [^;]+;", header).group()),
    ("PREFETCHED_PIPE", prefetched_pipe), ("RECEIVE_METHODS", receive_methods),
    ("HANDSHAKE_METHODS", handshake_methods),
    ("NAMED_DEFINITIONS", factory_definitions("NamedPipeFactory")),
    ("ANON_DEFINITIONS", factory_definitions("AnonymousPipeFactory")),
    ("STOP", stop), ("CONNECT", connect), ("RUN", run), ("RETRY", retry),
]:
    fixture = fixture.replace(f"@{marker}@", value)
fixture = fixture.replace("std::chrono::steady_clock::now()", "fake_now()")

cases = ("backoff", "identification", "other caller reports missing", "listener disappears after probe",
         "absent listener", "28-second handoff", "long outage", "no Playnite process", "stop wakes retry",
         "busy listener", "HandshakeAt25000us", "HandshakeAt50100us", "HandshakeAt75000us",
         "HandshakeAt100100us", "HandshakeAt150100us", "HandshakeAt200100us", "HandshakeCancelled")
with tempfile.TemporaryDirectory(prefix='playnite-identification-') as directory:
    cpp = Path(directory) / 'test.cpp'
    exe = Path(directory) / 'test'
    cpp.write_text(fixture)
    subprocess.run(['c++', '-std=c++23', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                    str(cpp), '-o', str(exe)], check=True)
    failures = 0
    for case in cases:
        result = subprocess.run([str(exe), case], timeout=5)
        failures += result.returncode != 0
        print(f"{'FAIL' if result.returncode else 'PASS'} {case}", flush=True)
    print(f"{len(cases) - failures} passed, {failures} failed, 0 skipped")
    sys.exit(bool(failures))
