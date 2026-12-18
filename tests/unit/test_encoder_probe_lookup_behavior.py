#!/usr/bin/env python3
"""Execute production target/key selection against inert, counted Windows boundaries.

No Windows device is opened. The old eager key path is compiled as a negative
control and must fail the same no-capture-on-cache-lookup assertions.
Windows HTTP discovery is also compiled to test launch-hint ownership.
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
nvhttp = (root / 'src/nvhttp.cpp').read_text()


def definition(marker, source=source):
    start = source.index(marker)
    brace = source.index('{', start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


prefix = r'''
#include <cassert>
#include <cstdint>
#include <iostream>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include "src/video_encoder_probe_policy.h"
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
static std::string active_output;
inline std::string get_active_output_name() { return active_output; }
struct video_t {
  enum class virtual_display_mode_e { disabled, enabled };
  virtual_display_mode_e virtual_display_mode = virtual_display_mode_e::disabled;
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
struct state_t {
  std::mutex mutex;
  std::optional<LUID> pending_virtual_display_adapter_hint;
  std::uint64_t pending_virtual_display_adapter_hint_lease = 0;
  std::uint64_t next_pending_virtual_display_adapter_hint_lease = 0;
  bool pending_virtual_display_adapter_hint_ready_for_verification = false;
};
static state_t state;
state_t &encoder_probe_cache_state() { return state; }
'''
production = '\n'.join([
    definition('struct probe_cache_key_t') + ';',
    definition('struct probe_adapter_identity_t') + ';',
    definition('struct probe_target_t') + ';',
    definition('platf::adapter_id_t adapter_id_from_luid'),
    definition('std::string adapter_cache_identity'),
    definition('std::string luid_cache_identity'),
    definition('probe_target_t resolve_probe_target('),
    definition('probe_cache_key_t build_probe_cache_key('),
])
http_discovery = r'''
#define BOOST_LOG(level) std::clog
namespace util {
template<class F> struct guard {
  F cleanup;
  ~guard() { cleanup(); }
};
template<class F> guard<F> fail_guard(F cleanup) { return {cleanup}; }
}
namespace video {
using encoder_probe_adapter_hint_lease_t = std::uint64_t;
''' + '\n'.join([
    definition('encoder_probe_adapter_hint_lease_t set_pending_virtual_display_adapter_hint('),
    definition('bool mark_pending_virtual_display_adapter_hint_ready_for_verification('),
    definition('bool clear_pending_virtual_display_adapter_hint('),
]) + r'''
struct advertised_encoder_capabilities_t {};
static std::string cached_adapter;
static int probes = 0;
static std::optional<platf::adapter_id_t> probed_adapter;
advertised_encoder_capabilities_t advertised_encoder_capabilities(
    bool probe, bool *complete, std::string *identity) {
  *identity = build_probe_cache_key().adapter_identity;
  if (probe) {
    ++probes;
    probed_adapter = resolve_probe_target().required_adapter;
    cached_adapter = *identity;
  }
  *complete = *identity == cached_adapter;
  return {};
}
}
namespace VDISPLAY {
struct ensure_result_t {
  bool owns_temporary_probe_request() const { return true; }
  bool ready_for_capture() const { return false; }
};
static int ensures = 0, cleanups = 0;
static std::optional<platf::adapter_id_t> ensured_adapter;
ensure_result_t ensure_display(const std::optional<LUID> &required) {
  ++ensures;
  ensured_adapter = required ? std::optional {adapter_id_from_luid(*required)} : std::nullopt;
  return {};
}
void cleanup_ensure_display(const ensure_result_t &) { ++cleanups; }
}
struct http_encoder_capabilities_t {
  video::advertised_encoder_capabilities_t advertised;
  bool probe_complete = false;
};
void log_http_encoder_capabilities(const video::advertised_encoder_capabilities_t &,
                                   bool, std::string_view, std::string_view) {}
static bool stream_active = false;
bool has_stream_session_activity() { return stream_active; }
bool has_active_or_stopping_stream_session() { return has_stream_session_activity(); }
std::mutex &stream_lifecycle_mutex() {
  static std::mutex mutex;
  return mutex;
}
''' + definition('http_encoder_capabilities_t advertised_encoder_capabilities_for_http(', nvhttp)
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
  config::video.pyrowave = true; assert(!(build_probe_cache_key() == cached));
  config::video.pyrowave = false;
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

  // Model discovery on its own worker before launch publishes a pending RTSP
  // owner. DXGI still reports AMD, and WGC has yet to identify the output.
  reset();
  const LUID nvidia {93224, 0}, amd {106247, 0};
  config::active_output = "virtual-output";
  config::video.virtual_display_mode = config::video_t::virtual_display_mode_e::enabled;
  display_device::active = true;
  platf::mapped.luid = amd;
  platf::preferred.luid = nvidia;
  using namespace video;
  for (const bool cache_hit : {true, false}) {
    cached_adapter = cache_hit ? "luid=0:93224" : "";
    std::unique_lock launch_lock(stream_lifecycle_mutex());
    const auto lease = set_pending_virtual_display_adapter_hint(nvidia);
    assert(mark_pending_virtual_display_adapter_hint_ready_for_verification(lease));
    http_encoder_capabilities_t reply;
    std::thread discovery([&] { reply = advertised_encoder_capabilities_for_http(); });
    discovery.join();

    const auto launch_target = resolve_probe_target();
    assert(launch_target.required_adapter == adapter_id_from_luid(nvidia) &&
           "HTTP discovery erased the launch adapter before the probe");
    assert(reply.probe_complete == cache_hit);
    assert(build_probe_cache_key().adapter_identity == "luid=0:93224");
    assert(probes == 0 && VDISPLAY::ensures == 0 && VDISPLAY::cleanups == 0);
    assert(clear_pending_virtual_display_adapter_hint(lease));
  }

  // Idle discovery still matches or probes the preferred GPU, even with the
  // AMD output visible. Its temporary hint disappears when the call returns.
  cached_adapter = "luid=0:93224";
  assert(advertised_encoder_capabilities_for_http().probe_complete);
  assert(probes == 0 && VDISPLAY::ensures == 0 && VDISPLAY::cleanups == 0);
  assert(resolve_probe_target().required_adapter == adapter_id_from_luid(amd));
  cached_adapter.clear();
  assert(advertised_encoder_capabilities_for_http().probe_complete);
  assert(probes == 1 && probed_adapter == adapter_id_from_luid(nvidia));
  assert(VDISPLAY::ensures == 1 && VDISPLAY::cleanups == 1);
  assert(VDISPLAY::ensured_adapter == adapter_id_from_luid(nvidia));
  assert(resolve_probe_target().required_adapter == adapter_id_from_luid(amd));
  std::cout << "4 HTTP discovery adapter scenarios passed\n";
}
'''
with tempfile.TemporaryDirectory(prefix='encoder-probe-lookup-') as temp:
    for name, code, expect_success in [
        ('production', production, True),
        ('old-eager-key', production.replace('resolve_probe_target(false).adapter_identity',
                                             'resolve_probe_target().adapter_identity'), False),
    ]:
        cpp = Path(temp) / (name + '.cpp')
        binary = Path(temp) / name
        cpp.write_text(prefix + code + http_discovery + main)
        flags = ['-std=c++20', '-O1', '-g', '-Wall', '-Wextra', '-pthread', '-I', str(root)]
        if args.sanitize:
            flags += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
        subprocess.run([args.compiler, *flags, str(cpp), '-o', str(binary)], check=True)
        env = {**os.environ, 'ASAN_OPTIONS': 'detect_leaks=0'}
        result = subprocess.run([str(binary)], env=env, capture_output=True, text=True, timeout=15)
        if expect_success != (result.returncode == 0):
            raise AssertionError(f'{name}: unexpected exit {result.returncode}\n{result.stderr}')
        if not expect_success and 'capture_tests == 0' not in result.stderr:
            raise AssertionError(f'negative control failed for an unrelated reason:\n{result.stderr}')
        print(result.stdout, end='')
        print(f'{name}: expected outcome verified')
