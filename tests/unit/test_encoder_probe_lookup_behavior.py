#!/usr/bin/env python3
"""Execute production target/key selection against inert, counted Windows boundaries.

No Windows device is opened. The old eager key path is compiled as a negative
control and must fail the same no-capture-on-cache-lookup assertions.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--compiler', default='g++')
parser.add_argument('--sanitize', action='store_true')
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
source = (root / 'src/video.cpp').read_text()


def definition(marker, opening='{', text=source):
    start = text.index(marker)
    brace = text.index(opening, start) + len(opening) - 1
    depth = 1
    end = brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


prefix = r'''
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <functional>
#include <future>
#include <iostream>
#include <mutex>
#include <optional>
#include <shared_mutex>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include "src/video_encoder_probe_policy.h"

namespace encoder_probe_policy = video::encoder_probe_policy;
using namespace std::string_view_literals;
#define SUNSHINE_ENABLE_PYROWAVE 1
#ifndef _WIN32
#define _WIN32 1
#endif
struct LUID { unsigned long LowPart; long HighPart; };
namespace platf {
struct adapter_id_t { long high_part; unsigned long low_part; bool operator==(const adapter_id_t &) const = default; };
enum class mem_type_e { dxgi };
struct resolution_t {
  std::optional<LUID> luid;
  int status = 0;
  explicit operator bool() const { return luid.has_value(); }
};
static resolution_t configured, mapped, preferred;
inline resolution_t resolve_adapter(const std::string &, const std::string &) { return configured; }
inline resolution_t resolve_output_adapter(const std::string &) { return mapped; }
inline resolution_t resolve_preferred_render_adapter(const std::string &, const std::string &) { return preferred; }
inline bool adapter_luid_equal(LUID a, LUID b) { return a.LowPart == b.LowPart && a.HighPart == b.HighPart; }
inline const char *adapter_resolution_status_name(int) { return "missing"; }
namespace dxgi {
struct wgc_adapter_identity_t { LUID luid; std::string output_name; };
struct capture_output_identity_t { std::string output_name; adapter_id_t adapter_id; };
static std::optional<wgc_adapter_identity_t> wgc;
static int capture_tests = 0;
static std::optional<capture_output_identity_t> automatic;
inline auto get_last_wgc_adapter_identity() { return wgc; }
inline std::optional<capture_output_identity_t> resolve_automatic_capture_output(
    mem_type_e, const std::optional<adapter_id_t> &required = std::nullopt) {
  ++capture_tests;
  if (automatic && (!required || *required == automatic->adapter_id)) return automatic;
  return std::nullopt;
}
}
}
namespace boost { inline bool iequals(const std::string &a, const std::string &b) { return a == b; } }
namespace config {
static std::shared_mutex apply_gate;
inline std::shared_mutex &apply_gate_mutex() { return apply_gate; }
static std::string active_output;
inline std::string get_active_output_name() { return active_output; }
struct config_t {
  std::string encoder, adapter_name, adapter_pnp_id;
  int hevc_mode = 0, av1_mode = 0;
  bool pyrowave = false;
  struct {
    int amd_coder = 0, amd_ltr_frames = 0, amd_input_queue_size = 0, amd_av1_tiles = 0;
    std::optional<int> amd_usage_h264, amd_usage_hevc, amd_usage_av1,
      amd_rc_h264, amd_rc_hevc, amd_rc_av1, amd_quality_h264, amd_quality_hevc,
      amd_quality_av1, amd_qvbr_quality_level, amd_vbaq, amd_preanalysis,
      amd_enforce_hrd, amd_lowlatency_mode, amd_high_motion_quality_boost,
      amd_smart_access_video, amd_av1_screen_content, amd_av1_latency_mode;
  } amd;
} video;
}
namespace display_device {
static bool active = false;
inline std::string map_output_name(const std::string &s) { return s; }
inline bool output_is_active(const std::string &) { return active; }
}
struct gate_t { bool quarantined = false; bool is_quarantined() const { return quarantined; } } native_amf_lifecycle_gate;
struct advertised_encoder_capabilities_t {
  int hevc_mode = 0;
  int av1_mode = 0;
  int pyrowave_mode = 0;
};
#define BOOST_LOG(level) std::cerr
static std::mutex encoder_probe_mutex;
static std::atomic_int active_pyrowave_mode {0};
static std::atomic_int pyrowave_probe_calls {0};
static std::optional<bool> next_pyrowave_support;
static auto probe_now = std::chrono::steady_clock::time_point {} + std::chrono::hours(1);
static std::function<void()> pyrowave_probe_endpoint;
namespace pyrowave::host {
std::optional<bool> probe(const std::optional<platf::adapter_id_t> &adapter, std::string &) {
  assert(adapter == (platf::adapter_id_t {0, 1}));
  ++pyrowave_probe_calls;
  if (pyrowave_probe_endpoint) pyrowave_probe_endpoint();
  return next_pyrowave_support;
}
}
'''
production = '\n'.join([
    definition('struct probe_cache_key_t') + ';',
    definition('struct probe_adapter_identity_t') + ';',
    definition('struct probe_target_t') + ';',
    source[source.index('constexpr auto pyrowave_probe_retry_interval'):source.index('struct EncoderProbeCacheState')],
    definition('struct EncoderProbeCacheState') + ';',
    definition('EncoderProbeCacheState &encoder_probe_cache_state()'),
    'auto &state = encoder_probe_cache_state();',
    definition('bool probe_cache_matches('),
    definition('struct encoder_probe_status_t') + ';',
    definition('encoder_probe_status_t encoder_probe_status_for_key('),
    definition('void update_probe_cache(', ') {'),
    definition('int probe_pyrowave('),
    definition('bool cached_pyrowave_probe_due('),
    definition('void retry_cached_pyrowave_probe('),
    definition('void schedule_pending_pyrowave_probe('),
    definition('void wait_for_pending_pyrowave_probe('),
    definition('platf::adapter_id_t adapter_id_from_luid'),
    definition('std::string adapter_cache_identity'),
    definition('std::string luid_cache_identity'),
    definition('probe_target_t resolve_probe_target('),
    definition('probe_cache_key_t build_probe_cache_key('),
]).replace('std::chrono::steady_clock::now()', 'probe_now')

production += r'''
int probe_with_cached_encoders(const probe_cache_key_t &cache_key) {
  std::lock_guard lock(encoder_probe_mutex);
  constexpr bool wants_hdr = false, wants_hevc = true, wants_hevc_hdr = false;
  constexpr bool wants_av1 = true, wants_av1_hdr = false;
''' + definition('if (probe_cache_matches(cache_key, wants_hdr,') + r'''
  return -1;
}
'''

main = r'''
static const LUID a {1, 0}, b {2, 0};
static void reset() {
  config::video = {};
  config::active_output.clear();
  platf::configured = {}; platf::mapped = {}; platf::preferred = {};
  platf::dxgi::wgc.reset();
  platf::dxgi::automatic = platf::dxgi::capture_output_identity_t {"A", {0, 1}};
  platf::dxgi::capture_tests = 0;
  display_device::active = false;
  state.pending_virtual_display_adapter_hint.reset();
  state.pending_virtual_display_adapter_hint_ready_for_verification = false;
  native_amf_lifecycle_gate.quarantined = false;
}
int main() {
  reset();
  state.pending_virtual_display_adapter_hint = a;
  config::video.pyrowave = true;
  const auto cached = build_probe_cache_key();
  for (int i = 0; i < 100; ++i) assert(build_probe_cache_key() == cached);
  assert(cached.adapter_identity == "luid=0:1" && cached.adapter_identity_resolved);
  assert(platf::dxgi::capture_tests == 0);

  // A real probe still verifies capture selection, never the lookup-only target.
  const auto target = resolve_probe_target();
  assert(target.display_name == "A" && target.required_adapter == (platf::adapter_id_t {0, 1}));
  assert(platf::dxgi::capture_tests == 1);
  assert(build_probe_cache_key(&target) == cached);
  assert(platf::dxgi::capture_tests == 1);

  // A different hint cannot reuse capabilities, even with the old output present.
  state.pending_virtual_display_adapter_hint = b;
  assert(!(build_probe_cache_key() == cached));
  assert(platf::dxgi::capture_tests == 1);
  // Identity is only an expectation; actual observed-probe mismatch stays rejected.
  using namespace video::encoder_probe_policy;
  assert(!own_successful_cache_key({"", "luid=0:2", true}, {"luid=0:2", "luid=0:1"}));
  assert(!own_successful_cache_key({"", "luid=0:2", true}, {"luid=0:2", std::nullopt}));

  // Each configuration gate is still part of the key, not a stale-global shortcut.
  state.pending_virtual_display_adapter_hint = a;
  config::video.hevc_mode = 3; assert(!(build_probe_cache_key() == cached));
  config::video.hevc_mode = 0;
  config::video.av1_mode = 3; assert(!(build_probe_cache_key() == cached));
  config::video.av1_mode = 0;
  config::video.pyrowave = false; assert(!(build_probe_cache_key() == cached));
  config::video.pyrowave = true;
  native_amf_lifecycle_gate.quarantined = true; assert(!(build_probe_cache_key() == cached));
  native_amf_lifecycle_gate.quarantined = false;
  config::video.encoder = "different"; assert(!(build_probe_cache_key() == cached));
  assert(platf::dxgi::capture_tests == 1);

  reset();
  config::video.adapter_name = "configured";
  platf::configured.luid = a;
  const auto configured_key = build_probe_cache_key();
  for (int i = 0; i < 100; ++i) assert(build_probe_cache_key() == configured_key);
  assert(platf::dxgi::capture_tests == 0);
  assert(resolve_probe_target().display_name == "A");
  assert(platf::dxgi::capture_tests == 1);
  platf::configured.luid = b;
  assert(!(build_probe_cache_key() == configured_key));
  platf::configured.luid.reset();
  assert(!build_probe_cache_key().adapter_identity_resolved);
  assert(platf::dxgi::capture_tests == 1);

  // Configured adapter remains authoritative over a stale WGC identity.
  platf::configured.luid = a;
  config::active_output = "B"; display_device::active = true;
  platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {b, "B"};
  assert(build_probe_cache_key().adapter_identity == "luid=0:1");
  assert(platf::dxgi::capture_tests == 1);

  // Removing the hint/configuration does not pin Automatic to a prior GPU.
  reset();
  state.pending_virtual_display_adapter_hint = a;
  const auto hinted = build_probe_cache_key();
  state.pending_virtual_display_adapter_hint.reset();
  platf::dxgi::automatic = platf::dxgi::capture_output_identity_t {"B", {0, 2}};
  assert(build_probe_cache_key().adapter_identity == "luid=0:2");
  assert(!(build_probe_cache_key() == hinted));
  assert(platf::dxgi::capture_tests == 2);
  // Existing WGC and explicit current-output identities still avoid active tests.
  config::active_output = "B"; display_device::active = true;
  platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {b, "B"};
  assert(build_probe_cache_key().adapter_identity == "luid=0:2");
  assert(platf::dxgi::capture_tests == 2);
  platf::dxgi::wgc.reset(); platf::mapped.luid = b;
  assert(build_probe_cache_key().adapter_identity == "luid=0:2");
  assert(platf::dxgi::capture_tests == 2);

  // A transient PyroWave failure leaves the ordinary adapter cache usable.
  config::video.pyrowave = true;
  state.cache_key = cached;
  state.valid = true;
  state.hevc_passed = state.av1_passed = true;
  state.advertised_capabilities = {.hevc_mode = 3, .av1_mode = 2};
  state.pending_pyrowave_probe_adapter = platf::adapter_id_t {0, 1};
  assert(probe_with_cached_encoders(cached) == 0);
  assert(pyrowave_probe_calls == 0 && state.pending_pyrowave_probe_adapter);

  schedule_pending_pyrowave_probe("luid=0:2");
  assert(!state.scheduled_pyrowave_probe.valid());
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  wait_for_pending_pyrowave_probe();
  assert(pyrowave_probe_calls == 1);
  assert(state.pending_pyrowave_probe_adapter);
  assert(state.advertised_capabilities.pyrowave_mode == 0);
  assert(state.pyrowave_probe_retry_after == probe_now + pyrowave_probe_retry_interval);
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  assert(!state.scheduled_pyrowave_probe.valid());
  assert(pyrowave_probe_calls == 1);

  probe_now += pyrowave_probe_retry_interval;
  next_pyrowave_support = true;
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  wait_for_pending_pyrowave_probe();
  assert(pyrowave_probe_calls == 2);
  assert(!state.pending_pyrowave_probe_adapter);
  assert(state.valid && state.cache_key == cached);
  assert(state.advertised_capabilities.hevc_mode == 3);
  assert(state.advertised_capabilities.av1_mode == 2);
  assert(state.advertised_capabilities.pyrowave_mode == 2 && active_pyrowave_mode == 2);
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  assert(!state.scheduled_pyrowave_probe.valid());

  state.pending_pyrowave_probe_adapter = platf::adapter_id_t {0, 1};
  state.advertised_capabilities.pyrowave_mode = 0;
  active_pyrowave_mode = 0;

  // The discovery hint has gone away and lookup now sees adapter B. Retry
  // adapter A from the matching snapshot while ordinary probing stays free.
  std::promise<void> entered, release;
  auto entered_probe = entered.get_future();
  auto release_probe = release.get_future();
  pyrowave_probe_endpoint = [&] {
    entered.set_value();
    release_probe.wait();
  };
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  assert(entered_probe.wait_for(std::chrono::seconds(2)) == std::future_status::ready);
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  assert(pyrowave_probe_calls == 3);

  {
    std::unique_lock probe_lock(encoder_probe_mutex, std::try_to_lock);
    assert(probe_lock.owns_lock());
    // Publish a replacement that retains the same adapter key.
    update_probe_cache(cached, true, false, true, false, true, false,
                       {.hevc_mode = 2, .av1_mode = 2}, platf::adapter_id_t {0, 1});
  }
  release.set_value();
  wait_for_pending_pyrowave_probe();
  assert(pyrowave_probe_calls == 3);
  assert(state.advertised_capabilities.pyrowave_mode == 0 && active_pyrowave_mode == 0);

  pyrowave_probe_endpoint = {};
  probe_now += pyrowave_probe_retry_interval;
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  wait_for_pending_pyrowave_probe();
  assert(pyrowave_probe_calls == 4);
  assert(state.advertised_capabilities.hevc_mode == 2 && state.advertised_capabilities.av1_mode == 2);
  assert(state.advertised_capabilities.pyrowave_mode == 2 && active_pyrowave_mode == 2);

  state.pending_virtual_display_adapter_hint = a;
  update_probe_cache(cached, true, false, true, false, true, false,
                     {.hevc_mode = 2, .av1_mode = 2}, platf::adapter_id_t {0, 1});
  active_pyrowave_mode = 0;
  probe_now += pyrowave_probe_retry_interval;

  // Enter the worker with the key it captured before PyroWave was disabled.
  config::video.pyrowave = false;
  {
    std::unique_lock probe_lock(encoder_probe_mutex);
    retry_cached_pyrowave_probe(cached, probe_lock);
  }
  assert(pyrowave_probe_calls == 4);
  assert(!encoder_probe_status_for_key(build_probe_cache_key()).successful);

  config::video.pyrowave = true;
  const auto restored = encoder_probe_status_for_key(build_probe_cache_key());
  assert(restored.successful && restored.advertised_capabilities.pyrowave_mode == 0);
  assert(state.pending_pyrowave_probe_adapter && active_pyrowave_mode == 0);

  // Disable PyroWave while a supported adapter's child probe is running.
  std::promise<void> child_entered, finish_child;
  auto child_ready = child_entered.get_future();
  auto child_release = finish_child.get_future();
  pyrowave_probe_endpoint = [&] {
    child_entered.set_value();
    child_release.wait();
  };
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  assert(child_ready.wait_for(std::chrono::seconds(2)) == std::future_status::ready);
  {
    std::unique_lock apply_lock(config::apply_gate_mutex(), std::try_to_lock);
    assert(apply_lock.owns_lock());
    config::video.pyrowave = false;
  }
  finish_child.set_value();
  wait_for_pending_pyrowave_probe();
  assert(pyrowave_probe_calls == 5);
  assert(state.pending_pyrowave_probe_adapter && active_pyrowave_mode == 0);
  assert(state.advertised_capabilities.pyrowave_mode == 0);

  config::video.pyrowave = true;
  pyrowave_probe_endpoint = {};
  schedule_pending_pyrowave_probe(cached.adapter_identity);
  wait_for_pending_pyrowave_probe();
  const auto recovered = encoder_probe_status_for_key(build_probe_cache_key());
  assert(recovered.successful && recovered.advertised_capabilities.pyrowave_mode == 2);
  assert(pyrowave_probe_calls == 6 && !state.pending_pyrowave_probe_adapter && active_pyrowave_mode == 2);
}
'''


def test_windows_probe_child_stage(temp):
    # Compile both production subprocess endpoints with a fake process and mapping.
    core = (root / 'src/platform/windows/pyrowave_d3d11_core.cpp').read_text()
    header = (root / 'src/platform/windows/pyrowave_d3d11_core.h').read_text()
    core_types = core[core.index('constexpr std::size_t probe_detail_capacity'):
                      core.index('// Matches params_cbuffer')]
    option_start = header.index('inline constexpr std::string_view probe_child_option')
    option = header[option_start:header.index(';', option_start) + 1]
    dispatch_start = header.index('std::optional<int> dispatch_probe_child(')
    dispatch = header[dispatch_start:header.index(';', dispatch_start) + 1]
    stubs = r'''
#include <algorithm>
#include <array>
#include <cassert>
#include <charconv>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

using DWORD = std::uint32_t;
using LONG = std::int32_t;
using HRESULT = LONG;
using SIZE_T = std::size_t;
using HANDLE = void *;
struct LUID { DWORD LowPart; LONG HighPart; };
struct SECURITY_ATTRIBUTES { DWORD size; void *descriptor; bool inherit; };
struct attribute_list_t {};
using LPPROC_THREAD_ATTRIBUTE_LIST = attribute_list_t *;
struct STARTUPINFOEXW {
  struct { DWORD cb; } StartupInfo;
  LPPROC_THREAD_ATTRIBUTE_LIST lpAttributeList;
};
struct PROCESS_INFORMATION { HANDLE hProcess, hThread; };
constexpr auto INVALID_HANDLE_VALUE = nullptr;
constexpr DWORD FILE_MAP_READ = 1, FILE_MAP_WRITE = 2, PAGE_READWRITE = 3;
constexpr DWORD CREATE_NO_WINDOW = 1, EXTENDED_STARTUPINFO_PRESENT = 2;
constexpr DWORD PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 1, SEM_FAILCRITICALERRORS = 1, SEM_NOGPFAULTERRORBOX = 2;
constexpr DWORD WAIT_OBJECT_0 = 0, WAIT_TIMEOUT = 258, ERROR_TIMEOUT = 1460, fault_code = 42;
constexpr bool TRUE = true;

enum class outcome { before_probe, during_probe, unsupported, supported, no_child_view };
static outcome next_outcome;
static DWORD exit_code;
static int probe_calls;
static std::vector<std::byte> shared_buffer;
struct fake_probe_fault {};

bool probe(const LUID *luid, std::string &detail) {
  assert(luid && luid->HighPart == -123 && luid->LowPart == 4294967295u);
  ++probe_calls;
  if (next_outcome == outcome::during_probe) {
    throw fake_probe_fault {};
  }
  detail = "GPU lacks fence import";
  return next_outcome == outcome::supported;
}

DWORD GetModuleFileNameW(HANDLE, wchar_t *filename, DWORD) {
  filename[0] = L'x';
  filename[1] = L'\0';
  return 1;
}
HANDLE CreateFileMappingW(HANDLE, SECURITY_ATTRIBUTES *, DWORD, DWORD, DWORD size, const wchar_t *) {
  shared_buffer.assign(size, std::byte {});
  return shared_buffer.data();
}
void *MapViewOfFile(HANDLE mapping, DWORD access, DWORD, DWORD, SIZE_T size) {
  assert(mapping == shared_buffer.data() && size == shared_buffer.size());
  return access == FILE_MAP_WRITE && next_outcome == outcome::no_child_view ? nullptr : mapping;
}
void CloseHandle(HANDLE) {}
void UnmapViewOfFile(const void *) {}
bool InitializeProcThreadAttributeList(LPPROC_THREAD_ATTRIBUTE_LIST list, DWORD, DWORD, SIZE_T *size) {
  *size = sizeof(attribute_list_t);
  return list != nullptr;
}
void DeleteProcThreadAttributeList(LPPROC_THREAD_ATTRIBUTE_LIST) {}
bool UpdateProcThreadAttribute(LPPROC_THREAD_ATTRIBUTE_LIST, DWORD, DWORD, void *, SIZE_T, void *, SIZE_T *) { return true; }
bool CreateProcessW(const wchar_t *, wchar_t *, void *, void *, bool, DWORD, void *,
                    const wchar_t *, void *, PROCESS_INFORMATION *child) {
  child->hProcess = child->hThread = child;
  return true;
}
DWORD GetLastError() { return 0; }
DWORD GetErrorMode() { return 0; }
void SetErrorMode(DWORD) {}
void TerminateProcess(HANDLE, DWORD) {}
LONG InterlockedExchange(volatile LONG *value, LONG replacement) {
  const LONG old = *value;
  *value = replacement;
  return old;
}
bool GetExitCodeProcess(HANDLE, DWORD *code) {
  *code = exit_code;
  return true;
}
'''
    wait = r'''
DWORD WaitForSingleObject(HANDLE, DWORD) {
  exit_code = fault_code;
  if (next_outcome != outcome::before_probe) {
    char executable[] = "x", option[] = "--pyrowave-probe", high[] = "-123", low[] = "4294967295";
    auto handle = std::to_string(reinterpret_cast<std::uintptr_t>(shared_buffer.data()));
    char *argv[] = {executable, option, handle.data(), high, low};
    try {
      exit_code = *dispatch_probe_child(5, argv);
    } catch (const fake_probe_fault &) {
      // The fake OS reports the same status for both faults.
    }
  }
  return WAIT_OBJECT_0;
}
'''
    checks = r'''
int main() {
  const LUID luid {4294967295u, -123};
  std::string detail;
  next_outcome = outcome::before_probe;
  assert(!probe_in_child(&luid, detail).has_value());
  assert(probe_calls == 0 && detail.find("0x0000002A") != std::string::npos);

  next_outcome = outcome::during_probe;
  assert(probe_in_child(&luid, detail) == false);
  assert(probe_calls == 1 && detail.find("0x0000002A") != std::string::npos);

  next_outcome = outcome::unsupported;
  assert(probe_in_child(&luid, detail) == false && detail == "GPU lacks fence import");
  next_outcome = outcome::supported;
  assert(probe_in_child(&luid, detail) == true && detail.empty());
  assert(probe_calls == 3);

  next_outcome = outcome::no_child_view;
  assert(!probe_in_child(&luid, detail).has_value() && probe_calls == 3);
}
'''
    cpp = temp / 'pyrowave-probe-child-stage.cpp'
    cpp.write_text('\n'.join([
        stubs, core_types, option, dispatch, wait,
        definition('std::string hresult_string(', text=core),
        definition('std::optional<bool> probe_in_child(', text=core),
        definition('std::optional<int> dispatch_probe_child(', text=core),
        checks,
    ]))
    binary = temp / 'pyrowave-probe-child-stage'
    subprocess.run([args.compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror',
                    str(cpp), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)


def test_disabled_pyrowave_probe(temp):
    # Compile the production fallback and its header with stubbed dependency types.
    (temp / 'platform').mkdir()
    (temp / 'platform/common.h').write_text('namespace platf { struct adapter_id_t {}; }\n')
    (temp / 'libavutil').mkdir()
    (temp / 'libavutil/pixfmt.h').write_text(
        'enum AVColorPrimaries : int {}; enum AVColorTransferCharacteristic : int {};\n'
        'enum AVColorSpace : int {}; enum AVColorRange : int {};\n')
    fallback = temp / 'pyrowave-disabled.cpp'
    fallback.write_text((root / 'src/pyrowave_host.cpp').read_text() + r'''
#include <cassert>
int main() {
  std::string detail;
  const auto supported = pyrowave::host::probe(std::nullopt, detail);
  assert(supported.has_value() && !*supported);
  assert(detail.find("SUNSHINE_ENABLE_PYROWAVE=OFF") != std::string::npos);
}
''')
    binary = temp / 'pyrowave-disabled'
    subprocess.run([args.compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-I', str(temp),
                    '-I', str(root / 'src'), str(fallback), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)


with tempfile.TemporaryDirectory(prefix='encoder-probe-lookup-') as temp:
    test_windows_probe_child_stage(Path(temp))
    test_disabled_pyrowave_probe(Path(temp))
    for name, code, expect_success in [
        ('production', production, True),
        ('old-eager-key', production.replace('resolve_probe_target(false).adapter_identity',
                                             'resolve_probe_target().adapter_identity'), False),
    ]:
        cpp = Path(temp) / (name + '.cpp')
        binary = Path(temp) / name
        cpp.write_text(prefix + code + main)
        flags = ['-std=c++20', '-O1', '-g', '-Wall', '-Wextra', '-pthread', '-I', str(root)]
        if args.sanitize:
            flags += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
        subprocess.run([args.compiler, *flags, str(cpp), '-o', str(binary)], check=True)
        env = {**os.environ, 'ASAN_OPTIONS': 'detect_leaks=0'}
        result = subprocess.run([str(binary)], env=env, capture_output=True, text=True)
        if expect_success != (result.returncode == 0):
            raise AssertionError(f'{name}: unexpected exit {result.returncode}\n{result.stderr}')
        if not expect_success and 'capture_tests == 0' not in result.stderr:
            raise AssertionError(f'negative control failed for an unrelated reason:\n{result.stderr}')
        print(f'{name}: expected outcome verified')
