#!/usr/bin/env python3
"""Execute production target/key selection against inert, counted Windows boundaries.

No Windows device is opened. The old eager key path is compiled as a negative
control and must fail the same no-capture-on-cache-lookup assertions.
Also exercise discovery and WebRTC startup selection with deterministic GPU and sleep boundaries.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

parser = argparse.ArgumentParser()
parser.add_argument('--compiler', default='g++')
parser.add_argument('--sanitize', action='store_true')
cases = ('lookup', 'discovery', 'cleanup', 'power', 'webrtc', 'handoff', 'amf', 'active', 'binding', 'observed',
         'deferred', 'rtsp-offer', 'late-av1', 'input-420', 'input-444', 'confirmed-input', 'startup-hevc', 'startup-av1', 'startup-main10',
         'input-offer', 'input-stale', 'startup-ready', 'startup-expired',
         'materialized-owner', 'owner-budget', 'owner-budget-control', 'preferred-incompatible',
         'codec-owner-control', 'codec-owner-boundary', 'input-pnp-restart', 'input-pnp-boundary',
         'owner-shutdown', 'input-recovered-return', 'amf-deadline', 'amf-deadline-control', 'amf-deadline-boundary',
         'published-input-restart', 'published-input-restart-control', 'published-input-restart-boundary')
cases += ('fractional-av1-safety', 'fractional-amf-safety')
cases += ('positive-av1-safety', 'positive-amf-safety', 'initial-owner-publication')
parser.add_argument('--case', choices=cases)
root = Path(__file__).resolve().parents[2]
source = (root / 'src/video.cpp').read_text()
nvhttp = (root / 'src/nvhttp.cpp').read_text()
power = (root / 'src/power_action.cpp').read_text()
video_header = (root / 'src/video.h').read_text()
webrtc = (root / 'src/webrtc_stream.cpp').read_text()
rtsp = (root / 'src/rtsp.cpp').read_text()
config_source = (root / 'src/config.cpp').read_text()
input_binding_call = rtsp.index('!video::bind_verified_input_encoder(config.monitor')
input_binding_begin = rtsp.rindex('} else if (', 0, input_binding_call) + len('} else if (')
input_binding_condition = rtsp[input_binding_begin:rtsp.index(') {', input_binding_call)]
input_binding_condition = input_binding_condition.replace('config.monitor', 'config')


def definition(marker, source=source, body_after=None):
    start = source.index(marker)
    brace = source.index('{', start if body_after is None else source.index(body_after, start))
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


prefix = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <iostream>
#include <latch>
#include <vector>
#include <memory>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <shared_mutex>
#include <thread>
#include <utility>
#include "src/power_action.h"
#include "src/platform/windows/display_helper_v2/timing.h"
#include "src/pyrowave_protocol.h"
#include "src/thread_safe.h"
#include "src/video_encoder_probe_policy.h"
#include "third-party/moonlight-common-c/src/Limelight.h"
#ifndef _WIN32
#define _WIN32 1
#endif
using namespace std::literals;
struct LUID { unsigned long LowPart; long HighPart; };
namespace display_helper_integration {
constexpr auto kStreamStartApplyVerificationTimeout = display_helper::v2::timing::kStreamStartApplyBudget;
}
namespace mail {
static int adapter_waits;
static std::chrono::steady_clock::time_point adapter_clock;
static std::chrono::milliseconds display_apply_elapsed;
static std::function<void()> on_adapter_wait;
struct shutdown_signal_t: safe::signal_t {
  bool view(std::chrono::milliseconds duration) {
    ++adapter_waits;
    adapter_clock += duration;
    if (on_adapter_wait) on_adapter_wait();
    return peek();
  }
};
std::shared_ptr<shutdown_signal_t> process_shutdown_event() {
  static auto event = std::make_shared<shutdown_signal_t>();
  return event;
}
}
static std::latch *lookup_entered, *release_lookup;
static void pause_lookup() {
  if (lookup_entered) {
    lookup_entered->count_down();
    release_lookup->wait();
  }
}
namespace platf {
struct adapter_id_t { long high_part; unsigned long low_part; bool operator==(const adapter_id_t &) const = default; };
enum class mem_type_e { dxgi };
enum adapter_resolution_status_e { unknown, not_found };
struct resolution_t {
  std::optional<LUID> luid;
  int status = 0;
  std::string pnp_id {};
  explicit operator bool() const { return luid.has_value(); }
};
using adapter_resolution_t = resolution_t;
static resolution_t configured, mapped, preferred;
inline std::string confirmed_adapter_pnp_id(const LUID &) { return {}; }
static std::function<resolution_t(const std::string &)> output_lookup;
static int renderer_misses;
inline resolution_t resolve_adapter(const std::string &, const std::string &) {
  if (renderer_misses > 0) {
    --renderer_misses;
    return {};
  }
  return configured;
}
inline resolution_t resolve_output_adapter(const std::string &output) {
  return output_lookup ? output_lookup(output) : mapped;
}
inline resolution_t resolve_preferred_render_adapter(const std::string &name, const std::string &pnp) {
  pause_lookup();
  return name.empty() && pnp.empty() ? preferred : configured;
}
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
inline std::optional<std::string> runtime_output_name_override() {
  return active_output == "virtual-output" ? std::optional {active_output} : std::nullopt;
}
struct video_t {
  enum class virtual_display_mode_e { disabled, enabled };
  virtual_display_mode_e virtual_display_mode = virtual_display_mode_e::disabled;
  std::string encoder, adapter_name, adapter_pnp_id;
  int hevc_mode = 0, av1_mode = 0;
  bool pyrowave = false;
  struct dd_t {
    enum class hdr_request_override_e { disabled, force_on, force_off };
    hdr_request_override_e hdr_request_override = hdr_request_override_e::disabled;
  } dd;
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
static bool skip_recovery = false;
static int recovery_queries = 0;
enum class DisplayRecoveryBehavior { Skip };
struct DisplayRecoveryBehaviorGuard {
  bool was_skipping = skip_recovery;
  explicit DisplayRecoveryBehaviorGuard(DisplayRecoveryBehavior) { skip_recovery = true; }
  ~DisplayRecoveryBehaviorGuard() { skip_recovery = was_skipping; }
};
inline std::string map_output_name(const std::string &s) {
  pause_lookup();
  if (!skip_recovery) ++recovery_queries;
  return s;
}
inline bool output_is_active(const std::string &) {
  if (!skip_recovery) ++recovery_queries;
  return active;
}
inline int name_queries, inconclusive_name, missing_snapshots;
struct source_t { std::vector<std::string> device_ids; };
inline std::optional<source_t> active_display_source_for_display_name(const std::string &name) {
  if (missing_snapshots == 200 && name_queries < 6) return source_t {{"another-device"}};
  return source_t {{name}};
}
inline std::optional<std::string> active_display_name_for_device_id(const std::string &id) {
  if (++name_queries == inconclusive_name || name_queries <= missing_snapshots) return std::nullopt;
  return active && id == "virtual-output" ? std::optional {id} : std::nullopt;
}
}
struct gate_t { bool quarantined = false; bool is_quarantined() const { return quarantined; } } native_amf_lifecycle_gate;
'''
production = '\n'.join([
    definition('struct probe_cache_key_t') + ';',
    definition('struct probe_adapter_identity_t') + ';',
    definition('struct probe_target_t') + ';',
    'namespace video {' + definition('struct advertised_encoder_capabilities_t', video_header) + ';}',
    'using video::advertised_encoder_capabilities_t;',
    definition('struct EncoderProbeCacheState') + ';',
    definition('EncoderProbeCacheState &encoder_probe_cache_state()'),
    'static auto &state = encoder_probe_cache_state();',
    definition('platf::adapter_id_t adapter_id_from_luid'),
    definition('std::string adapter_cache_identity'),
    definition('std::string luid_cache_identity'),
    definition('probe_target_t resolve_probe_target('),
    definition('probe_cache_key_t build_probe_cache_key('),
])
http_discovery = r'''
#define BOOST_LOG(level) std::clog
namespace video {
using encoder_probe_adapter_hint_lease_t = std::uint64_t;
''' + '\n'.join([
    definition('encoder_probe_adapter_hint_lease_t set_pending_virtual_display_adapter_hint(').replace(
        'bool handoff_pending)', 'bool handoff_pending = false)'),
    (definition('bool capture_adapter_handoff_pending(').replace('> lease)', '> lease = std::nullopt)')
     if 'bool capture_adapter_handoff_pending(' in source else ''),
    definition('bool mark_pending_virtual_display_adapter_hint_ready_for_verification('),
    definition('bool clear_pending_virtual_display_adapter_hint('),
]) + r'''
namespace {
void log_probe_cache_miss(const probe_cache_key_t &) {}
static int probes;
static std::string probed_output;
static bool fail_probe, amd_without_hevc;
static std::optional<platf::adapter_id_t> probed_adapter;
static std::atomic<std::int64_t> last_negative_hdr_advertisement_probe_ns;
''' + definition('void update_probe_cache(', body_after='\n    ) {') + r'''
void cache_capabilities(const probe_cache_key_t &key, std::optional<platf::adapter_id_t> adapter) {
  const auto capabilities = config::video.encoder == "software" ? advertised_encoder_capabilities_t {} :
                            key.adapter_identity == "luid=0:93224" ?
                            advertised_encoder_capabilities_t {3, 3, 2, {true}} :
                            advertised_encoder_capabilities_t {amd_without_hevc ? 1 : 2, 0, 0, {}};
''' + ('  update_probe_cache(key, true, false, false, false, false, false, capabilities, adapter);'
       if 'state.verified_adapter' in source else
       '  update_probe_cache(key, true, false, false, false, false, false, capabilities);') + r'''
}
}
std::optional<int> probe_encoders_impl(safe::signal_t *shutdown, const probe_target_t *materialized = nullptr) {
  if (shutdown && shutdown->peek()) return std::nullopt;
  ++probes;
  const auto target = materialized ? *materialized : resolve_probe_target();
  probed_output = target.display_name;
  probed_adapter = target.required_adapter;
  if (fail_probe || (config::video.encoder == "amdvce_ffmpeg" &&
                     probed_adapter != platf::adapter_id_t {0, 106247})) return -1;
  cache_capabilities(build_probe_cache_key(&target), target.required_adapter);
  return 0;
}
int probe_encoders() { return probe_encoders_impl(nullptr).value_or(-1); }
''' + definition('int probe_encoders_on_adapter(') + r'''
advertised_encoder_capabilities_t advertised_encoder_capabilities(bool, bool *, std::string *);
advertised_encoder_capabilities_t advertised_encoder_capabilities(bool, bool * = nullptr);
''' + '\n'.join([
    definition('struct encoder_probe_status_t') + ';',
    definition('encoder_probe_status_t encoder_probe_status_for_key('),
    definition('bool has_successful_encoder_probe()'),
    *[definition(marker) for marker in (
        'advertised_encoder_capabilities_t advertised_capabilities_for_status(',
        'advertised_encoder_capabilities_t cached_encoder_capabilities(',
    ) if marker in source],
    definition('advertised_encoder_capabilities_t advertised_encoder_capabilities('
               '\n    const bool probe_before_negative,\n    bool *probe_complete\n'),
    definition('advertised_encoder_capabilities_t advertised_encoder_capabilities('
               '\n    const bool probe_before_negative,\n    bool *probe_complete,'),
]) + r'''
}
namespace VDISPLAY {
struct ensure_display_result {
  bool owns_temporary_probe_request() const { return true; }
  bool ready_for_capture() const { return false; }
};
static int ensures = 0, cleanups = 0;
static std::optional<platf::adapter_id_t> ensured_adapter;
ensure_display_result ensure_display(const std::optional<LUID> &required = std::nullopt) {
  ++ensures;
  ensured_adapter = required ? std::optional {adapter_id_from_luid(*required)} : std::nullopt;
  return {};
}
void cleanup_ensure_display(const ensure_display_result &) { ++cleanups; }
namespace policy {
bool should_ensure_probe_display(bool virtual_display) { return !virtual_display; }
}
}
struct http_encoder_capabilities_t {
  video::advertised_encoder_capabilities_t advertised;
  bool probe_complete = false;
};
void log_http_encoder_capabilities(const video::advertised_encoder_capabilities_t &,
                                   bool, std::string_view, std::string_view) {}
static bool stream_active = false;
static bool webrtc_capture_active = false;
namespace rtsp_stream {
bool has_pending_launch_or_startup(bool) { return false; }
int session_count_no_cleanup() { return stream_active ? 1 : 0; }
}
namespace stream::session {
std::atomic_uint running_sessions, teardown_sessions, cleanup_reservations;
}
namespace webrtc_stream {
bool has_active_or_pending_sessions() { return false; }
bool has_capture_active() { return webrtc_capture_active; }
bool has_teardown_in_progress() { return false; }
}
namespace platf::virtual_display_cleanup {
static bool restoring = false;
bool in_progress() { return restoring; }
}
std::mutex &stream_lifecycle_mutex() {
  static std::mutex mutex;
  return mutex;
}
''' + '\n'.join([
    next(line for line in nvhttp.splitlines()
         if line.startswith('    bool has_active_or_stopping_stream_session(') and line.endswith(';')),
    definition('bool has_stream_session_activity(', nvhttp),
    definition('bool has_active_or_stopping_stream_session(',
               nvhttp[nvhttp.rindex('    bool has_active_or_stopping_stream_session('):]),
    definition('http_encoder_capabilities_t advertised_encoder_capabilities_for_http(', nvhttp),
    definition('struct web_stream_capabilities_t', (root / 'src/nvhttp.h').read_text()) + ';',
    definition('web_stream_capabilities_t get_web_stream_capabilities(', nvhttp),
])
power_service = r'''
namespace nvhttp::power_action {
std::string new_token() { return std::string(64, 'a'); }
''' + '\n'.join(definition(marker, power) for marker in (
    'bool valid_token(', 'bool activity_t::busy()', 'service_t::service_t(',
    'response_t service_t::capabilities(', 'result_e service_t::sleep(',
)) + '}\n'

start_capture = definition('std::optional<std::string> start_webrtc_capture(', webrtc)
prepare_display = definition('void prepare_virtual_display_for_webrtc_session(', webrtc)
prepare_begin = start_capture.index('        prepare_virtual_display_for_webrtc_session(')
prepare_call = start_capture[prepare_begin:start_capture.index('        );', prepare_begin) + len('        );\n')]
hint_guard = ''
if 'auto pending_adapter_hint_guard' in start_capture:
    begin = start_capture.rindex('#ifdef _WIN32\n', 0, start_capture.index('auto pending_adapter_hint_guard')) + len('#ifdef _WIN32\n')
    hint_guard = start_capture[begin:start_capture.index('#endif', begin)]
probe_start = min(start_capture.index(marker) for marker in (
    '        const bool automatic_adapter =',
    '        const auto select_capture_adapter', '        if (preferred_virtual_adapter)',
    '        if (!video::has_successful_encoder_probe())',
) if marker in start_capture)
probe = start_capture[probe_start:start_capture.index('#else', probe_start)]
deadline_start = start_capture.find('        const auto display_startup_deadline')
display_deadline = (start_capture[deadline_start:start_capture.index(';', deadline_start) + 1]
                    if deadline_start >= 0 else '')
fake_clock = lambda code: code.replace('std::chrono::steady_clock::now()', 'mail::adapter_clock')
validation = definition('if (const auto capability_error = validate_requested_video_capabilities(options))', start_capture)
if 'const auto validate_selected_adapter' in probe:
    validation = 'if (rtsp_active) { ' + validation + ' }'
adapter_assignment = '\n'.join(line for line in start_capture.splitlines()
                               if 'video_config.required_capture_adapter' in line or 'video_config.capture_adapter_hint_lease' in line
                               or 'video_config.deferred_virtual_capture' in line)
worker_start = start_capture.index('webrtc_capture.video_thread = std::thread(') + len('webrtc_capture.video_thread = std::thread(')
worker = start_capture[worker_start:start_capture.index('\n        });', worker_start) + len('\n        }')]
transfer = next((line for line in start_capture.splitlines() if 'pending_adapter_hint_guard.disable();' in line), '')
select_adapter = next((definition(marker, webrtc) for marker in (
    'platf::adapter_resolution_t select_virtual_capture_adapter(', 'LUID select_virtual_capture_adapter(',
) if marker in webrtc), '')
confirm_adapter = (definition('static bool capture_adapter_matches_pnp_id(', source) + '\n' +
                   definition('void confirm_capture_adapter(', source).replace('const config_t &', 'const capture_config_t &'))

web_startup = r'''
struct SessionOptions { std::optional<std::string> codec; std::optional<bool> hdr; };
namespace config {
using runtime_output_override_lease_t = int;
struct runtime_output_recovery_t { int lease; std::string device_id; };
inline int publication_lease = 1;
inline std::optional<runtime_output_recovery_t> runtime_output_publication() {
  if (auto output = runtime_output_name_override()) return runtime_output_recovery_t {publication_lease, *output};
  return std::nullopt;
}
std::shared_mutex g_output_override_mutex;
std::optional<std::string> g_deferred_virtual_output_name_override;
runtime_output_override_lease_t g_deferred_virtual_output_override_lease;
''' + (definition('bool runtime_output_override_is_deferred(', config_source)
       if 'bool runtime_output_override_is_deferred(' in config_source else '') + r'''
}
namespace remote_session {
enum class role_e { game, input, monitor };
enum class control_e { input, monitor };
}
namespace rtsp_stream {
struct launch_session_t {
  remote_session::role_e role = remote_session::role_e::game;
  bool input_h264_only = false;
  bool virtual_display = false, virtual_display_failed = false;
  std::string virtual_display_device_id, unique_id;
  std::optional<int> virtual_display_ready_since;
  std::optional<bool> virtual_display_hdr_enabled;
};
struct {
  bool session_raise(std::shared_ptr<launch_session_t>) { return true; }
} server;
''' + definition('bool launch_session_raise(', rtsp) + r'''
}
namespace VDISPLAY {
std::optional<std::string> resolveActiveVirtualDisplayDeviceIdForStableId(
    const std::string &, const std::string &, const std::string &, bool) { return {}; }
namespace policy { bool allow_generic_resume_fallback() { return false; } }
}
static bool create_virtual_display;
static bool defer_virtual_display;
#include <bitset>
static std::function<void()> video_worker;
namespace video {
int active_hevc_mode = 1, active_pyrowave_mode = 1;
int active_av1_mode = 1;
bool last_encoder_probe_supported_ref_frames_invalidation = false;
struct config_t;
struct encoder_t {
  using codec_flags_t = std::bitset<5>;
  codec_flags_t bits {31};
  const encoder_t &codec_from_config(const config_t &) const { return *this; }
  codec_flags_t capability_flags() const { return bits; }
};
static encoder_t verified_encoder, amdvce_experimental, amdvce_ffmpeg;
static std::atomic<encoder_t *> chosen_encoder {&verified_encoder};
static std::mutex encoder_probe_mutex;
struct config_t {
  int videoFormat = 0, dynamicRange = 0, chromaSamplingType = 0;
  int framerate = 60;
  std::optional<platf::adapter_id_t> required_capture_adapter {};
  const encoder_t *private_capture_encoder = nullptr;
  std::shared_ptr<const platf::adapter_id_t> private_renderer {};
  unsigned long private_codec_flags = 0, private_legacy_amf_flags = 0;
};
''' + definition('encoder_t::codec_flags_t session_codec_flags(', source) + r'''
static std::atomic_bool native_amf_probe_retry_allowed {false};
''' + definition('const encoder_t &capture_consumer_encoder(', source) + r'''
static bool replacement_supported;
static bool validate_recovered_input(const config_t &candidate, const encoder_t &) {
  return replacement_supported && candidate.required_capture_adapter &&
         candidate.required_capture_adapter->low_part >= 123458;
}
''' + (definition('bool bind_verified_input_encoder(', source) if 'bool bind_verified_input_encoder(' in source else
       definition('bool bind_verified_input_yuv444(', source)) + r'''
struct capture_config_t {
  std::optional<platf::adapter_id_t> required_capture_adapter;
  std::string required_capture_adapter_pnp_id;
  std::optional<encoder_probe_adapter_hint_lease_t> capture_adapter_hint_lease;
  bool deferred_virtual_capture = false;
};
}
namespace platf {
struct display_t {
  std::optional<adapter_id_t> adapter;
  std::string verified_capture_adapter_pnp_id {};
  auto capture_adapter_id() const { return adapter; }
};
}
namespace video {
struct synthetic_vram_display_t : platf::display_t {
  int client_frame_rate = 0;
  synthetic_vram_display_t(const config_t &, std::optional<platf::adapter_id_t> required_adapter)
      : platf::display_t {required_adapter} {}
  bool valid() const { return true; }
};
''' + definition('std::shared_ptr<platf::display_t> make_black_display(', source) + '\n' + confirm_adapter + r'''
static std::optional<platf::adapter_id_t> capture_adapter;
static std::string capture_pnp_id;
static std::function<void(const capture_config_t &)> on_capture;
void capture(int, const capture_config_t &config, void *) {
  capture_adapter = config.required_capture_adapter;
  capture_pnp_id = config.required_capture_adapter_pnp_id;
  if (on_capture) on_capture(config);
}
}
''' + fake_clock(select_adapter) + '\n' + prepare_display[:prepare_display.index(') {') + 3] + r'''
  (void) allow_display_changes;
  (void) output_override_lease;
  struct display_result_t {
    std::optional<std::string> device_id;
    std::optional<int> ready_since;
    std::optional<bool> hdr_enabled;
  };
  const auto display_info = create_virtual_display ?
    std::optional {display_result_t {"virtual-output", 0, true}} : std::nullopt;
  const std::string client_label = "fixture";
  const auto publish_output_override = [&](const std::string &name) {
    output_override_lease = 1;
    if (defer_virtual_display) {
      config::g_deferred_virtual_output_name_override = name;
      config::g_deferred_virtual_output_override_lease = *output_override_lease;
    } else {
      config::active_output = name;
    }
  };
''' + prepare_display[prepare_display.index('      if (display_info) {'):
                      prepare_display.index('        VDISPLAY::VirtualDisplayRecoveryParams recovery_params;')] + r'''
  }
}
''' + definition('std::optional<std::string> validate_requested_video_capabilities(', webrtc) + r'''
std::optional<std::string> web_start(const SessionOptions &options, bool rtsp_active) {
  std::lock_guard gate(stream_lifecycle_mutex());
  const auto launch_session = std::make_shared<rtsp_stream::launch_session_t>();
  std::optional<config::runtime_output_override_lease_t> pending_output_override_lease;
  const bool allow_display_changes = !rtsp_active;
''' + hint_guard + '  if (!rtsp_active) {\n' + prepare_call + fake_clock(display_deadline + '\n') + r'''
  mail::adapter_clock += mail::display_apply_elapsed;
''' + fake_clock(probe) + '  }\n' + validation + r'''
  video::capture_config_t video_config;
  const int mail = 0;
''' + adapter_assignment + '\n' + r'''
  webrtc_capture_active = true;
  video_worker = ''' + worker + ';\n' + transfer + r'''
  return std::nullopt;
}
static void finish_video() {
  auto worker = std::exchange(video_worker, {});
  worker();
  webrtc_capture_active = false;
}
'''
main = r'''
static const LUID a {1, 0}, b {2, 0};
static void reset() {
  config::video = {};
  config::active_output.clear();
  defer_virtual_display = false;
  config::g_deferred_virtual_output_name_override.reset();
  platf::configured = {}; platf::mapped = {}; platf::preferred = {};
  platf::output_lookup = {};
  platf::dxgi::wgc.reset();
  platf::dxgi::automatic = platf::dxgi::capture_output_identity_t {"A", {0, 1}};
  platf::dxgi::capture_tests = 0;
  display_device::active = false;
  state.pending_virtual_display_adapter_hint.reset();
  state.pending_virtual_display_adapter_hint_ready_for_verification = false;
  native_amf_lifecycle_gate.quarantined = false;
}
static void check_lookup() {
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

  // Shutdown preserves identities already known without opening a device.
  safe::signal_t shutdown;
  shutdown.raise(true);
  const int recovery_queries = display_device::recovery_queries;
  assert(build_probe_cache_key(nullptr, &shutdown).adapter_identity == "luid=0:2");
  state.pending_virtual_display_adapter_hint = a;
  assert(build_probe_cache_key(nullptr, &shutdown) == hinted);
  state.pending_virtual_display_adapter_hint.reset();

  // Automatic without a known output would normally run a Desktop Duplication
  // test, including when an older cache exists. Shutdown must stay unresolved,
  // even if metadata can suggest a different preferred GPU.
  config::active_output.clear();
  display_device::active = false;
  platf::preferred.luid = a;
  const auto unresolved = build_probe_cache_key(nullptr, &shutdown);
  assert(!unresolved.adapter_identity_resolved && !(unresolved == hinted));
  assert(display_device::recovery_queries == recovery_queries);
  assert(platf::dxgi::capture_tests == 2);
}

static const LUID nvidia {93224, 0}, amd {106247, 0};

static void hybrid_setup(bool virtual_output) {
  using namespace video;
  reset();
  state.valid = false;
  state.cache_key.reset();
  state.attempted_cache_key.reset();
  probed_adapter.reset();
  probed_output.clear();
  probes = VDISPLAY::ensures = VDISPLAY::cleanups = 0;
  fail_probe = stream_active = false;
  webrtc_capture_active = false;
  mail::adapter_waits = 0;
  mail::adapter_clock = {};
  mail::display_apply_elapsed = 0ms;
  mail::on_adapter_wait = {};
  video::capture_adapter.reset();
  video::capture_pnp_id.clear();
  video::on_capture = {};
  stream::session::cleanup_reservations = 0;
  platf::virtual_display_cleanup::restoring = false;
  config::active_output = virtual_output ? "virtual-output" : "panel";
  config::video.virtual_display_mode = config::video_t::virtual_display_mode_e::enabled;
  display_device::active = true;
  platf::mapped.luid = amd;
  platf::preferred.luid = nvidia;
  platf::dxgi::automatic = platf::dxgi::capture_output_identity_t {"panel", adapter_id_from_luid(amd)};
}

static void cache_gpu(const LUID &luid) {
  const auto lease = video::set_pending_virtual_display_adapter_hint(luid);
  video::cache_capabilities(build_probe_cache_key(), adapter_id_from_luid(luid));
  assert(video::clear_pending_virtual_display_adapter_hint(lease));
}

static void check_discovery() {
  using namespace video;
  for (const bool cache_hit : {true, false}) {
    hybrid_setup(true);
    // Deliberately give discovery a different preference from the launch lease.
    platf::preferred.luid = amd;
    if (cache_hit) cache_gpu(nvidia);
    std::unique_lock launch_lock(stream_lifecycle_mutex());
    const auto lease = set_pending_virtual_display_adapter_hint(nvidia);
    assert(mark_pending_virtual_display_adapter_hint_ready_for_verification(lease));
    http_encoder_capabilities_t reply;
    std::thread discovery([&] { reply = advertised_encoder_capabilities_for_http(); });
    discovery.join();

    assert(resolve_probe_target().required_adapter == adapter_id_from_luid(nvidia));
    assert(reply.probe_complete == cache_hit);
    assert(probes == 0 && VDISPLAY::ensures == 0 && VDISPLAY::cleanups == 0);
    assert(clear_pending_virtual_display_adapter_hint(lease));
  }

  hybrid_setup(false);
  cache_gpu(nvidia);
  assert(advertised_encoder_capabilities_for_http().probe_complete);
  assert(probes == 0 && VDISPLAY::ensures == 0 && VDISPLAY::cleanups == 0);
  assert(!state.pending_virtual_display_adapter_hint);
  state.valid = false;
  assert(advertised_encoder_capabilities_for_http().probe_complete);
  assert(probes == 1 && probed_adapter == adapter_id_from_luid(nvidia));
  assert(VDISPLAY::ensures == 1 && VDISPLAY::cleanups == 1);
  assert(VDISPLAY::ensured_adapter == adapter_id_from_luid(nvidia));
  assert(!state.pending_virtual_display_adapter_hint);

  hybrid_setup(false);
  config::active_output.clear();  // Automatic desktop compatibility would enumerate AMD.
  std::unique_lock bandwidth_gate(stream_lifecycle_mutex());
  const auto discover = [] {
    http_encoder_capabilities_t result;
    std::thread worker([&] { result = advertised_encoder_capabilities_for_http(); });
    worker.join();
    return result;
  };
  cache_gpu(nvidia);
  auto reply = discover();
  assert(reply.probe_complete && reply.advertised.hevc_mode == 3 &&
         reply.advertised.av1_mode == 3 && reply.advertised.pyrowave_mode == 2 &&
         "IdleVirtualDuringBandwidthCheck must retain the NVIDIA capabilities");
  config::video.hevc_mode = 2;
  assert(!discover().probe_complete && "Cache lookup must check the encoder configuration");
  config::video.hevc_mode = 0;
  cache_gpu(amd);
  reply = discover();
  assert(!reply.probe_complete && reply.advertised.hevc_mode == 0 &&
         "IdleVirtualDoesNotBorrowPanelCache");
  assert(platf::dxgi::capture_tests == 0);
  assert(probes == 0 && VDISPLAY::ensures == 0 && VDISPLAY::cleanups == 0);
  assert(!state.pending_virtual_display_adapter_hint);

  stream_active = true;
  config::active_output = "panel";
  reply = discover();
  assert(reply.probe_complete && reply.advertised.hevc_mode == 2 &&
         "ActivePanelUsesPanelCache");
  bandwidth_gate.unlock();

  // Shutdown can serve the known virtual GPU, but must never open a capture
  // device to identify Automatic or borrow the panel's cached capabilities.
  hybrid_setup(false);
  config::active_output.clear();
  cache_gpu(nvidia);
  const auto recovery_queries = display_device::recovery_queries;
  mail::process_shutdown_event()->raise(true);
  reply = discover();
  assert(reply.probe_complete && reply.advertised.hevc_mode == 3);
  cache_gpu(amd);
  const auto last_lease = state.next_pending_virtual_display_adapter_hint_lease;
  assert(!discover().probe_complete);
  config::video.virtual_display_mode = config::video_t::virtual_display_mode_e::disabled;
  assert(!discover().probe_complete);
  assert(state.next_pending_virtual_display_adapter_hint_lease == last_lease);
  assert(display_device::recovery_queries == recovery_queries && platf::dxgi::capture_tests == 0);
  assert(probes == 0 && VDISPLAY::ensures == 0 && VDISPLAY::cleanups == 0);
  std::cout << "11 HTTP discovery adapter scenarios passed\n";
}

static void check_cleanup_discovery() {
  using namespace video;
  const auto check_cache = [](const char *name, int hevc, int av1, int pyrowave) {
    const auto last_lease = state.next_pending_virtual_display_adapter_hint_lease;
    http_encoder_capabilities_t result;
    std::thread discovery([&] { result = advertised_encoder_capabilities_for_http(); });
    discovery.join();
    const auto &caps = result.advertised;
    if (result.probe_complete != (hevc != 0) || caps.hevc_mode != hevc ||
        caps.av1_mode != av1 || caps.pyrowave_mode != pyrowave || platf::dxgi::capture_tests != 0 ||
        probes != 0 || VDISPLAY::ensures != 0 || VDISPLAY::cleanups != 0 ||
        state.next_pending_virtual_display_adapter_hint_lease != last_lease) {
      std::cerr << name << ": complete=" << result.probe_complete
                << " modes=" << caps.hevc_mode << '/' << caps.av1_mode << '/' << caps.pyrowave_mode
                << " capture lookups=" << platf::dxgi::capture_tests << '\n';
      std::abort();
    }
  };

  hybrid_setup(false);
  config::active_output.clear();
  cache_gpu(nvidia);
  stream::session::cleanup_reservations = 1;
  check_cache("CancelTailRetainsPreferredCache", 3, 3, 2);
  cache_gpu(amd);
  check_cache("CancelTailRejectsPanelCache", 0, 0, 0);

  stream::session::cleanup_reservations = 0;
  platf::virtual_display_cleanup::restoring = true;
  check_cache("DisplayRestorationRejectsPanelCache", 0, 0, 0);
  cache_gpu(nvidia);
  check_cache("DisplayRestorationRetainsPreferredCache", 3, 3, 2);

  hybrid_setup(false);
  cache_gpu(amd);
  stream_active = true;
  stream::session::cleanup_reservations = 1;
  check_cache("ActivePanelDuringCleanup", 2, 0, 0);

  hybrid_setup(false);
  config::active_output.clear();
  cache_gpu(nvidia);
  std::unique_lock launch_gate(stream_lifecycle_mutex());
  stream::session::cleanup_reservations = 1;
  check_cache("LaunchBeforeHint", 3, 3, 2);

  platf::preferred.luid = amd;
  const auto lease = set_pending_virtual_display_adapter_hint(nvidia);
  assert(mark_pending_virtual_display_adapter_hint_ready_for_verification(lease));
  check_cache("LaunchAfterHint", 3, 3, 2);
  assert(clear_pending_virtual_display_adapter_hint(lease));
  std::cout << "7 discovery cleanup scenarios passed\n";
}

static void check_power() {
  namespace power = nvhttp::power_action;
  for (const bool virtual_display : {false, true}) {
    hybrid_setup(false);
    if (!virtual_display) config::video.virtual_display_mode = config::video_t::virtual_display_mode_e::disabled;
    cache_gpu(virtual_display ? nvidia : amd);
    power::service_t service(stream_lifecycle_mutex());
    const auto now = power::service_t::clock::time_point {};
    int status = 0, suspends = 0;
    const power::hooks_t hooks {
      [] { return power::authority_t {"paired-client", true}; },
      [] { return true; },
      [] { return power::activity_t {}; },
      [&] { ++suspends; return true; },
      [&](const power::response_t &reply) { status = reply.status; return true; },
    };
    const auto permissions = service.capabilities(hooks, now);
    assert(permissions.available);
    std::latch entered(1), release(1);
    lookup_entered = &entered;
    release_lookup = &release;
    http_encoder_capabilities_t reply;
    std::thread discovery([&] { reply = advertised_encoder_capabilities_for_http(); });
    entered.wait();
    const auto result = service.sleep({"POST", permissions.token, true}, hooks, now);
    release.count_down();
    discovery.join();
    lookup_entered = release_lookup = nullptr;
    assert(reply.probe_complete);
    assert(status == 202 && suspends == 1 && result == power::result_e::requested &&
           "A discovery cache hit must allow idle sleep");

    const auto next = service.capabilities(hooks, now);
    assert(next.available);
    std::unique_lock launch_gate(stream_lifecycle_mutex());
    std::thread sleeper([&] { service.sleep({"POST", next.token, true}, hooks, now); });
    sleeper.join();
    assert(status == 409 && suspends == 1 && "A launch must still exclude sleep");
  }
  std::cout << "4 sleep admission scenarios passed\n";
}

static void check_webrtc() {
  using namespace video;
  for (const bool virtual_display : {true, false}) {
    for (const bool cached : {false, true}) {
      hybrid_setup(false);
      create_virtual_display = virtual_display;
      const auto &expected = virtual_display ? nvidia : amd;
      platf::mapped.luid = expected;
      if (cached) cache_gpu(expected);
      const auto error = web_start({"hevc", virtual_display}, false);
      if (error) std::cerr << *error << '\n';
      assert((cached ? probes == 0 : probes == 1 && probed_adapter == adapter_id_from_luid(expected)) &&
             "WebRTC must probe or reuse the selected render adapter");
      assert(!error);
      finish_video();
      assert(!state.pending_virtual_display_adapter_hint);
    }
  }

  hybrid_setup(false);
  create_virtual_display = true;
  cache_gpu(amd);
  assert(!web_start({"hevc", false}, true));  // RTSP supplies the existing capture.
  assert(probes == 0 && !state.pending_virtual_display_adapter_hint);
  finish_video();

  hybrid_setup(false);
  platf::mapped.luid = nvidia;
  fail_probe = true;
  assert(web_start({"hevc", true}, false));
  assert(probed_adapter == adapter_id_from_luid(nvidia) && !state.pending_virtual_display_adapter_hint);

  hybrid_setup(false);
  platf::mapped.luid = nvidia;
  cache_gpu(nvidia);
  assert(web_start({"h264", true}, false));  // Capability validation rejects H.264 HDR.
  assert(probes == 0 && !state.pending_virtual_display_adapter_hint);
  std::cout << "7 WebRTC adapter scenarios passed\n";
}

static void check_handoff() {
  using namespace video;
  for (const bool cached : {false, true}) {
    for (const bool converge : {false, true}) {
      hybrid_setup(false);
      create_virtual_display = true;
      if (cached) cache_gpu(nvidia);
      if (converge) mail::on_adapter_wait = [] { platf::mapped.luid = nvidia; };
      assert(!web_start({"h264", false}, false));
      finish_video();
      const auto expected = adapter_id_from_luid(converge ? nvidia : amd);
      assert((!probes || probed_adapter == expected) && "WebRTCVirtualCaptureAdapterHandoff: probe follows output owner");
      assert(capture_adapter == expected && "WebRTCVirtualCaptureAdapterHandoff: capture requires verified adapter");
      assert(probes == (cached && converge ? 0 : 1));
      assert(mail::adapter_waits == (converge ? 1 : 10));
    }
  }

  hybrid_setup(false);
  config::video.encoder = "amdvce_ffmpeg";
  assert(!web_start({"h264", false}, false));
  finish_video();
  assert(probed_adapter == adapter_id_from_luid(amd) && capture_adapter == probed_adapter);

  hybrid_setup(false);
  config::video.encoder = "amdvce_ffmpeg";
  config::video.adapter_pnp_id = "nvidia-pnp";
  platf::configured.luid = nvidia;
  assert(web_start({"h264", false}, false));
  assert(probed_adapter == adapter_id_from_luid(nvidia) && !state.pending_virtual_display_adapter_hint);

  hybrid_setup(false);
  create_virtual_display = false;
  assert(!web_start({"h264", false}, false));
  finish_video();
  assert(probed_adapter == adapter_id_from_luid(amd) && !capture_adapter && mail::adapter_waits == 0);

  for (const std::string_view mode : {"handoff", "delayed-wgc", "delayed", "steady", "configured", "shutdown"}) {
    hybrid_setup(false);
    create_virtual_display = true;
    if (mode != "delayed") platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {nvidia, "virtual-output"};
    cache_gpu(nvidia);
    const bool automatic = mode != "configured";
    if (!automatic) {
      config::video.adapter_pnp_id = "amd-pnp";
      platf::configured.luid = amd;
    }
    int lookups = 0;
    const int move_after = mode == "delayed-wgc" ? 12 : mode == "delayed" ? 14 : 11;
    const bool moves = mode == "handoff" || mode == "delayed-wgc" || mode == "delayed";
    platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
      assert(output == "virtual-output");
      return {++lookups > move_after && moves ? nvidia : amd};
    };
    if (mode == "shutdown") mail::on_adapter_wait = [] {
      if (mail::adapter_waits > 10) mail::process_shutdown_event()->raise(true);
    };
    const auto error = web_start({"av1", false}, false);
    if (error.has_value() == moves) std::cerr << "AV1 handoff scenario: " << mode << '\n';
    assert(error.has_value() != moves && "AV1 must follow a confirmed handoff and reject a stale WGC identity");
    constexpr auto startup_waits = display_helper_integration::kStreamStartApplyVerificationTimeout / 50ms;
    const int expected_waits = !automatic ? 0 : mode == "delayed" || mode == "shutdown" ? 11 :
                               mode == "steady" ? startup_waits : 10;
    // A confirmed handoff before the first probe uses the verified NVIDIA cache.
    assert(mail::adapter_waits == expected_waits);
    assert(probes == (mode == "handoff" || mode == "delayed-wgc" ? 0 : mode == "delayed" ? 2 : 1));
    if (mode == "shutdown") {
      assert(lookups > 12 && !video_worker && !state.pending_virtual_display_adapter_hint);
      mail::process_shutdown_event()->reset();
    }
    if (!error) {
      finish_video();
      assert(video::capture_adapter == adapter_id_from_luid(nvidia));
    }
  }
  for (bool warm : {false, true}) {
    hybrid_setup(false);
    create_virtual_display = true;
    if (warm) cache_gpu(nvidia);
    int observations = 0;
    platf::output_lookup = [&](const std::string &) -> platf::resolution_t {
      return {++observations <= 11 ? amd : nvidia};
    };
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(capture_adapter == adapter_id_from_luid(nvidia) && probes == (warm ? 0 : 1));
  }
  std::cout << "15 virtual capture handoff scenarios passed\n";
}

static void check_late_av1() {
  using namespace video;
  for (const bool ready : {true, false}) {
    hybrid_setup(false);
    create_virtual_display = true;
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {nvidia, "virtual-output"};
    cache_gpu(nvidia);
    platf::output_lookup = [ready](const std::string &) -> platf::resolution_t {
      return {ready || mail::adapter_waits >= 14 ? nvidia : amd};
    };
    assert(!web_start({"av1", false}, false) && "The late, freshly observed NVIDIA owner supports AV1");
    finish_video();
    assert(capture_adapter == adapter_id_from_luid(nvidia));
    assert(mail::adapter_waits == (ready ? 0 : 14) && probes == (ready ? 0 : 2));
  }
}

static void check_materialized_owner() {
  using namespace video;
  for (const bool warm : {false, true}) {
    for (const int last_amd : {10, 11, 12}) for (int outage : {0, 1, 2, 3, 200}) {
      display_device::name_queries = 0;
      display_device::inconclusive_name = outage;
      display_device::missing_snapshots = outage > 2 ? outage : 0;
      hybrid_setup(false);
      create_virtual_display = true;
      if (warm) cache_gpu(nvidia);
      int observations = 0;
      platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
        assert(output == "virtual-output");
        return ++observations <= last_amd ? platf::resolution_t {amd, 0, "amd-pnp"} :
                                           platf::resolution_t {nvidia, 0, "nvidia-pnp"};
      };
      assert(!web_start({"h264", false}, false));
      finish_video();
      assert(capture_adapter == adapter_id_from_luid(nvidia) && capture_pnp_id == "nvidia-pnp");
      assert(probes == (warm ? 0 : 1) && (warm || probed_adapter == capture_adapter));
      if (!warm && last_amd == 12) assert(probed_output == "virtual-output");
    }
  }
}

static void check_superseded_mapping() {
  display_device::missing_snapshots = 0;
  using namespace video;
  hybrid_setup(false);
  create_virtual_display = true;
  int observations = 0;
  platf::output_lookup = [&](const std::string &) -> platf::resolution_t {
    if (++observations == 13) {
      ++config::publication_lease;
      return {nvidia};
    }
    return {amd};
  };
  assert(web_start({"h264", false}, false));
  assert(!video_worker && !probes && !state.pending_virtual_display_adapter_hint);
  config::publication_lease = 1;
}

static void check_disabled_request() {
  using namespace video;
  for (const bool av1 : {false, true}) {
    hybrid_setup(false);
    create_virtual_display = true;
    platf::mapped.luid = nvidia;
    config::video.encoder = "software";
    cache_gpu(nvidia);
    assert(web_start({av1 ? "av1" : "hevc", false}, false) && !video_worker && !mail::adapter_waits && !probes);
    assert(!web_start({"h264", false}, false));
    finish_video();
    config::video.encoder.clear();
    (av1 ? config::video.av1_mode : config::video.hevc_mode) = 1;
    cache_gpu(nvidia);
    (av1 ? state.advertised_capabilities.av1_mode : state.advertised_capabilities.hevc_mode) = 1;
    const auto error = web_start({av1 ? "av1" : "hevc", false}, false);
    assert(error && !video_worker && mail::adapter_waits == 0 && probes == 0);
    (av1 ? config::video.av1_mode : config::video.hevc_mode) = 2;
    cache_gpu(nvidia);
    (av1 ? state.advertised_capabilities.av1_mode : state.advertised_capabilities.hevc_mode) = 2;
    assert(web_start({av1 ? "av1" : "hevc", true}, false) && !video_worker && !mail::adapter_waits && !probes);
    assert(!web_start({av1 ? "av1" : "hevc", false}, false));
    finish_video();
  }
}

static void check_initial_owner_budget(bool boundary) {
  using namespace video;
  constexpr auto budget = display_helper_integration::kStreamStartApplyVerificationTimeout;
  for (const auto remaining : {0ms, 75ms, 675ms}) {
    if (boundary ? remaining == 675ms : remaining != 675ms) continue;
    hybrid_setup(false);
    create_virtual_display = true;
    mail::display_apply_elapsed = budget - remaining;
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(mail::adapter_waits == (remaining == 0ms ? 0 : remaining == 75ms ? 2 : 10));
    assert(mail::adapter_clock.time_since_epoch() == budget - remaining + std::min(remaining, 500ms));
    assert(capture_adapter == adapter_id_from_luid(amd) && probes == 1);
  }
  if (!boundary) {
    hybrid_setup(false);
    create_virtual_display = true;
    platf::mapped.luid = nvidia;
    cache_gpu(nvidia);
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(mail::adapter_waits == 0 && probes == 0 && capture_adapter == adapter_id_from_luid(nvidia));
  }
}

static void check_owner_at_deadline() {
  using namespace video;
  for (bool warm : {false, true}) for (int misses : {1, 2}) {
    hybrid_setup(false);
    create_virtual_display = true;
    config::video.encoder = "amdvce_ffmpeg";
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {amd, "virtual-output"};
    mail::display_apply_elapsed = display_helper_integration::kStreamStartApplyVerificationTimeout;
    if (warm) cache_gpu(amd);
    int reads = 0;
    platf::output_lookup = [&](const std::string &) -> platf::resolution_t {
      if (++reads <= misses) return {};
      return {amd};
    };
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(capture_adapter == adapter_id_from_luid(amd) && probes == (warm ? 0 : 1));
    assert(mail::adapter_waits == 0);
  }
  for (bool warm : {false, true}) for (auto remaining : {0ms, 75ms, 500ms, 525ms, 550ms, 551ms}) {
    hybrid_setup(false);
    create_virtual_display = true;
    const bool explicit_amf = remaining >= 500ms;
    mail::display_apply_elapsed = display_helper_integration::kStreamStartApplyVerificationTimeout - remaining;
    if (explicit_amf) {
      config::video.encoder = "amdvce_ffmpeg";
      platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {amd, "virtual-output"};
    }
    const auto expected = explicit_amf ? amd : nvidia;
    if (warm) cache_gpu(expected);
    int reads = 0;
    platf::output_lookup = [&](const std::string &) -> platf::resolution_t {
      ++reads;
      if (remaining == 500ms && reads == 11) return {};
      if (remaining == 551ms && reads == 13) return {};
      if ((remaining == 525ms || remaining == 550ms) && reads >= 11 && reads <= 13) return {};
      return {explicit_amf || reads <= (remaining == 0ms ? 1 : 3) ? amd : nvidia};
    };
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(capture_adapter == adapter_id_from_luid(expected) && probes == (warm ? 0 : 1));
    assert(mail::adapter_clock.time_since_epoch() <= display_helper_integration::kStreamStartApplyVerificationTimeout);
  }
}

static void check_amf_at_deadline(std::string_view scenario) {
  using namespace video;
  constexpr auto budget = display_helper_integration::kStreamStartApplyVerificationTimeout;
  for (bool warm : {false, true}) for (auto remaining : {0ms, 25ms}) {
    hybrid_setup(false);
    create_virtual_display = true;
    config::video.encoder = "amdvce_ffmpeg";
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {amd, "virtual-output"};
    mail::display_apply_elapsed = budget - remaining;
    const bool stable_amd = scenario == "control";
    const bool rejects = scenario == "stable-nvidia" || scenario == "shutdown" ||
                         scenario == "superseded" || scenario == "configured";
    if (scenario == "configured") {
      config::video.adapter_pnp_id = "nvidia-pnp";
      platf::configured.luid = nvidia;
    }
    if (warm) cache_gpu(amd);
    int reads = 0;
    platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
      assert(output == "virtual-output");
      ++reads;
      if (stable_amd) return {amd};
      if (scenario == "stable-nvidia" || scenario == "shutdown" || scenario == "configured" ||
          reads <= (remaining == 0ms ? 1 : 2)) return {nvidia};
      if (scenario == "superseded") ++config::publication_lease;
      return {amd};
    };
    if (scenario == "shutdown") {
      if (remaining == 0ms) mail::process_shutdown_event()->raise(true);
      mail::on_adapter_wait = [] { mail::process_shutdown_event()->raise(true); };
    }
    const auto error = web_start({"h264", false}, false);
    assert(error.has_value() == rejects && "Confirm a compatible owner at the deadline before rejecting AMF");
    if (!error) {
      finish_video();
      assert(capture_adapter == adapter_id_from_luid(amd));
      assert(probes == (stable_amd ? 0 : 1) + (warm ? 0 : 1));
      if (!stable_amd && !warm) assert(probed_output == "virtual-output");
    } else {
      assert(!video_worker && !state.pending_virtual_display_adapter_hint && probes <= 1);
      if (scenario == "shutdown") assert(reads <= (remaining == 0ms ? 1 : 2));
    }
    assert(mail::adapter_waits <= (remaining == 0ms ? 0 : 1));
    assert(mail::adapter_clock.time_since_epoch() <= budget);
    config::publication_lease = 1;
    mail::process_shutdown_event()->reset();
  }
}

static void check_initial_owner_shutdown() {
  hybrid_setup(false);
  create_virtual_display = true;
  mail::on_adapter_wait = [] { mail::process_shutdown_event()->raise(true); };
  const auto error = web_start({"h264", false}, false);
  assert(error && !video_worker && mail::adapter_waits == 1 &&
         mail::adapter_clock.time_since_epoch() == 50ms);
  mail::process_shutdown_event()->reset();
}

static void check_initial_owner_publication() {
  for (const bool warm : {false, true}) for (const bool superseded : {false, true}) {
    hybrid_setup(false);
    create_virtual_display = true;
    if (warm) cache_gpu(amd);
    mail::on_adapter_wait = [superseded] {
      if (superseded) ++config::publication_lease;
    };
    platf::output_lookup = [](const std::string &) -> platf::resolution_t {
      return {mail::adapter_waits ? nvidia : amd};
    };
    const auto error = web_start({"av1", false}, false);
    if (superseded) {
      assert(error && !video_worker && "A new publication cannot inherit the selected renderer");
    } else {
      assert(!error && video_worker);
      finish_video();
      assert(video::capture_adapter == adapter_id_from_luid(nvidia));
    }
    assert(mail::adapter_waits == 1);
    config::publication_lease = 1;
  }
}

static void check_preferred_codec_owner(std::string_view scenario) {
  using namespace video;
  for (const auto &request : {SessionOptions {"av1", false}, SessionOptions {"hevc", false}, SessionOptions {"hevc", true}}) {
    for (const bool warm : {false, true}) {
      for (const int delay : {0, 1, 14, 200}) {
        if (scenario == "control" && delay != 0) continue;
        if (scenario == "handoff" && (delay == 0 || delay == 200)) continue;
        if (scenario == "boundary" && delay != 200) continue;
        hybrid_setup(false);
        create_virtual_display = true;
        amd_without_hevc = *request.codec == "hevc" && !request.hdr.value_or(false);
        platf::preferred.luid = delay == 0 ? nvidia : amd;
        platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {nvidia, "virtual-output"};
        if (warm) cache_gpu(nvidia);
        platf::output_lookup = [delay](const std::string &) -> platf::resolution_t {
          return {mail::adapter_waits >= delay ? nvidia : amd};
        };
        const auto error = web_start(request, false);
        if (delay < 200) {
          assert(!error && "An incompatible preferred GPU must not stop owner confirmation");
          finish_video();
          assert(capture_adapter == adapter_id_from_luid(nvidia) && mail::adapter_waits == delay);
          assert(delay || probes == (warm ? 0 : 1));
        } else {
          assert(error && !video_worker && !state.pending_virtual_display_adapter_hint && probes == 1);
          assert(mail::adapter_clock.time_since_epoch() == display_helper_integration::kStreamStartApplyVerificationTimeout);
        }
      }
    }
  }
}

static void check_fractional_codec_deadline() {
  using namespace video;
  constexpr auto budget = display_helper_integration::kStreamStartApplyVerificationTimeout;
  for (const auto &request : {SessionOptions {"av1", false}, SessionOptions {"hevc", false}, SessionOptions {"hevc", true}}) {
    for (const int delay : {0, 1, 12, 13, 14, 31}) for (bool warm : {false, true}) {
      hybrid_setup(false);
      create_virtual_display = true;
      platf::preferred.luid = amd;
      amd_without_hevc = *request.codec == "hevc" && !request.hdr.value_or(false);
      platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {nvidia, "virtual-output"};
      if (warm) cache_gpu(amd);
      mail::display_apply_elapsed = budget - delay * 50ms - 1ms;
      int reads = 0;
      platf::output_lookup = [&](const std::string &) -> platf::resolution_t {
        if (++reads == 1) {
          mail::adapter_clock += 500us;
          return {amd};
        }
        return {mail::adapter_waits >= delay ? nvidia : amd};
      };
      assert(!web_start(request, false) && "A positive fraction allows one owner observation without another wait");
      finish_video();
      assert(capture_adapter == adapter_id_from_luid(nvidia) && mail::adapter_waits == delay);
      assert(mail::adapter_clock.time_since_epoch() == budget - 500us);
    }
  }
}

static void check_fractional_owner_safety(bool explicit_amf) {
  using namespace video;
  using namespace std::chrono_literals;
  constexpr auto budget = display_helper_integration::kStreamStartApplyVerificationTimeout;
  for (const auto scenario : {"stable"sv, "superseded"sv, "shutdown"sv}) for (bool warm : {false, true}) {
    hybrid_setup(false);
    create_virtual_display = true;
    mail::display_apply_elapsed = budget - 1ms;
    const auto initial = explicit_amf ? nvidia : amd;
    const auto replacement = explicit_amf ? amd : nvidia;
    platf::preferred.luid = initial;
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {replacement, "virtual-output"};
    if (explicit_amf) config::video.encoder = "amdvce_ffmpeg";
    if (warm) cache_gpu(explicit_amf ? replacement : initial);
    int reads = 0;
    platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
      assert(output == "virtual-output");
      if (++reads == 1) {
        mail::adapter_clock += 500us;
        return {initial};
      }
      if (scenario == "superseded") ++config::publication_lease;
      if (scenario == "shutdown") mail::process_shutdown_event()->raise(true);
      return {replacement};
    };
    const auto error = web_start({explicit_amf ? "h264" : "av1", false}, false);
    if (scenario == "stable") {
      assert(!error && video_worker);
      finish_video();
      assert(capture_adapter == adapter_id_from_luid(replacement));
    } else {
      assert(error && !video_worker && "A final owner lookup must not commit a cancelled or superseded publication");
    }
    assert(reads >= 2 && mail::adapter_waits == 0 &&
           mail::adapter_clock.time_since_epoch() == budget - 500us);
    config::publication_lease = 1;
    mail::process_shutdown_event()->reset();
  }
}

static void check_positive_time_owner_safety(bool explicit_amf) {
  using namespace video;
  constexpr auto budget = display_helper_integration::kStreamStartApplyVerificationTimeout;
  for (const auto scenario : {"stable"sv, "superseded"sv, "shutdown"sv}) for (bool warm : {false, true}) {
    hybrid_setup(false);
    create_virtual_display = true;
    mail::display_apply_elapsed = budget - 2ms;
    const auto initial = explicit_amf ? nvidia : amd;
    const auto replacement = explicit_amf ? amd : nvidia;
    platf::preferred.luid = initial;
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {replacement, "virtual-output"};
    if (explicit_amf) config::video.encoder = "amdvce_ffmpeg";
    if (warm) cache_gpu(explicit_amf ? replacement : initial);
    int reads = 0;
    platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
      assert(output == "virtual-output");
      if (++reads == 1) {
        mail::adapter_clock += 500us;
        return {initial};
      }
      if (scenario == "superseded") ++config::publication_lease;
      if (scenario == "shutdown") mail::process_shutdown_event()->raise(true);
      return {replacement};
    };
    const auto error = web_start({explicit_amf ? "h264" : "av1", false}, false);
    if (scenario == "stable") {
      assert(!error && video_worker);
      finish_video();
      assert(capture_adapter == adapter_id_from_luid(replacement));
    } else {
      assert(error && !video_worker && "A positive-time lookup must keep the original publication and shutdown guard");
    }
    assert(reads >= 2 && mail::adapter_waits == 0 &&
           mail::adapter_clock.time_since_epoch() == budget - 1500us);
    config::publication_lease = 1;
    mail::process_shutdown_event()->reset();
  }
}

static void check_startup_codec_deadline(const SessionOptions &request, int handoff_wait, std::string_view scenario) {
  for (const auto mode : {"preferred"sv, "handoff"sv, "expired"sv, "spent"sv, "shutdown"sv}) {
    if (scenario == "ready" && mode != "preferred") continue;
    if (scenario == "boundary" && (mode == "handoff" || mode == "preferred")) continue;
    hybrid_setup(false);
    create_virtual_display = true;
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {nvidia, "virtual-output"};
    cache_gpu(nvidia);
    const bool admits = mode == "preferred" || mode == "handoff";
    if (mode == "spent") {
      mail::display_apply_elapsed = display_helper_integration::kStreamStartApplyVerificationTimeout - 675ms;
    }
    platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
      assert(output == "virtual-output");
      const bool moves = (mode == "handoff" || mode == "spent") && mail::adapter_waits >= handoff_wait;
      return {mode == "preferred" || moves ? nvidia : amd};
    };
    if (mode == "shutdown") mail::on_adapter_wait = [] {
      if (mail::adapter_waits == 12) mail::process_shutdown_event()->raise(true);
    };
    const auto error = web_start(request, false);
    assert(error.has_value() != admits && "Admission requires observing a compatible owner within the startup deadline");
    if (admits) {
      finish_video();
      assert(video::capture_adapter == adapter_id_from_luid(nvidia));
      assert(mail::adapter_waits == (mode == "preferred" ? 0 : handoff_wait));
      assert(video::probes == (mode == "preferred" ? 0 : 2));
    } else {
      assert(!video_worker && !state.pending_virtual_display_adapter_hint && video::probes == 1);
      constexpr auto startup_waits = display_helper_integration::kStreamStartApplyVerificationTimeout / 50ms;
      assert(mail::adapter_waits == (mode == "shutdown" ? 12 : mode == "spent" ? 14 : startup_waits));
      if (mode == "spent") {
        assert(mail::adapter_clock.time_since_epoch() == display_helper_integration::kStreamStartApplyVerificationTimeout);
      }
    }
    mail::process_shutdown_event()->reset();
  }
}

static void check_amf_final_lookup() {
  using namespace video;
  for (const auto &confirmed_owner : {amd, nvidia}) {
    for (const int misses : {1, 2, 3, 5}) {
      hybrid_setup(false);
      create_virtual_display = true;
      config::video.encoder = "amdvce_ffmpeg";
      int lookups = 0;
      platf::output_lookup = [&](const std::string &output) -> platf::resolution_t {
        assert(output == "virtual-output");
        ++lookups;
        if (lookups >= 11 && lookups < 11 + misses) return {};
        return {lookups < 11 ? amd : confirmed_owner};
      };
      const bool on_amd = platf::adapter_luid_equal(confirmed_owner, amd);
      const auto error = web_start({"h264", false}, false);
      assert(error.has_value() != on_amd && "AMF startup must use the confirmed output owner after a final miss");
      // The probe can also inspect the output. Require a fresh owner
      // within the bounded wait, independent of the probe's lookup count.
      assert(probed_adapter == adapter_id_from_luid(confirmed_owner) && lookups >= 11 + misses);
      constexpr auto startup_waits = display_helper_integration::kStreamStartApplyVerificationTimeout / 50ms;
      assert(on_amd ? mail::adapter_waits >= 10 && mail::adapter_waits <= 10 + std::max(0, misses - 2) :
                      mail::adapter_waits == startup_waits);
      if (!error) finish_video();
      assert(!state.pending_virtual_display_adapter_hint);
    }
  }
  hybrid_setup(false);
  config::video.encoder = "amdvce_ffmpeg";
  config::video.adapter_pnp_id = "amd-pnp";
  platf::configured.luid = amd;
  assert(!web_start({"h264", false}, false));
  finish_video();
  assert(capture_pnp_id == "amd-pnp");
  hybrid_setup(false);
  create_virtual_display = true;
  config::video.encoder = "amdvce_ffmpeg";
  platf::preferred.luid = amd;
  platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {amd, "virtual-output"};
  platf::output_lookup = [](const std::string &) -> platf::resolution_t {
    return {mail::adapter_waits >= 14 ? amd : nvidia};
  };
  assert(!web_start({"h264", false}, false) && "Allow the explicit H.264 encoder to follow a delayed owner");
  finish_video();
  assert(capture_adapter == adapter_id_from_luid(amd) && mail::adapter_waits == 14);
  for (int delay : {1, 14}) {
    hybrid_setup(false);
    create_virtual_display = true;
    config::video.encoder = "amdvce_ffmpeg";
    platf::dxgi::wgc = platf::dxgi::wgc_adapter_identity_t {amd, "virtual-output"};
    platf::output_lookup = [delay](const std::string &) -> platf::resolution_t {
      return {mail::adapter_waits >= delay ? amd : nvidia};
    };
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(capture_adapter == adapter_id_from_luid(amd) && mail::adapter_waits == delay);
  }
  std::cout << "12 AMF adapter scenarios passed\n";
}

static void check_active_capabilities() {
  for (const bool software : {false, true}) {
    for (const bool cached : {false, true}) {
      hybrid_setup(false);
      create_virtual_display = true;
      if (software) config::video.encoder = "software";
      platf::mapped.luid = software ? amd : nvidia;
      if (cached) cache_gpu(nvidia);
      assert(!web_start({"h264", false}, false));
      // Model stale DXGI metadata for a verified NVIDIA capture and an AMD
      // output that never migrated for software capture. WGC has published neither.
      platf::mapped.luid = amd;
      const auto before = video::probes;
      const auto caps = get_web_stream_capabilities();
      assert(caps.h264 && caps.hevc == !software && "WebRTCActiveVirtualCapabilitiesBeforeOwnerConverges");
      config::video.av1_mode = 2;
      assert(!get_web_stream_capabilities().h264 && "Active lookup must use the full encoder key");
      config::video.av1_mode = 0;
      assert(video::probes == before && VDISPLAY::ensures == 0);

      finish_video();
      assert(!state.pending_virtual_display_adapter_hint);
      config::active_output = "panel";
      stream_active = true;
      assert(get_web_stream_capabilities().h264 == software && video::probes == before);
      cache_gpu(amd);
      const auto panel = get_web_stream_capabilities();
      assert(panel.h264 && panel.hevc == !software && !panel.av1);
    }
  }
  for (const auto replacement : {std::optional<LUID> {}, std::optional<LUID> {a}}) {
    hybrid_setup(false);
    create_virtual_display = true;
    config::video.adapter_pnp_id = "nvidia-pnp";
    platf::configured.luid = nvidia;
    cache_gpu(nvidia);
    assert(!web_start({"av1", false}, false));
    assert(get_web_stream_capabilities().av1 && "Unchanged configured device retains its cache");
    platf::configured.luid = replacement;
    const auto caps = get_web_stream_capabilities();
    assert(!caps.probe_complete && !caps.av1 && "A missing or rebound configured device has no verified capabilities");
    assert(video::probes == 0 && VDISPLAY::ensures == 0);
    finish_video();
  }
  std::cout << "6 active WebRTC capability scenarios passed\n";
}

static void check_persistent_binding() {
  using namespace video;
  for (const bool legacy : {false, true}) {
    hybrid_setup(false);
    create_virtual_display = true;
    platf::mapped = {amd, 0, "amd-pnp"};
    if (legacy) {
      config::video.adapter_name = "AMD";
      platf::configured = platf::mapped;
    }
    assert(!web_start({"h264", false}, false));
    finish_video();
    assert(capture_adapter == adapter_id_from_luid(amd) &&
           capture_pnp_id == "amd-pnp" && "Retain the verified GPU's identity for capture recovery");
  }
  std::cout << "2 persistent capture binding scenarios passed\n";
}

static void check_observed_binding() {
  using namespace video;
  hybrid_setup(false);
  create_virtual_display = true;
  platf::mapped.luid = nvidia;
  cache_gpu(nvidia);
  assert(!web_start({"av1", false}, false));
  platf::mapped.luid = amd;
  assert(get_web_stream_capabilities().av1);
  on_capture = [](const auto &capture_config) {
    confirm_capture_adapter(capture_config, {adapter_id_from_luid(amd)});
    assert(!get_web_stream_capabilities().probe_complete &&
           "A confirmed change of capture adapter invalidates the old capability match");
    const auto newer = set_pending_virtual_display_adapter_hint(nvidia);
    confirm_capture_adapter(capture_config, {adapter_id_from_luid(amd)});
    assert(get_web_stream_capabilities().av1 && "An old capture cannot update another owner's hint");
    assert(clear_pending_virtual_display_adapter_hint(newer));
  };
  finish_video();
  assert(!state.pending_virtual_display_adapter_hint);
  std::cout << "Confirmed capture identity and lease ownership passed\n";
}

static void check_deferred_panel() {
  using namespace video;
  for (const auto &[deferred, explicit_adapter] : {std::pair {true, false}, {false, false}, {true, true}}) {
    hybrid_setup(false);
    create_virtual_display = true;
    defer_virtual_display = deferred;
    platf::mapped.luid = nvidia;
    platf::output_lookup = [](const std::string &output) {
      return platf::resolution_t {output == "virtual-output" ? nvidia : amd};
    };
    if (explicit_adapter) {
      config::video.adapter_name = "NVIDIA";
      platf::configured.luid = nvidia;
    }
    assert(!web_start({"h264", false}, false));
    finish_video();
    if (deferred && !explicit_adapter) {
      assert(probed_adapter == adapter_id_from_luid(amd) && !capture_adapter &&
             "DeferredVirtualPanel probes the effective panel without imposing the virtual GPU");
    } else {
      assert(capture_adapter == adapter_id_from_luid(nvidia) &&
             "DeferredVirtualPanel preserves published and explicitly configured virtual bindings");
    }
  }
}

''' + definition('static void describe_video_formats(', rtsp).replace(
    'const launch_session_t &', 'const rtsp_stream::launch_session_t &') + '\n' + definition(
    'static bool accepts_handoff_video_format(', rtsp).replace(
    'const launch_session_t &', 'const rtsp_stream::launch_session_t &') + r'''
namespace pt {
struct ptree {
  int status = 200;
  void put(std::string_view field, int value) {
    if (field == "root.<xmlattr>.status_code") status = value;
  }
  void put(std::string_view, std::string_view) {}
};
}
''' + definition('static bool reject_pending_capture_adapter_handoff(', nvhttp) + r'''
static int synthetic_launch_status(remote_session::control_e synthetic_control) {
  pt::ptree tree;
''' + nvhttp[nvhttp.index('      const auto role = synthetic_control == remote_session::control_e::input'):
            nvhttp.index('      if (synthetic_control == remote_session::control_e::resume ||',
                         nvhttp.index('      const auto role = synthetic_control == remote_session::control_e::input'))].replace(
    'if (reject_pending_capture_adapter_handoff(tree, role)) return;',
    'if (reject_pending_capture_adapter_handoff(tree, role)) return tree.status;') + r'''
  return tree.status;
}

static bool describe_offers_av1(const rtsp_stream::launch_session_t &session = {}) {
  std::stringstream ss;
  describe_video_formats(ss, session);
  return ss.str().find("AV1/90000") != std::string::npos;
}

static bool server_advertises_h264_444() {
  const auto advertised_video = advertised_encoder_capabilities_for_http().advertised;
''' + nvhttp[nvhttp.index('    uint32_t codec_mode_flags = SCM_H264;'):
            nvhttp.index('    if (advertised_video.hevc_mode >= 2)', nvhttp.index('    uint32_t codec_mode_flags = SCM_H264;'))] + r'''
  return (codec_mode_flags & SCM_H264_HIGH8_444) != 0;
}

static void check_rtsp_offer_during_handoff() {
  hybrid_setup(false);
  create_virtual_display = true;
  platf::mapped.luid = nvidia;
  cache_gpu(nvidia);
  video::active_av1_mode = 2;
  assert(!web_start({"h264", false}, false));
  const auto can_describe = [] {
    std::lock_guard gate(stream_lifecycle_mutex());
    return rtsp_stream::launch_session_raise(std::make_shared<rtsp_stream::launch_session_t>());
  };
  bool offered_av1 = false;
  std::thread resume([&] { offered_av1 = can_describe() && describe_offers_av1(); });
  resume.join();
  assert(!offered_av1 && "SharedRtspOfferDuringWebRtcHandoff must wait for the active encoder selection");
  video::on_capture = [&](const auto &capture_config) {
    video::active_av1_mode = 1;  // The replacement owner supports H.264 only.
    video::confirm_capture_adapter(capture_config, {adapter_id_from_luid(amd)});
    assert(can_describe() && !describe_offers_av1());
  };
  finish_video();
  assert(can_describe());
}

''' + r'''
static bool bind_announced_input(const rtsp_stream::launch_session_t *pending_launch, video::config_t &config) {
  // Use the actual Windows ANNOUNCE admission condition.
  return !(''' + input_binding_condition + r''');
}

static void check_input_probe_publication(int chroma) {
  using namespace video;
  hybrid_setup(false);
  const auto old_lease = set_pending_virtual_display_adapter_hint(amd, true);
  auto input = std::make_shared<rtsp_stream::launch_session_t>();
  input->role = remote_session::role_e::input;
  assert(rtsp_stream::launch_session_raise(input) && input->input_h264_only);
  encoder_t old_encoder, new_encoder;
  const auto check_binding = [&](const LUID &luid, const encoder_t *encoder) {
    video::config_t announced {.chromaSamplingType = chroma};
    assert(accepts_handoff_video_format(*input, announced) && bind_announced_input(input.get(), announced));
    assert(announced.private_capture_encoder == encoder);
    const auto black = make_black_display(announced);
    assert(black && black->capture_adapter_id() == adapter_id_from_luid(luid));
  };
  chosen_encoder = &old_encoder;
  cache_capabilities(build_probe_cache_key(), adapter_id_from_luid(amd));
  if (chroma == 1) state.advertised_capabilities.yuv444_for_codec[0] = true;
  check_binding(amd, &old_encoder);

  const probe_target_t new_target {
    .required_adapter = adapter_id_from_luid(nvidia),
    .adapter_identity = {luid_cache_identity(nvidia), "native-probe", true},
  };
  chosen_encoder = &new_encoder;
  cache_capabilities(build_probe_cache_key(&new_target), new_target.required_adapter);
  check_binding(nvidia, &new_encoder);
  assert(!rtsp_stream::launch_session_raise(std::make_shared<rtsp_stream::launch_session_t>()));

  confirm_capture_adapter({.capture_adapter_hint_lease = old_lease}, {new_target.required_adapter});
  check_binding(nvidia, &new_encoder);
  assert(rtsp_stream::launch_session_raise(std::make_shared<rtsp_stream::launch_session_t>()));
  assert(!probes);

  video::config_t unverified {.chromaSamplingType = chroma};
  if (chroma == 1) {
    state.advertised_capabilities.yuv444_for_codec[0] = false;
    assert(!bind_announced_input(input.get(), unverified));
    state.advertised_capabilities.yuv444_for_codec[0] = true;
  }
  config::video.av1_mode = 2;
  assert(!bind_announced_input(input.get(), unverified) && !unverified.private_capture_encoder);
  config::video.av1_mode = 0;
  config::video.adapter_pnp_id = "selected-pnp";
  platf::configured.luid = nvidia;
  check_binding(nvidia, &new_encoder);
  platf::configured.luid = amd;
  assert(!bind_announced_input(input.get(), unverified) && !unverified.private_capture_encoder);
  chosen_encoder = &verified_encoder;
}

static void check_published_input_restart(std::string_view scenario) {
  using namespace video;
  hybrid_setup(false);
  webrtc_capture_active = true;
  const auto lease = set_pending_virtual_display_adapter_hint(nvidia, true);
  encoder_t encoder;
  chosen_encoder = &encoder;
  const auto original = adapter_id_from_luid(nvidia);
  const auto published = adapter_id_from_luid({123458, 0});
  const LUID restarted {123459, 0};
  const auto current = adapter_id_from_luid(restarted);
  cache_capabilities(build_probe_cache_key(), original);
  confirm_capture_adapter({.required_capture_adapter = original, .capture_adapter_hint_lease = lease},
                          {published}, original, false, true);
  replacement_supported = true;

  auto input = std::make_shared<rtsp_stream::launch_session_t>();
  input->role = remote_session::role_e::input;
  assert(rtsp_stream::launch_session_raise(input));
  video::config_t delayed {};
  assert(bind_announced_input(input.get(), delayed) && delayed.required_capture_adapter == published);
  capture_config_t demand {.required_capture_adapter = published,
                           .required_capture_adapter_pnp_id = "replacement-pnp",
                           .capture_adapter_hint_lease = lease};
  auto expected = published;
  if (scenario == "lease" || scenario == "supersede") {
    if (scenario == "lease") {
      assert(clear_pending_virtual_display_adapter_hint(lease));
      assert(!state.published_replacement && !state.published_replacement_demand);
    }
    const auto next = set_pending_virtual_display_adapter_hint(nvidia, true);
    assert(!state.published_replacement && !state.published_replacement_demand);
    const auto panel = adapter_id_from_luid({123460, 0});
    confirm_capture_adapter({.required_capture_adapter = published, .capture_adapter_hint_lease = next},
                            {panel}, published);
    replacement_supported = false;
    video::config_t fresh {};
    assert(bind_announced_input(input.get(), fresh) && fresh.required_capture_adapter == original);
    return;
  }
  if (scenario == "migrate") {
    platf::configured.luid = restarted;
    confirm_capture_adapter(demand, {current}, std::nullopt, true);
    const auto other = adapter_id_from_luid({123460, 0});
    confirm_capture_adapter(demand, {other}, published, false, true);
    // Direct migration replaces the worker demand as well as the live output.
    assert(state.published_replacement == other && state.published_replacement_demand == other);
    assert(make_black_display(delayed)->capture_adapter_id() == current);
    video::config_t fresh {};
    assert(bind_announced_input(input.get(), fresh) && fresh.required_capture_adapter == other);
    replacement_supported = false;
    assert(!bind_announced_input(input.get(), fresh));
    return;
  }
  if (scenario == "restart") {
    platf::configured.luid = restarted;
    confirm_capture_adapter(demand, {current}, std::nullopt, true);
    expected = current;
  } else if (scenario == "boundary") {
    platf::configured.luid = nvidia;
    confirm_capture_adapter(demand, {current, "foreign-pnp"}, std::nullopt, true);
    ++*demand.capture_adapter_hint_lease;
    platf::configured.luid = restarted;
    confirm_capture_adapter(demand, {current}, std::nullopt, true);
    // Returning from a different physical panel detaches the panel snapshot.
    const auto panel = adapter_id_from_luid({123460, 0});
    confirm_capture_adapter({.required_capture_adapter = published, .capture_adapter_hint_lease = lease},
                            {panel}, published);
    video::config_t panel_input {};
    assert(bind_announced_input(input.get(), panel_input) && panel_input.required_capture_adapter == panel);
    confirm_capture_adapter({.required_capture_adapter = published, .capture_adapter_hint_lease = lease},
                            {published}, std::nullopt, true);
    assert(make_black_display(panel_input)->capture_adapter_id() == panel);
  }
  encoder.bits.reset();
  assert(make_black_display(delayed)->capture_adapter_id() == expected &&
         "An admitted Input producer follows its validated published renderer across a restart");
  assert(delayed.private_capture_encoder == &encoder && session_codec_flags(encoder, delayed).all());
  video::config_t fresh {};
  assert(bind_announced_input(input.get(), fresh) && fresh.required_capture_adapter == expected);
  replacement_supported = false;
  assert(!bind_announced_input(input.get(), fresh) && "A replacement still requires per-format validation");
}

static void check_confirmed_input(std::string_view scenario) {
  using namespace video;
  hybrid_setup(false);
  webrtc_capture_active = true;
  const auto lease = set_pending_virtual_display_adapter_hint(amd, true);
  encoder_t old_encoder, new_encoder;
  chosen_encoder = &old_encoder;
  cache_capabilities(build_probe_cache_key(), adapter_id_from_luid(amd));

  auto input = std::make_shared<rtsp_stream::launch_session_t>();
  input->role = remote_session::role_e::input;
  const probe_target_t new_target {
    .required_adapter = adapter_id_from_luid(nvidia),
    .adapter_identity = {luid_cache_identity(nvidia), "native-probe", true},
  };
  chosen_encoder = &new_encoder;
  cache_capabilities(build_probe_cache_key(&new_target), new_target.required_adapter);
  confirm_capture_adapter({.capture_adapter_hint_lease = lease}, {new_target.required_adapter});
  active_av1_mode = 2;
  assert(rtsp_stream::launch_session_raise(input) && !input->input_h264_only && describe_offers_av1(*input));

  if (scenario == "double-miss" || scenario == "wrong-identity") {
    const auto replacement = adapter_id_from_luid({123456, 0});
    const capture_config_t prior {.required_capture_adapter = new_target.required_adapter,
                                  .required_capture_adapter_pnp_id = "nvidia-pnp",
                                  .capture_adapter_hint_lease = lease};
    video::config_t delayed {};
    assert(bind_announced_input(input.get(), delayed));
    const platf::display_t reopened {replacement, "nvidia-pnp"};
    platf::configured.luid = amd;
    confirm_capture_adapter(prior, reopened);
    assert(state.verified_adapter == new_target.required_adapter && "Contradictory current identity blocks transfer");
    platf::renderer_misses = 2;
    confirm_capture_adapter(prior, {replacement, "unrelated-pnp"});
    assert(state.verified_adapter == new_target.required_adapter && "A different native device cannot inherit the probe");
    if (scenario == "double-miss") {
      platf::renderer_misses = 2;
      confirm_capture_adapter(prior, reopened);
      platf::configured.luid = LUID {123456, 0};
      assert(make_black_display(delayed)->capture_adapter_id() == replacement);
      assert(delayed.private_capture_encoder == &new_encoder);
      video::config_t fresh {};
      assert(bind_announced_input(input.get(), fresh) && fresh.private_capture_encoder == &new_encoder);
      assert(fresh.required_capture_adapter == replacement && make_black_display(fresh)->capture_adapter_id() == replacement);
    } else {
      auto stale = prior;
      stale.capture_adapter_hint_lease = lease + 1;
      platf::renderer_misses = 2;
      confirm_capture_adapter(stale, reopened);
      assert(state.verified_adapter == new_target.required_adapter && "A stale lease must not transfer the binding");
      assert(make_black_display(delayed)->capture_adapter_id() == new_target.required_adapter);
    }
  }

  if (scenario == "return" || scenario == "deferred-return") {
    const capture_config_t original {.required_capture_adapter = new_target.required_adapter,
                                     .capture_adapter_hint_lease = lease};
    const auto recovered = adapter_id_from_luid({123458, 0});
    confirm_capture_adapter(original, {recovered}, original.required_capture_adapter);
    replacement_supported = true;
    video::config_t retained {};
    assert(bind_announced_input(input.get(), retained) && retained.required_capture_adapter == recovered);
    replacement_supported = false;  // The recovered renderer has disappeared.
    video::config_t fresh {};
    if (scenario == "return") {
      confirm_capture_adapter(original, {original.required_capture_adapter}, std::nullopt, true);
    } else {
      state.pending_return = std::make_shared<const std::function<bool()>>([] { return false; });
      assert(!bind_announced_input(input.get(), fresh));
      state.pending_return = std::make_shared<const std::function<bool()>>([] { return true; });
    }
    assert(bind_announced_input(input.get(), fresh) && fresh.private_capture_encoder == &new_encoder);
    assert(make_black_display(fresh)->capture_adapter_id() == original.required_capture_adapter);
    assert(retained.required_capture_adapter == recovered && retained.private_capture_encoder == &new_encoder);
  }

  if (scenario == "binding") {
    video::config_t announced {};
    assert(bind_announced_input(input.get(), announced));
    assert(announced.private_capture_encoder == &new_encoder && "Fresh H.264 Input must hold the verified encoder");
    const auto black = make_black_display(announced);
    assert(black && black->capture_adapter_id() == new_target.required_adapter);
    assert(!probes);
    // A later probe can replace even the same implementation's bits
    // or clear its legacy rollback path before private initialization.
    for (auto *selected : {&amdvce_ffmpeg, &amdvce_experimental, &new_encoder}) {
      chosen_encoder = selected;
      video::config_t negotiated {};
      assert(bind_announced_input(input.get(), negotiated));
      selected->bits.reset();
      amdvce_ffmpeg.bits.reset();
      assert(session_codec_flags(*selected, negotiated).all());
      if (selected == &amdvce_experimental) assert(session_codec_flags(amdvce_ffmpeg, negotiated).all());
      assert(session_codec_flags(*selected, {}).none());
      selected->bits.set();
      amdvce_ffmpeg.bits.set();
    }
    const LUID restarted {123456, 0};
    const auto replacement = adapter_id_from_luid(restarted);
    const capture_config_t prior {.required_capture_adapter = new_target.required_adapter,
                                  .required_capture_adapter_pnp_id = "nvidia-pnp",
                                  .capture_adapter_hint_lease = lease};
    platf::configured.luid = amd;
    confirm_capture_adapter(prior, {replacement});
    assert(state.verified_adapter == new_target.required_adapter);
    platf::configured.luid = restarted;
    platf::renderer_misses = 1;
    confirm_capture_adapter(prior, {replacement});
    video::config_t fresh {};
    assert(bind_announced_input(input.get(), fresh));
    assert(fresh.private_capture_encoder == &new_encoder && fresh.required_capture_adapter == replacement);
    platf::configured.luid = LUID {123457, 0};
    const auto second = adapter_id_from_luid(*platf::configured.luid);
    confirm_capture_adapter(prior, {second});
    assert(state.verified_adapter == second);
    const auto recovered = adapter_id_from_luid({123458, 0});
    // Demand retains A after the verified A -> B restart. A later
    // compatible replacement C must invalidate B for new private sessions.
    confirm_capture_adapter(prior, {recovered}, prior.required_capture_adapter);
    video::config_t next {};
    assert(!bind_announced_input(input.get(), next) && !next.private_capture_encoder);
    replacement_supported = true;
    assert(bind_announced_input(input.get(), next) && next.required_capture_adapter == recovered);
    assert(make_black_display(next)->capture_adapter_id() == recovered && state.verified_adapter == second);
    const capture_config_t rebased {.required_capture_adapter = recovered,
                                    .required_capture_adapter_pnp_id = "recovered-pnp",
                                    .capture_adapter_hint_lease = lease};
    for (unsigned long id : {123459ul, 123460ul}) {
      platf::configured.luid = LUID {id, 0};
      const auto observed = adapter_id_from_luid(*platf::configured.luid);
      confirm_capture_adapter(rebased, {observed});
      video::config_t after_restart {};
      assert(bind_announced_input(input.get(), after_restart) && after_restart.required_capture_adapter == observed);
      assert(make_black_display(next)->capture_adapter_id() == observed);
      assert(make_black_display(announced)->capture_adapter_id() == second);
    }
    chosen_encoder = &amdvce_ffmpeg;
    native_amf_probe_retry_allowed = true;
    video::config_t native {};
    assert(bind_announced_input(input.get(), native) && native.private_capture_encoder == &amdvce_experimental);
    native_amf_probe_retry_allowed = false;
    video::config_t legacy {};
    assert(bind_announced_input(input.get(), legacy) && legacy.private_capture_encoder == &amdvce_ffmpeg);
    chosen_encoder = &new_encoder;
  }
  if (scenario == "offer") {
    for (const int codec : {1, 2}) {
      for (const int depth : {0, 1}) {
        video::config_t advanced {.videoFormat = codec, .dynamicRange = depth};
        assert(accepts_handoff_video_format(*input, advanced) && bind_announced_input(input.get(), advanced));
        assert(advanced.private_capture_encoder == &new_encoder && advanced.required_capture_adapter == new_target.required_adapter);
      }
      video::config_t chroma {.videoFormat = codec, .chromaSamplingType = 1};
      assert(!bind_announced_input(input.get(), chroma));
      state.advertised_capabilities.yuv444_for_codec[codec] = true;
      assert(bind_announced_input(input.get(), chroma) && chroma.private_capture_encoder == &new_encoder);
      (codec == 1 ? state.advertised_capabilities.hevc_mode : state.advertised_capabilities.av1_mode) = 2;
      video::config_t main10 {.videoFormat = codec, .dynamicRange = 1};
      assert(!bind_announced_input(input.get(), main10));
    }
  }
  video::config_t stale {};
  if (scenario == "stale") {
    config::video.av1_mode = 2;
    assert(!bind_announced_input(input.get(), stale) && !stale.private_capture_encoder);
  }
  assert(clear_pending_virtual_display_adapter_hint(lease));
  assert(bind_announced_input(input.get(), stale) && !stale.private_capture_encoder);
  chosen_encoder = &verified_encoder;
}

static void check_input_during_locked_fallback() {
  hybrid_setup(false);
  create_virtual_display = defer_virtual_display = true;
  platf::mapped.luid = nvidia;
  cache_gpu(nvidia);
  video::active_av1_mode = 2;
  assert(!web_start({"h264", false}, false));
  video::on_capture = [&](const auto &capture_config) {
    assert(capture_config.deferred_virtual_capture);
    video::confirm_capture_adapter(capture_config, {adapter_id_from_luid(nvidia)});
    std::lock_guard gate(stream_lifecycle_mutex());
    auto input = std::make_shared<rtsp_stream::launch_session_t>();
    input->role = remote_session::role_e::input;
    assert(rtsp_stream::launch_session_raise(input) &&
           "Remote Input must be admitted while the physical fallback is streaming");
    assert(synthetic_launch_status(remote_session::control_e::input) == 200);
    assert(synthetic_launch_status(remote_session::control_e::monitor) == 503);
    assert(input->input_h264_only && !describe_offers_av1(*input));
    assert(accepts_handoff_video_format(*input, {}));
    assert(!accepts_handoff_video_format(*input, {.videoFormat = 2}));
    assert(!accepts_handoff_video_format(*input, {.dynamicRange = 1}));
    assert(!accepts_handoff_video_format(*input, {.chromaSamplingType = 2}));
    const bool advertised_444 = server_advertises_h264_444();
    assert(advertised_444);
    for (const bool client_supports_444 : {false, true}) {
      // Moonlight's H.264 selection uses the /serverinfo bit even without
      // advanced codec markers in DESCRIBE.
      const auto selected_chroma = advertised_444 && client_supports_444 ? 1 : 0;
      video::config_t announced {.chromaSamplingType = selected_chroma};
      assert(accepts_handoff_video_format(*input, announced) &&
             "Advertised H.264 4:4:4 remains negotiable for Remote Input");
      if (client_supports_444) {
        assert(bind_announced_input(input.get(), announced));
        assert(announced.required_capture_adapter == adapter_id_from_luid(nvidia));
        assert(announced.private_capture_encoder == &video::verified_encoder && !video::probes);
        const auto black = video::make_black_display(announced);
        assert(black && black->capture_adapter_id() == adapter_id_from_luid(nvidia));
      }
    }
    config::video.av1_mode = 2;  // The prior cache belongs to a different configuration.
    video::config_t unverified {.chromaSamplingType = 1};
    assert(!bind_announced_input(input.get(), unverified));
    config::video.av1_mode = 0;
    assert(!rtsp_stream::launch_session_raise(std::make_shared<rtsp_stream::launch_session_t>()));
  };
  finish_video();
  auto input = std::make_shared<rtsp_stream::launch_session_t>();
  input->role = remote_session::role_e::input;
  assert(rtsp_stream::launch_session_raise(input) && describe_offers_av1(*input));
}

int main(int argc, char **argv) {
  assert(argc == 2);
  const std::string_view name = argv[1];
  if (name == "lookup") check_lookup();
  else if (name == "discovery") check_discovery();
  else if (name == "cleanup") check_cleanup_discovery();
  else if (name == "power") check_power();
  else if (name == "webrtc") check_webrtc();
  else if (name == "handoff") check_handoff();
  else if (name == "amf") check_amf_final_lookup();
  else if (name == "active") check_active_capabilities();
  else if (name == "binding") check_persistent_binding();
  else if (name == "observed") check_observed_binding();
  else if (name == "deferred") check_deferred_panel();
  else if (name == "late-av1") check_late_av1();
  else if (name == "input-420") check_input_probe_publication(0);
  else if (name == "input-444") check_input_probe_publication(1);
  else if (name == "confirmed-input") check_confirmed_input("binding");
  else if (name == "input-offer") check_confirmed_input("offer");
  else if (name == "input-stale") check_confirmed_input("stale");
  else if (name == "startup-av1") check_startup_codec_deadline({"av1", false}, 31, "all");
  else if (name == "startup-hevc") {
    video::amd_without_hevc = true;
    check_startup_codec_deadline({"hevc", false}, 14, "all");
  }
  else if (name == "startup-main10") check_startup_codec_deadline({"hevc", true}, 14, "all");
  else if (name == "startup-ready") check_startup_codec_deadline({"hevc", true}, 14, "ready");
  else if (name == "startup-expired") {
    check_startup_codec_deadline({"av1", false}, 31, "boundary");
    check_fractional_codec_deadline();
  }
  else if (name == "fractional-av1-safety") check_fractional_owner_safety(false);
  else if (name == "fractional-amf-safety") check_fractional_owner_safety(true);
  else if (name == "positive-av1-safety") check_positive_time_owner_safety(false);
  else if (name == "positive-amf-safety") check_positive_time_owner_safety(true);
  else if (name == "initial-owner-publication") check_initial_owner_publication();
  else if (name == "materialized-owner") { check_materialized_owner(); check_superseded_mapping(); check_disabled_request(); check_owner_at_deadline(); }
  else if (name == "amf-deadline") check_amf_at_deadline("moves");
  else if (name == "amf-deadline-control") check_amf_at_deadline("control");
  else if (name == "amf-deadline-boundary") {
    for (const auto scenario : {"stable-nvidia", "shutdown", "superseded", "configured"}) check_amf_at_deadline(scenario);
  }
  else if (name == "published-input-restart") check_published_input_restart("restart");
  else if (name == "published-input-restart-control") check_published_input_restart("control");
  else if (name == "published-input-restart-boundary") check_published_input_restart("boundary");
  else if (name == "owner-budget") check_initial_owner_budget(true);
  else if (name == "owner-budget-control") check_initial_owner_budget(false);
  else if (name == "preferred-incompatible") check_preferred_codec_owner("handoff");
  else if (name == "codec-owner-control") check_preferred_codec_owner("control");
  else if (name == "codec-owner-boundary") check_preferred_codec_owner("boundary");
  else if (name == "input-pnp-restart") check_confirmed_input("double-miss");
  else if (name == "input-pnp-boundary") check_confirmed_input("wrong-identity");
  else if (name == "owner-shutdown") check_initial_owner_shutdown();
  else if (name == "input-recovered-return") {
    check_confirmed_input("return");
    check_confirmed_input("deferred-return");
    check_published_input_restart("lease");
    check_published_input_restart("supersede");
    check_published_input_restart("migrate");
  }
  else if (name == "rtsp-offer") {
    check_rtsp_offer_during_handoff();
    check_input_during_locked_fallback();
  }
  else assert(false && "Unknown scenario");
}
'''
def run_cases(case=None, compiler='g++', sanitize=False):
    with tempfile.TemporaryDirectory(prefix='encoder-probe-lookup-') as temp:
        run_fixture(temp, case, compiler, sanitize)


def run_fixture(temp, selected_case, compiler, sanitize):
    for name, code, expect_success in [
        ('production', production, True),
        ('old-eager-key', production.replace('resolve_probe_target(false, shutdown).adapter_identity',
                                             'resolve_probe_target(true, shutdown).adapter_identity'), False),
        ('old-automatic-key', production.replace('resolve_probe_target(false, shutdown).adapter_identity',
                                                  'resolve_probe_target(false).adapter_identity'), False),
    ]:
        if not expect_success and selected_case not in (None, 'lookup'):
            continue
        cpp = Path(temp) / (name + '.cpp')
        binary = Path(temp) / name
        cpp.write_text(prefix + code + http_discovery + power_service + web_startup + main)
        flags = ['-std=c++20', '-O1', '-g', '-Wall', '-Wextra', '-pthread', '-I', str(root)]
        if sanitize:
            flags += ['-fsanitize=address,undefined', '-fno-omit-frame-pointer']
        build = subprocess.run([compiler, *flags, str(cpp), '-o', str(binary)],
                               capture_output=True, text=True)
        if build.returncode:
            raise AssertionError(build.stderr)
        env = {**os.environ, 'ASAN_OPTIONS': 'detect_leaks=0'}
        expected_failure = ('!unresolved.adapter_identity_resolved' if name == 'old-automatic-key'
                            else 'capture_tests == 0')
        selected_cases = (selected_case,) if selected_case else cases
        for case in selected_cases if expect_success else ('lookup',):
            result = subprocess.run([str(binary), case], env=env, capture_output=True, text=True, timeout=15)
            if expect_success != (result.returncode == 0):
                raise AssertionError(f'{name}/{case}: unexpected exit {result.returncode}\n{result.stderr}')
            if not expect_success and expected_failure not in result.stderr:
                raise AssertionError(f'negative control failed for an unrelated reason:\n{result.stderr}')
            print(result.stdout, end='')
            print(f'{name}/{case}: expected outcome verified')


class EncoderProbeLookupTest(unittest.TestCase):
    def test_fractional_av1_owner_safety(self):
        run_cases('fractional-av1-safety')

    def test_fractional_amf_owner_safety(self):
        run_cases('fractional-amf-safety')

    def test_positive_av1_owner_safety(self):
        run_cases('positive-av1-safety')

    def test_positive_amf_owner_safety(self):
        run_cases('positive-amf-safety')

    def test_initial_owner_publication(self):
        run_cases('initial-owner-publication')

    def test_amf_at_deadline(self):
        run_cases('amf-deadline')

    def test_amf_at_deadline_control(self):
        run_cases('amf-deadline-control')

    def test_amf_at_deadline_boundary(self):
        run_cases('amf-deadline-boundary')

    def test_delayed_published_input_after_restart(self):
        run_cases('published-input-restart')

    def test_published_input_restart_control(self):
        run_cases('published-input-restart-control')

    def test_published_input_restart_boundary(self):
        run_cases('published-input-restart-boundary')

    def test_materialized_owner(self):
        run_cases('materialized-owner')

    def test_physical_and_shared_capture(self):
        run_cases('webrtc')

    def test_authoritative_launch_hint(self):
        run_cases('lookup')

    def test_initial_owner_budget(self):
        run_cases('owner-budget')

    def test_initial_owner_budget_control(self):
        run_cases('owner-budget-control')

    def test_initial_owner_shutdown(self):
        run_cases('owner-shutdown')

    def test_preferred_incompatible(self):
        run_cases('preferred-incompatible')

    def test_codec_owner_control(self):
        run_cases('codec-owner-control')

    def test_codec_owner_boundary(self):
        run_cases('codec-owner-boundary')

    def test_input_pnp_restart(self):
        run_cases('input-pnp-restart')

    def test_input_pnp_boundary(self):
        run_cases('input-pnp-boundary')

    def test_input_after_recovered_return(self):
        run_cases('input-recovered-return')

    def test_confirmed_input(self):
        run_cases('confirmed-input')

    def test_startup_av1(self):
        run_cases('startup-av1')

    def test_startup_hevc(self):
        run_cases('startup-hevc')

    def test_startup_main10(self):
        run_cases('startup-main10')

    def test_unrestricted_offer(self):
        run_cases('input-offer')

    def test_stale_input_binding(self):
        run_cases('input-stale')

    def test_preferred_owner_ready(self):
        run_cases('startup-ready')

    def test_startup_budget_boundary(self):
        run_cases('startup-expired')


if __name__ == '__main__':
    args = parser.parse_args()
    run_cases(args.case, args.compiler, args.sanitize)
