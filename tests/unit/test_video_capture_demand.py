"""CPU regression fixture for shared capture demand and adapter selection.

Compile the actual async subscription callback, display-create/reset calls and
Windows rate initialization/selection with a fake display. Count distinct
capture IDs separately from simulated encoded packets; never open a display.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


def block(text, marker):
    start = text.index(marker)
    opening = text.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end + 1]


def active_source_declaration(header):
    start = header.index('std::optional<active_display_source_t> active_display_source_for_display_name(')
    return header[start:header.index(';', start) + 1]


def config_declaration_fixture(root):
    source = (root / 'src/config.cpp').read_text()
    header = '#include "platform/windows/virtual_display.h"'
    declarations = block(source, 'namespace VDISPLAY {') if 'namespace VDISPLAY {' in source else ''
    deferred_source = ('std::optional<display_device::active_display_source_t> g_deferred_virtual_output_source;'
                       if 'g_deferred_virtual_output_source' in source else '')
    if deferred_source:
        device_header = (root / 'src/display_device.h').read_text()
        declarations += ('\nnamespace display_device {\n' + block(device_header, 'struct active_display_source_t ') +
                         ';\n' + active_source_declaration(device_header) + '\n}\n')
    return r'''
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <mutex>
#include <optional>
#include <shared_mutex>
#include <set>
#include <string>
#define _WIN32 1
#define BOOST_LOG(level) std::cerr
''' + (header if any(line.strip() == header for line in source.splitlines()) else '') + '\n' + declarations + r'''
namespace platf { bool is_lock_screen_active(); }
namespace config {
std::shared_mutex g_output_override_mutex;
std::optional<std::string> g_runtime_output_name_override, g_deferred_virtual_output_name_override;
std::uint64_t g_runtime_output_override_lease, g_deferred_virtual_output_override_lease;
std::uint64_t g_next_runtime_output_override_lease;
void schedule_deferred_virtual_output_reapply();
''' + deferred_source + '\n' + '\n'.join(block(source, marker) for marker in (
        'bool is_virtual_output_override(', 'std::uint64_t set_runtime_output_name_override_impl('
    ) if marker in source) + r'''
}
bool classify_without_device_id(const std::string &output) { return VDISPLAY::is_virtual_display_output(output); }
'''


def fixture(root):
    video = (root / 'src/video.cpp').read_text()
    capture = block(video, '  void captureThread(')
    callback = block(capture, 'auto push_captured_image_callback = ')
    reset = next(line.strip() for line in capture.splitlines() if 'reset_display(disp,' in line)
    reset_display = block(video, '  void reset_display(').replace(
        'std::this_thread::sleep_for(delay);', '(void) delay;')
    loop = 'while (capture_ctx_queue->running())'
    initial = block(capture, loop).replace(loop, loop[:-1] + ' && display_retry_failures < startup_attempts)', 1)
    reinit = capture.index('case platf::capture_e::reinit:')
    retry_loop = capture.index(loop, capture.index('std::size_t display_retry_failures = 0;', reinit))
    retry = block(capture[retry_loop:], loop).replace(loop, 'for (int attempt = 0; attempt < reinit_attempts; ++attempt)', 1)
    helpers = {name: block(capture, f'const auto {name} = ') + ';'
               for name in ('clear_manual_display_switch', 'matches_device_id', 'source_has_device', 'source_matches_publication',
                            'is_independent_source', 'source_is_current', 'capture_source_for_device', 'resolve_capture_device', 'switched_device_id',
                            'recovery_is_published', 'take_display_recovery_request',
                            'validate_capture_encoder', 'corroborate_source', 'try_hardware_display_switch', 'published_capture_source', 'startup_capture_source',
                            'revalidate_startup_adapter', 'startup_open_is_current', 'validate_opened_adapter',
                            'recover_virtual_adapter', 'open_deferred_recovery_fallback', 'apply_pending_display_switch')
               if f'const auto {name} = ' in capture}
    validation = '\n'.join(block(video, marker) for marker in (
        'pyrowave::host::session_params_t pyrowave_session_params(',
        'const encoder_t &capture_consumer_encoder(', 'bool legacy_amf_format_compatible(',
        'bool validate_capture_config(') if marker in video)
    make_session = video[video.index('  std::unique_ptr<encode_session_t> make_encode_session('):]
    nvenc_validation = block(video, 'std::unique_ptr<nvenc_encode_session_t> make_nvenc_encode_session(') + '\n'
    nvenc_validation += make_session[:make_session.index(') {\n') + 2] + block(make_session, ') {\n')[2:] + '\n'
    nvenc_validation += block(video, 'enum validate_flag_e ') + ';\n'
    nvenc_validation += block(video[video.index('enum validate_flag_e '):], 'int validate_config(').replace(
        'int validate_config(', 'int validate_nvenc_config(', 1).replace(
        'std::chrono::steady_clock::now()', 'std::chrono::steady_clock::time_point {}').replace(
        'std::this_thread::sleep_for(std::chrono::milliseconds {50});', '(void)0;')
    nvenc_cancel_arg = ', capture_cancelled' if ' &capture_cancelled' in nvenc_validation else ''
    pyrowave_params = block((root / 'src/pyrowave_host.h').read_text(), 'struct session_params_t ') + ';'
    backend = (root / 'src/platform/windows/pyrowave_encode.cpp').read_text()
    pyrowave_probe = (block(backend, 'std::unique_ptr<encoder_t> make_capture_probe_encoder(')
                      if 'make_capture_probe_encoder(' in backend else '')
    colorspace = block((root / 'src/video_colorspace.cpp').read_text(),
                       'sunshine_colorspace_t colorspace_from_client_config(')
    observe_frame = block(video, 'void observe_recovery_capture_frame(').replace(
        'return device.m_device_id; }', 'return device.m_device_id; }, recovery_time')
    handoff = '\n'.join(block(video, marker) for marker in (
        'bool capture_adapter_handoff_pending(', 'static bool capture_adapter_matches_pnp_id(',
        'void confirm_capture_adapter(')).replace(
            '> lease)', '> lease = std::nullopt)', 1)
    renderer_state = '\n'.join(block(video, marker) for marker in (
        'bool matches_published_replacement(', 'std::shared_ptr<platf::adapter_id_t> admit_renderer(', 'void refresh_admissions(', 'void refresh_renderer(', 'void restore_published_adapter('))
    rtsp_admission = block((root / 'src/rtsp.cpp').read_text(), 'bool launch_session_raise(')
    webrtc_source = (root / 'src/webrtc_stream.cpp').read_text()
    recovery_callback = block(webrtc_source, 'recovery_params.on_recovery_success = ')
    recovery_publication = block(recovery_callback, 'if (result.device_id && !result.device_id->empty())')
    recovery_restart = block(recovery_callback, 'if (!cancelled() && mail::man)')
    switch_helper = helpers.get('try_hardware_display_switch', '')
    shared_helpers = '\n'.join(helpers.values()) if 'apply_pending_display_switch' in helpers else ''
    switch_policy = capture[capture.index('const auto manual_switch_selection'):capture.index('// Get all the monitor names')]
    switch_policy = switch_policy.removeprefix('const auto ')
    # The existing production reinit must release the old producer first.
    assert capture.index('disp.reset();', retry_loop) < capture.index(reset, retry_loop)
    windows = (root / 'src/platform/windows/display_base.cpp').read_text()
    display_factory = windows[windows.index('  std::shared_ptr<display_t> display('):windows.index('    const auto &capture_mode = config::video.capture;')]
    display_device = (root / 'src/display_device.cpp').read_text()
    device_header = (root / 'src/display_device.h').read_text()
    device_lookup = block(device_header, 'struct active_display_source_t ') + ';\n'
    device_lookup += active_source_declaration(device_header) + '\n'
    device_lookup += '\n'.join(block(display_device, marker) for marker in (
        'std::optional<active_display_source_t> active_display_source_for_display_name(',
        'std::optional<std::string> active_device_id_for_display_name('))
    config_source = (root / 'src/config.cpp').read_text()
    config_header = (root / 'src/config.h').read_text()
    output_recovery_type = block(config_header, 'struct runtime_output_recovery_t ') + ';'
    reapply_worker = config_source[config_source.index('    struct deferred_virtual_output_reapply_worker_t'):
                                   config_source.index('\n#endif\n\n    std::uint64_t set_runtime_output_name_override_impl(')]
    reapply_worker = reapply_worker.replace('std::condition_variable wake;', 'reapply_wake_t wake;').replace(
        'void schedule_deferred_virtual_output_reapply()', 'void schedule_reapply_worker()')
    publish_override = '\n'.join(block(config_source, marker) for marker in (
        'bool is_virtual_output_override(', 'std::uint64_t set_runtime_output_name_override_impl(',
        'bool runtime_output_override_is_deferred(', 'bool runtime_output_matches_deferred_source(',
        'std::optional<display_device::active_display_source_t> runtime_output_deferred_source(',
        'std::optional<runtime_output_recovery_t> runtime_output_publication(',
        'void request_runtime_output_recovery(', 'std::optional<runtime_output_override_lease_t> deferred_runtime_output_recovery_lease(',
        'std::optional<runtime_output_recovery_t> published_runtime_output_recovery(') if marker in config_source)
    driver_test = ''
    for driver in ('sunshine', 'sudovda'):
        backend = (root / f'src/platform/windows/virtual_display_{driver}.cpp').read_text()
        driver_test += f'namespace VDISPLAY_{driver.upper()} {{\n' + block(
            backend, 'bool equals_ci(const std::string &lhs, const std::string &rhs)') + r'''
bool is_virtual_display_device(const display_device::device_t &device) { return device.managed; }
''' + block(backend, 'std::optional<bool> classify_virtual_display_output(') + '\n' + block(
            backend, 'bool is_virtual_display_output(const std::string &output_identifier) {') + '\n'
        if driver == 'sunshine':
            driver_test += r'''
struct transport_t { bool valid() const { return true; } };
auto control_transport_snapshot() { return std::make_shared<transport_t>(); }
using GUID = std::string;
std::optional<GUID> monitor_container_id_from_device_path(const std::string &path) {
  return path.empty() ? std::nullopt : std::optional(path);
}
bool IsEqualGUID(const std::string &left, const std::string &right) { return left == right; }
namespace sunshine_driver {
constexpr unsigned kDisplayStateKindPermanent = 1, kMaxDisplayStateEntries = 2;
std::string to_windows_guid(const std::string &id) { return id; }
struct ControlClient {
  explicit ControlClient(const transport_t &) {}
  struct result_t {
    bool ok() const { return true; }
    struct {
      unsigned entry_count = 2;
      struct { unsigned kind; std::string container_id; } entries[2] {
        {kDisplayStateKindPermanent, "permanent-device"}, {2, display_device::virtual_uuid}
      };
    } value;
  };
  result_t query_display_state() { return {}; }
};
}
''' + block(backend, 'bool is_permanent_display(') + '\n'
        driver_test += '}\n'
    facade = (root / 'src/platform/windows/virtual_display.cpp').read_text()
    driver_test += 'namespace VDISPLAY {\nbool sunshine_driver = true;\n'
    driver_test += 'bool use_sunshine_driver() { return sunshine_driver; }\n'
    driver_test += 'bool is_virtual_display_output(const std::string &, std::set<std::string> * = nullptr);\n'
    facade = facade[facade.index('resolveAnyVirtualDisplayDeviceId() {'):]
    if 'std::optional<bool> classify_virtual_display_output(' in facade:
        driver_test += 'std::optional<bool> classify_virtual_display_output(const std::string &, std::set<std::string> * = nullptr);\n'
        driver_test += block(facade, 'std::optional<bool> classify_virtual_display_output(') + '\n'
    driver_test += block(facade,
                         'bool is_virtual_display_output(const std::string &output_identifier') + '\n'
    driver_test += block(facade, 'bool is_permanent_sunshine_display(') + '\n'
    driver_test += 'struct tracked_target_t { std::string device_id; };\n'
    driver_test += 'std::vector<tracked_target_t> tracked_display_cleanup_targets() { return {}; }\n'
    driver_test += block(facade, 'std::optional<bool> is_any_managed_virtual_display_output(') + '\n'
    driver_test += '}\n'
    reapply = config_source[config_source.index('          bool applied = false;'):
                            config_source.index('          if (!applied) {')]
    rate_init = windows[windows.index('client_frame_rate = config.framerate;'):windows.index('\n    HRESULT status;', windows.index('client_frame_rate = config.framerate;'))]
    rate_adjust = block(windows, 'auto adjust_client_frame_rate = ')
    pacing_method = ''
    if 'auto capture_pacing_for_display = ' in capture:
        pacing = block(capture, 'auto capture_pacing_for_display = ')
        body = pacing[pacing.index('{') + 1:pacing.rfind('}')]
        # Exercise the Windows branch with the fake DXGI display below, even
        # when the compiler host is Linux. Other capture code stays verbatim.
        body = body.replace('#ifdef _WIN32', '').replace('#endif', '')
        pacing_method = 'video::capture_pacing_context_t capture_pacing_for_display() { using video::capture_pacing_context_t;' + body + '}\n'
    parity = ''
    if 'capture_pacing_context_t' in (root / 'src/video_capture_source.h').read_text():
        parity = r'''
  int comparisons = 0;
  for (DXGI_RATIONAL refresh : {DXGI_RATIONAL {0,1}, {60,1}, {60000,1001}, {120000,1001}, {144000,1001}}) {
    const int rounded = refresh.Numerator ? static_cast<int>(std::lround(double(refresh.Numerator) / refresh.Denominator)) : 0;
    for (int requested : {24, 30, 60, 90, 120, 144, 240}) {
      for (int strict : {0, 2398, 5994, 5995, 6000}) {
        platf::desktop_refresh = refresh; platf::desktop_refresh_rounded = rounded;
        config_t config {requested, strict, requested * 1000};
        platf::display_t display(config);
        const auto actual = display.rate();
        const auto selected = video::capture_pacing(config, {{static_cast<int>(refresh.Numerator), static_cast<int>(refresh.Denominator)}, rounded, true});
        check(std::int64_t(actual.Numerator) * selected.denominator == std::int64_t(selected.numerator) * actual.Denominator,
              "demand rate matches actual Windows adjustment");
        ++comparisons;
      }
    }
  }
  std::cout << "Windows effective-rate parity comparisons=" << comparisons << '\n';
'''
    return r'''
#include "src/video_capture_source.h"
#include "src/capture_recovery.h"
#include "src/video_policy.h"
#include "src/pyrowave_policy.h"
#include "src/amf/amf_initialization_policy.h"
#include <boost/pointer_cast.hpp>
#include <algorithm>
#include <atomic>
#include <boost/algorithm/string/predicate.hpp>
#include <cmath>
#include <condition_variable>
#include <iostream>
#include <future>
#include <map>
#include <semaphore>
#include <set>
#include <shared_mutex>
#include <thread>
#include <tuple>
#include <utility>
#include <vector>
using namespace std::chrono_literals;
namespace policy = video::policy;
#define _WIN32 1
#define SUNSHINE_ENABLE_PYROWAVE 1
using namespace std::literals;
using UINT = unsigned;
struct DXGI_RATIONAL { UINT Numerator, Denominator; };
struct AVRational { int num, den; };
namespace video {
AVRational framerateX100_to_rational(int value) {
  auto rate = policy::framerate_x100_to_rational(value);
  return {rate.numerator, rate.denominator};
}
}
#define BOOST_LOG(level) std::cerr
namespace platf {
const std::string &from_utf8(const std::string &value) { return value; }
struct adapter_id_t {
  std::int32_t high_part;
  std::uint32_t low_part;
  bool operator==(const adapter_id_t &) const = default;
};
enum class mem_type_e { dxgi, system };
}
namespace config {
struct amd_config_t {
  int amd_av1_tiles = 0, amd_ltr_frames = 0, amd_input_queue_size = 0;
  bool amd_smart_access_video = false, amd_lowlatency_mode = false, amd_high_motion_quality_boost = false;
  bool amd_av1_screen_content = false, amd_av1_latency_mode = false;
};
struct { std::string adapter_name, adapter_pnp_id, encoder; amd_config_t amd; } video;
struct { int pyrowave_critical_fec_percentage = 10; } stream;
bool get_pyrowave_high_priority() { return true; }
std::optional<std::string> output_override;
auto runtime_output_name_override() { return output_override; }
}
struct config_t {
  int framerate = 30;
  int framerateX100 = 0;
  int encodingFramerate = 30000;
  int width = 1920;
  video::capture_source_e capture_source = video::capture_source_e::active_output;
  std::optional<platf::adapter_id_t> required_capture_adapter;
  std::string required_capture_adapter_pnp_id;
  std::optional<std::string> capture_output;
  std::function<bool()> capture_target_valid;
  std::optional<unsigned> capture_adapter_hint_lease;
  bool deferred_virtual_capture = false;
  int videoFormat = 0;
  int chromaSamplingType = 0, dynamicRange = 0, enableIntraRefresh = 0, numRefFrames = 0;
  bool shared_capture_pyrowave = false;
  int height = 1080, bitrate = 12000, packetsize = 1200, encoderCscMode = 0;
  bool rtx_hdr_active = false, prefer_sdr_10bit = false, force_sdr = false;
  pyrowave::policy::framing_e pyrowave_framing = pyrowave::policy::framing_e::records;
  std::size_t pyrowave_frame_header_bytes = pyrowave::protocol::FRAME_HEADER_BYTES;
  std::size_t pyrowave_min_parity_shards = 2;
};
namespace video {
using config_t = ::config_t;
enum class colorspace_e { rec601, rec709, bt2020sdr, bt2020 };
struct sunshine_colorspace_t { colorspace_e colorspace; bool full_range; unsigned bit_depth; };
''' + colorspace + r'''
}
using video::colorspace_from_client_config;
using video::sunshine_colorspace_t;
using video::consumer_is_pyrowave;
using video::capture_source_e;
namespace platf {
struct img_t { int capture_id; };
int active = 0, peak_active = 0, generations = 0;
struct LUID { std::uint32_t LowPart; std::int32_t HighPart; };
std::atomic_bool locked = false;
bool is_lock_screen_active() { return locked; }
bool adapter_luid_equal(const LUID &a, const LUID &b) {
  return a.HighPart == b.HighPart && a.LowPart == b.LowPart;
}
enum class adapter_resolution_status_e { unknown, resolved, not_found, ambiguous };
struct adapter_resolution_t {
  std::optional<LUID> luid;
  std::string pnp_id {};
  adapter_resolution_status_e status = adapter_resolution_status_e::resolved;
  std::string description;
  explicit operator bool() const { return luid.has_value(); }
};
std::map<std::string, int> output_owners {{"requested-output", 0}};
std::map<std::string, int> configured_adapters;
std::map<int, std::string> adapter_descriptions {{1, "AMD"}, {2, "NVIDIA"}, {3, "AMD"}};
std::map<int, std::string> persistent_ids;
auto missing_identity_status = adapter_resolution_status_e::unknown;
std::string opened_output;
int unavailable_owner_lookups = 0;
auto unavailable_owner_status = adapter_resolution_status_e::unknown;
int fail_matching_opens = 0;
std::map<std::string, int> native_attempts;
std::string transient_failure_output;
std::string failed_output;
std::function<void()> before_native_open;
std::function<void()> before_matching_native_open;
std::optional<int> next_native_adapter;
adapter_resolution_t resolve_output_adapter(const std::string &output) {
  if (unavailable_owner_lookups > 0) {
    --unavailable_owner_lookups;
    return {std::nullopt, {}, unavailable_owner_status};
  }
  const auto found = output_owners.find(output);
  if (found == output_owners.end()) return {std::nullopt, {}, adapter_resolution_status_e::not_found};
  return {LUID {static_cast<std::uint32_t>(found->second), 0}, persistent_ids[found->second], adapter_resolution_status_e::resolved,
          adapter_descriptions[found->second]};
}
static bool miss_renderer_once;
adapter_resolution_t resolve_adapter(const std::string &name, const std::string &pnp) {
  if (std::exchange(miss_renderer_once, false)) return {std::nullopt, {}, adapter_resolution_status_e::unknown};
  const auto found = configured_adapters.find(pnp.empty() ? name : pnp);
  if (found == configured_adapters.end()) return {std::nullopt, {}, missing_identity_status};
  return {LUID {static_cast<std::uint32_t>(found->second), 0}, persistent_ids[found->second],
          adapter_resolution_status_e::resolved, adapter_descriptions[found->second]};
}
std::string confirmed_adapter_pnp_id(const LUID &luid) {
  const auto id = persistent_ids[luid.LowPart];
  if (id.empty()) return {};
  const auto it = configured_adapters.find(id);
  return it != configured_adapters.end() && it->second == static_cast<int>(luid.LowPart) ? id : std::string {};
}
DXGI_RATIONAL desktop_refresh {0, 1};
int desktop_refresh_rounded = 0;
bool codec_supported = true;
struct display_t {
  int adapter = 0;
  int width = 1920, height = 1080;
  std::uint64_t recovery_capture_instance = 0;
  std::string verified_capture_adapter_pnp_id;
  bool stable_images;
  bool is_hdr() const { return true; }
  auto alloc_img() const { return std::make_shared<img_t>(); }
  int dummy_img(img_t *img) const { img->capture_id = adapter; return 0; }
  auto capture_adapter_id() const { return std::optional {adapter_id_t {0, static_cast<std::uint32_t>(adapter)}}; }
  bool is_codec_supported(const std::string &, const config_t &) const { return codec_supported; }
  int client_frame_rate = 0;
  DXGI_RATIONAL client_frame_rate_strict {0, 0};
  DXGI_RATIONAL display_refresh_rate {0, 1};
  int display_refresh_rate_rounded = 0;
  explicit display_t(const config_t &config): stable_images(config.shared_capture_pyrowave) {
    display_refresh_rate = desktop_refresh;
    display_refresh_rate_rounded = desktop_refresh_rounded;
''' + rate_init + r'''
    ++active; peak_active = std::max(peak_active, active); ++generations;
  }
  ~display_t() { --active; }
  void request_refresh() {}
  DXGI_RATIONAL rate() {
''' + rate_adjust + r'''
    return adjust_client_frame_rate();
  }
};
namespace dxgi { using display_base_t = display_t; }
''' + display_factory + r'''
  // Fake the native exact-output and adapter filters at the driver boundary.
  if (auto hook = std::exchange(before_native_open, {})) hook();
  ++native_attempts[display_name];
  if (display_name == transient_failure_output) {
    transient_failure_output.clear();
    return {};
  }
  const auto owner = output_owners.find(display_name);
  if (display_name == failed_output || owner == output_owners.end() ||
      (required_adapter_luid && required_adapter_luid->LowPart != owner->second)) return {};
  if (fail_matching_opens && display_name == "requested-output") {
    --fail_matching_opens;
    return {};
  }
  if (auto hook = std::exchange(before_matching_native_open, {})) hook();
  opened_output = display_name;
  auto display = std::make_shared<display_t>(config);
  display->adapter = std::exchange(next_native_adapter, std::nullopt).value_or(owner->second);
  return confirm_native_adapter(std::move(display));
}
}
namespace display_device {
std::map<std::string, std::string> active_devices {{"virtual-device", "requested-output"}, {"panel-device", "panel"}};
std::map<std::string, int> source_adapters;
int unrelated_name_failures = 0;
int forward_name_failures = 0;
std::optional<std::string> active_display_name_for_device_id(const std::string &device) {
  if (device == "panel-device" && forward_name_failures > 0) {
    --forward_name_failures;
    return std::nullopt;
  }
  const auto found = active_devices.find(device);
  if (found == active_devices.end()) return std::nullopt;
  return found->second;
}
enum class DisplayRecoveryBehavior { Skip };
struct DisplayRecoveryBehaviorGuard { explicit DisplayRecoveryBehaviorGuard(DisplayRecoveryBehavior) {} };
enum class DeviceEnumerationDetail { Minimal };
struct device_t {
  std::string m_device_id, m_display_name, m_monitor_device_path, m_friendly_name;
  std::optional<int> m_edid;
  bool managed;
  bool m_info = true;
};
const std::string virtual_uuid = "{abcdef01-1234-5678-abcd-123456789abc}";
auto enumerate_devices() {
  std::vector<device_t> devices;
  for (const auto &[id, name] : active_devices) {
    devices.push_back({id, name, id, "display", 1,
                       id == virtual_uuid || id == "virtual-device" || id == "permanent-device"});
  }
  return devices;
}
bool fail_next_reverse_lookup = false;
int empty_reverse_lookups = 0;
int missing_panel_names = 0;
int missing_device_ids = 0;
std::string_view omitted_ccd_path;
int ccd_omissions = 0;
std::function<void()> after_ccd_snapshot;
bool duplicate_clone_id = false;
std::string_view final_panel_conflict;
bool inventory_available() {
  if (std::exchange(fail_next_reverse_lookup, false)) return false;
  if (empty_reverse_lookups <= 0) return true;
  --empty_reverse_lookups;
  return false;
}
enum class QueryType { Active };
struct active_path_t {
  struct {
    struct { std::uint32_t LowPart; std::int32_t HighPart; } adapterId;
    std::uint32_t id;
  } sourceInfo;
  std::string name, device_id;
};
struct path_data_t { std::vector<active_path_t> m_paths; };
struct WinApiLayer {
  std::optional<path_data_t> queryDisplayConfig(QueryType) {
    if (!inventory_available()) return std::nullopt;
    static std::map<std::string, std::uint32_t> source_ids;
    path_data_t topology;
    const bool omit_path = ccd_omissions > 0;
    if (omit_path) --ccd_omissions;
    for (const auto &[id, name] : active_devices) {
      if (omit_path && (id == omitted_ccd_path || name == omitted_ccd_path)) continue;
      const auto adapter = source_adapters.contains(name) ? source_adapters.at(name) : platf::output_owners.at(name);
      const auto source = source_ids.try_emplace(id == "another-panel" ? id : name, source_ids.size()).first->second;
      topology.m_paths.push_back({{{static_cast<std::uint32_t>(adapter), 0}, source}, name, id});
    }
    if (auto hook = std::exchange(after_ccd_snapshot, {})) hook();
    return topology;
  }
  std::string getDisplayName(const active_path_t &path) {
    if (path.device_id == "virtual-device" && unrelated_name_failures > 0) {
      --unrelated_name_failures;
      return {};
    }
    return path.name;
  }
  std::string getDeviceId(const active_path_t &path) {
    if (path.device_id == "clone-target" && std::exchange(duplicate_clone_id, false)) return virtual_uuid;
    if ((path.device_id == "clone-target" || path.device_id == "panel-device") && missing_device_ids > 0) {
      --missing_device_ids;
      return {};
    }
    return path.device_id;
  }
};
struct WinDisplayDevice {
  explicit WinDisplayDevice(std::shared_ptr<WinApiLayer>) {}
  std::vector<device_t> enumAvailableDevices(DeviceEnumerationDetail) {
    if (!inventory_available()) return {};
    auto devices = enumerate_devices();
    if (missing_panel_names > 0) {
      --missing_panel_names;
      for (auto &device : devices) {
        if (device.m_device_id == "panel-device") device.m_display_name.clear();
      }
    }
    if (const auto conflict = std::exchange(final_panel_conflict, {}); !conflict.empty()) {
      for (auto &device : devices) {
        if (conflict == "duplicate" && device.m_device_id == "virtual-device") device.m_display_name = "panel";
        if (conflict == "reassigned" && device.m_device_id == "panel-device") device.m_device_id = "replacement-panel";
      }
    }
    return devices;
  }
};
''' + device_lookup + r'''
}
namespace platf::display_helper {
struct Coordinator {
  static Coordinator &instance() { static Coordinator coordinator; return coordinator; }
  int enumerations = 0, fail_on_enumeration = 0, empty_on_enumeration = 0, unavailable_inventories = 0;
  std::function<void()> after_enumeration;
  std::optional<std::vector<display_device::device_t>> enumerate_devices(display_device::DeviceEnumerationDetail) {
    if (++enumerations == fail_on_enumeration) return std::nullopt;
    if (enumerations == empty_on_enumeration) return std::vector<display_device::device_t> {};
    if (unavailable_inventories > 0) {
      --unavailable_inventories;
      return std::nullopt;
    }
    auto devices = display_device::enumerate_devices();
    if (auto callback = std::exchange(after_enumeration, {})) callback();
    return devices;
  }
};
}
''' + driver_test + r'''
namespace VDISPLAY {
bool is_virtual_display_selection(const std::string &) { return false; }
bool has_active_physical_display() { return true; }
}
namespace mail {
constexpr char switch_display[] = "switch";
constexpr char recover_capture_display[] = "recover";
constexpr char video_packets[] = "video";
struct manager_t {
  std::shared_ptr<safe::event_t<int>> restart;
  std::shared_ptr<safe::event_t<std::string>> recovery;
  template<class T> auto event(const char *) {
    if constexpr (std::is_same_v<T, int>) return restart;
    else return recovery;
  }
} manager;
auto *man = &manager;
}
namespace display_helper_integration {
bool has_pending_apply() { return false; }
bool apply_pending_if_ready(const std::function<bool()> &) { return false; }
}
namespace config {
using runtime_output_override_lease_t = std::uint64_t;
''' + output_recovery_type + r'''
std::shared_mutex g_output_override_mutex;
auto &g_runtime_output_name_override = output_override;
std::optional<std::string> g_deferred_virtual_output_name_override;
std::uint64_t g_runtime_output_override_lease = 0, g_deferred_virtual_output_override_lease = 0;
std::uint64_t g_next_runtime_output_override_lease = 0;
std::uint64_t g_runtime_output_recovery_lease = 0;
std::optional<display_device::active_display_source_t> g_deferred_virtual_output_source;
std::counting_semaphore<> reapply_idle {0};
struct reapply_wake_t {
  std::condition_variable cv;
  template<class Predicate>
  void wait_for(std::unique_lock<std::mutex> &lock, std::chrono::steady_clock::duration delay, Predicate ready) {
    if (delay == 24h && !ready()) reapply_idle.release();
    cv.wait_for(lock, delay, ready);
  }
  void notify_all() { cv.notify_all(); }
};
''' + reapply_worker + r'''
bool use_reapply_worker = false;
void schedule_deferred_virtual_output_reapply() {
  if (use_reapply_worker) schedule_reapply_worker();
}
''' + publish_override + r'''
auto set_runtime_output_name_override_with_lease(std::string output) {
  return set_runtime_output_name_override_impl(std::move(output));
}
bool reapply_on_unlock() {
  while (g_deferred_virtual_output_name_override) {
''' + reapply + r'''
    return applied;
  }
  return false;
}
}
platf::adapter_id_t adapter_id_from_luid(const platf::LUID &luid) {
  return {luid.HighPart, luid.LowPart};
}
namespace mail {
auto process_shutdown_event() { return std::shared_ptr<safe::signal_t> {}; }
}
namespace nvhttp {
std::mutex &stream_lifecycle_mutex() {
  static std::mutex mutex;
  return mutex;
}
}
namespace capture_recovery = video::capture_recovery;
namespace display_helper_integration {
int ms_since_last_apply() { return 5000; }
std::optional<std::chrono::milliseconds> remaining_stream_start_budget() { return {}; }
std::optional<std::vector<display_device::device_t>> enumerate_devices(display_device::DeviceEnumerationDetail) {
  return display_device::enumerate_devices();
}
}
''' + reset_display + r'''
using LUID = platf::LUID;
using encoder_probe_adapter_hint_lease_t = unsigned;
struct {
  std::mutex mutex;
  std::optional<LUID> pending_virtual_display_adapter_hint;
  std::optional<platf::adapter_id_t> verified_adapter, original_probe_adapter, recovered_adapter, recovery_origin;
  std::optional<platf::adapter_id_t> published_replacement, published_replacement_demand, pending_return_adapter;
  std::string published_replacement_pnp_id, pending_return_pnp_id;
  std::vector<std::pair<std::string, std::weak_ptr<platf::adapter_id_t>>> admitted_renderers;
  ''' + renderer_state + r'''
  std::shared_ptr<const std::function<bool()>> pending_return;
  std::shared_ptr<platf::adapter_id_t> verified_renderer, recovered_renderer;
  unsigned pending_virtual_display_adapter_hint_lease = 1;
  bool capture_adapter_handoff_pending = true;
} probe_cache;
auto &encoder_probe_cache_state() { return probe_cache; }
''' + handoff + r'''
namespace video { using ::capture_adapter_handoff_pending; }
namespace remote_session { enum class role_e { game, input }; }
namespace rtsp_stream {
struct launch_session_t {
  remote_session::role_e role = remote_session::role_e::game;
  bool input_h264_only = false;
};
struct {
  bool session_raise(std::shared_ptr<launch_session_t>) { return true; }
} server;
''' + rtsp_admission + r'''
}
std::function<void()> notify_webrtc_recreation(std::string device_id) {
  struct { std::optional<std::string> device_id; } result {std::move(device_id)};
  struct { std::string virtual_display_device_id; } session;
  auto *recovery_session = &session;
  const auto cancelled = [] { return false; };
  std::optional<config::runtime_output_override_lease_t> recovery_output_override_lease;
''' + recovery_publication + '\n' + recovery_restart + r'''
  return {};
}
using image_event_t = safe::event_t<std::shared_ptr<platf::img_t>>;
struct formats_t { platf::mem_type_e dev_type = platf::mem_type_e::dxgi; };
struct encoder_t {
  enum { REF_FRAMES_RESTRICT };
  using codec_flags_t = int;
  formats_t *platform_formats;
  int native_adapter = 0;
  int flags = 0;
  struct codec_t {
    std::string name;
    int capability_flags() const { return 0; }
    bool operator[](int) const { return false; }
  };
  codec_t codec_from_config(const config_t &) const { return {"av1"}; }
};
formats_t amf_formats;
encoder_t amdvce_experimental {&amf_formats}, amdvce_ffmpeg {&amf_formats};
encoder_t nvenc {&amf_formats};
encoder_t::codec_t session_codec_flags(const encoder_t &encoder, const config_t &config) {
  return encoder.codec_from_config(config);
}
std::atomic_bool native_amf_probe_retry_allowed {false};
struct { bool is_quarantined() const { return unsafe; } bool unsafe = false; } native_amf_lifecycle_gate;
enum class amf_result { success, encoder_init, device_setup, unsupported, unsafe };
amf_result native_amf_result = amf_result::success;
int native_amf_attempts = 0, legacy_amf_attempts = 0, validated_amf_codec = -1;
bool legacy_amf_succeeds = true;
std::set<int> compatible_adapters;
int validated_adapter = 0;
std::mutex encode_session_teardown_mutex;
using initialization_cancel_t = std::function<bool()>;
constexpr int OWNER_THREAD_TEARDOWN = 1;
int nvenc_initializations = 0, nvenc_cleanups = 0, nvenc_failures = 0;
bool nvenc_device_available = true, nvenc_cleanup_succeeds = true, nvenc_produces_idr = true;
std::function<void()> during_failed_init;
namespace platf {
struct encode_device_t { virtual ~encode_device_t() = default; };
struct avcodec_encode_device_t: encode_device_t {};
struct amf_encode_device_t: encode_device_t {};
struct nvenc_encode_device_t: encode_device_t {
  int colorspace = 0;
  bool init_encoder(const config_t &, int) {
    ++nvenc_initializations;
    if (nvenc_failures == 0) return true;
    --nvenc_failures;
    if (during_failed_init) during_failed_init();
    return false;
  }
  bool prepare_to_destroy() {
    ++nvenc_cleanups;
    return nvenc_cleanup_succeeds;
  }
};
}
struct encode_session_t {
  virtual ~encode_session_t() = default;
  int convert(platf::img_t &) { return 0; }
  void request_idr_frame() {}
};
struct nvenc_encode_session_t: encode_session_t {
  explicit nvenc_encode_session_t(std::unique_ptr<platf::nvenc_encode_device_t> device): device(std::move(device)) {}
  std::unique_ptr<platf::nvenc_encode_device_t> device;
};
struct amf_encode_session_t: encode_session_t {};
std::unique_ptr<encode_session_t> make_avcodec_encode_session(
    platf::display_t *, const encoder_t &, const config_t &, int, int,
    std::unique_ptr<platf::avcodec_encode_device_t>, std::optional<int>) { return {}; }
std::unique_ptr<encode_session_t> make_amf_encode_session(
    const config_t &, std::unique_ptr<platf::amf_encode_device_t>, std::chrono::steady_clock::time_point,
    const initialization_cancel_t &, bool &, bool &, amf::lifecycle::initialization_failure_e &) { return {}; }
struct legacy_bundle_t { std::unique_ptr<encode_session_t> session; };
std::optional<legacy_bundle_t> make_legacy_amf_session_bounded(
    const std::shared_ptr<platf::display_t> &, const config_t &, int, int, std::chrono::steady_clock::time_point,
    const initialization_cancel_t &, bool &, bool &, std::optional<sunshine_colorspace_t>, std::nullptr_t, int) { return {}; }
std::unique_ptr<platf::encode_device_t> make_encode_device(platf::display_t &, const encoder_t &, const config_t &) {
  if (!nvenc_device_available) return {};
  return std::make_unique<platf::nvenc_encode_device_t>();
}
void destroy_encode_session_bounded(std::unique_ptr<encode_session_t> &session, std::string_view) { session.reset(); }
void destroy_legacy_amf_session_bounded(std::unique_ptr<encode_session_t> &, std::string_view) {}
struct packet_raw_t { virtual ~packet_raw_t() = default; bool is_idr() const { return nvenc_produces_idr; } };
struct packet_raw_avcodec: packet_raw_t { int av_packet; };
using packet_t = std::unique_ptr<packet_raw_t>;
constexpr int AV_CODEC_ID_H265 = 1, AV_CODEC_ID_H264 = 2;
namespace cbs { bool validate_sps(int, int) { return true; } }
int encode(int64_t, encode_session_t &, safe::mail_raw_t::queue_t<packet_t> &packets, void *,
           std::optional<int>, std::optional<int>) {
  packets->raise(std::make_unique<packet_raw_t>());
  return 0;
}
''' + nvenc_validation + r'''
namespace pyrowave::host {
''' + pyrowave_params + r'''
struct encoder_t { virtual ~encoder_t() = default; };
std::set<int> compatible_adapters;
int validated_adapter = 0;
session_params_t validated_params;
struct encoder_impl_t: encoder_t {
  bool initialize(platf::img_t &image) {
    validated_adapter = image.capture_id;
    return compatible_adapters.contains(validated_adapter);
  }
};
auto make_encoder_impl(const session_params_t &params, const std::shared_ptr<platf::display_t> &) {
  validated_params = params;
  return std::make_unique<encoder_impl_t>();
}
''' + pyrowave_probe + r'''
}
int validate_config(std::shared_ptr<platf::display_t> disp, const encoder_t &encoder, const config_t &config,
                    safe::signal_t *shutdown, int flags, bool &amf_retry, bool *amf_init_failed = nullptr,
                    const std::function<bool()> &capture_cancelled = {}) {
  validated_adapter = disp->adapter;
  if (&encoder == &nvenc) {
    return validate_nvenc_config(disp, encoder, config, shutdown, flags, amf_retry, amf_init_failed''' + nvenc_cancel_arg + r''');
  }
  if (&encoder == &amdvce_experimental) {
    ++native_amf_attempts;
    validated_amf_codec = config.videoFormat;
    amf_retry = config.videoFormat == 0 && native_amf_result == amf_result::encoder_init;
    if (amf_init_failed) *amf_init_failed = native_amf_result == amf_result::encoder_init ||
                                          native_amf_result == amf_result::unsafe;
    native_amf_lifecycle_gate.unsafe = native_amf_result == amf_result::unsafe;
    return native_amf_result == amf_result::success ? 0 : -1;
  }
  if (&encoder == &amdvce_ffmpeg) {
    ++legacy_amf_attempts;
    validated_amf_codec = config.videoFormat;
    return legacy_amf_succeeds && !native_amf_lifecycle_gate.unsafe ? 0 : -1;
  }
  return (config.videoFormat == 2 && compatible_adapters.contains(disp->adapter)) ||
         (config.videoFormat == 0 && encoder.native_adapter == disp->adapter) ? 0 : -1;
}
''' + validation + r'''
std::string adapter_cache_identity(const platf::adapter_id_t &adapter) { return std::to_string(adapter.low_part); }
struct probe_target_t {
  std::string display_name;
  std::optional<platf::adapter_id_t> required_adapter;
  struct { std::string identity, source; bool resolved; } adapter_identity;
};
formats_t reprobe_formats;
encoder_t reprobed_encoder {&reprobe_formats};
auto *chosen_encoder = &reprobed_encoder;
int reprobed_adapter = 0;
std::function<void()> during_probe;
bool probe_selects_nvenc = false;
std::optional<int> probe_encoders_impl(safe::signal_t *, const probe_target_t *target,
                                      const std::function<bool()> &can_publish = {}) {
  reprobed_adapter = target->required_adapter->low_part;
  if (auto hook = std::exchange(during_probe, {})) hook();
  if (can_publish && !can_publish()) return std::nullopt;
  chosen_encoder = probe_selects_nvenc ? &nvenc : &reprobed_encoder;
  chosen_encoder->native_adapter = reprobed_adapter;
  return 0;
}
void wait_before_display_retry(std::size_t &failures) { ++failures; }
bool refresh_displays(platf::mem_type_e, std::vector<std::string> &, int &index,
                      const std::optional<std::string> &, std::size_t, const config_t *) {
  // The refreshed list in each scenario puts the current virtual output first.
  index = 0;
  return true;
}
bool ensure_virtual_display_ready(const std::vector<std::string> &names, int &, bool) { return !names.empty(); }
std::shared_ptr<platf::display_t> make_black_display(const config_t &) { return {}; }
constexpr auto recovery_time = capture_recovery::confirmation_t::clock::time_point {};
''' + observe_frame + r'''
struct capture_ctx_t {
  std::shared_ptr<image_event_t> images;
  config_t config;
  std::shared_ptr<std::atomic_bool> amf_uses_legacy = std::make_shared<std::atomic_bool>(false);
};
using video::capture_config_for_consumers;
using video::same_capture_pacing;
using video::same_capture_demand;
using video::await_capture_config;
int failures = 0;
void check(bool value, std::string_view label) {
  if (!value) { ++failures; std::cerr << "FAIL: " << label << '\n'; }
}
struct run_t {
  std::vector<capture_ctx_t> capture_ctxs;
  std::shared_ptr<safe::queue_t<capture_ctx_t>> capture_ctx_queue = std::make_shared<safe::queue_t<capture_ctx_t>>(30);
  std::shared_ptr<platf::display_t> disp;
  config_t producer_config {};
  formats_t formats;
  encoder_t encoder {&formats};
  const encoder_t *capture_encoder = &encoder;
  std::optional<display_device::active_display_source_t> switched_source;
  bool rebound_startup_adapter = false;
  bool using_deferred_recovery_fallback = false;
  std::vector<std::string> display_names {"requested-output"};
  int display_p = 0;
  bool event_driven_capture;
  bool artificial_reinit = false;
  video::policy::capture_selection_e manual_switch_selection;
  auto add(int fps, int x100 = 0, std::optional<int> adapter = std::nullopt,
           video::capture_source_e source = video::capture_source_e::active_output,
           bool automatic_hardware = false, std::string pnp_id = {}, int codec = 2, bool deferred = false) {
    auto images = std::make_shared<image_event_t>();
    config_t config {fps, x100, fps * 1000};
    if (adapter) {
      config.required_capture_adapter = platf::adapter_id_t {0, static_cast<std::uint32_t>(*adapter)};
      config.required_capture_adapter_pnp_id = pnp_id.empty() ? config::video.adapter_pnp_id : pnp_id;
    }
    if (automatic_hardware) {
      config.capture_adapter_hint_lease = 1;
      config.videoFormat = codec;
    }
    config.capture_source = source;
    config.deferred_virtual_capture = deferred;
    if (capture_ctxs.empty() && !disp) capture_ctxs.push_back({images, config});
    else check(capture_ctx_queue->try_raise(capture_ctx_t {images, config}), "admit consumer");
    return images;
  }
  explicit run_t(bool event_driven, DXGI_RATIONAL refresh = {0, 1}, int rounded = 0): event_driven_capture(event_driven) {
    check(platf::active == 0, "previous producer released");
    probe_cache.capture_adapter_handoff_pending = true;
    platf::peak_active = 0; platf::generations = 0;
    platf::desktop_refresh = refresh; platf::desktop_refresh_rounded = rounded;
  }
''' + pacing_method + r'''
  void start(std::size_t startup_attempts = 1) {
    std::size_t display_retry_failures = 0;
''' + switch_policy + shared_helpers + initial + r'''
  }
  void recreate(int reinit_attempts = 2) {
    std::size_t display_retry_failures = 0;
''' + (shared_helpers or switch_helper) + retry + r'''
  }
  std::string switched_output;
  platf::adapter_resolution_t switched_adapter;
  std::shared_ptr<safe::event_t<int>> switch_display_event = std::make_shared<safe::event_t<int>>();
  std::uint64_t switch_display_generation = 0;
  std::optional<std::string> pending_switch_output;
  std::shared_ptr<safe::event_t<std::string>> recover_capture_display_event = std::make_shared<safe::event_t<std::string>>();
  std::uint64_t recover_capture_display_generation = 0;
  config::runtime_output_override_lease_t handled_recovery_lease = 0;
  std::optional<config::runtime_output_recovery_t> required_reopen;
  bool tick() {
''' + callback + r'''
    auto img = std::make_shared<platf::img_t>(platf::img_t {platf::generations});
    const bool continued = push_captured_image_callback(std::move(img), true);
    if (artificial_reinit) {
      check(!continued, "demand change leaves capture before recreation");
      recreate();
      artificial_reinit = false;
    }
    return continued;
  }
  bool at(unsigned n, unsigned d = 1) {
    const auto actual = disp->rate();
    return std::uint64_t(actual.Numerator) * d == std::uint64_t(n) * actual.Denominator;
  }
  int distinct_capture_ids(int simulated_packets) {
    const auto rate = disp->rate();
    std::set<std::uint64_t> ids;
    std::set<std::uint64_t> capture_timestamps_ns;
    for (int i = 0; i < simulated_packets; ++i) {
      // Sample at packet-interval midpoints. Repeated packets keep the previous
      // capture ID/timestamp; their count cannot establish fresh-source cadence.
      const auto capture_id = std::uint64_t(2 * i + 1) * rate.Numerator / (2ULL * simulated_packets * rate.Denominator);
      ids.insert(capture_id);
      capture_timestamps_ns.insert(capture_id * 1000000000ULL * rate.Denominator / rate.Numerator);
    }
    check(ids.size() == capture_timestamps_ns.size(), "fresh capture IDs and timestamps agree independently of packet count");
    return static_cast<int>(ids.size());
  }
};
void check_retained_output(bool clone, std::string_view scenario = {}) {
  constexpr int primary = 2, renderer = 4, replacement_renderer = 5;
  for (const std::string_view mode : {"healthy", "transient", "missing", "changed", "wrong-native", "restart"}) {
    const bool restart = mode == "restart" || (clone && mode == "transient");
    if (scenario == "healthy" && mode != "healthy") continue;
    if (scenario == "boundary" && (mode == "healthy" || mode == "transient")) continue;
    run_t run(true);
    // The retained output must win over the other usable primary only if
    // its exact identity still holds while the virtual replacement is deferred.
    platf::locked = true;
    config::output_override.reset();
    run.display_names = {"requested-output", "panel"};
    platf::output_owners = {{"requested-output", primary}, {"panel", renderer}};
    platf::persistent_ids = {{renderer, "renderer-pnp"}};
    platf::configured_adapters = {{"renderer-pnp", renderer}};
    compatible_adapters = {primary, renderer, replacement_renderer};
    if (clone) {
      display_device::active_devices["clone-target"] = "panel";
      display_device::source_adapters["panel"] = 7;
    }
    auto client = run.add(60, 0, primary, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel" && run.disp->adapter == renderer,
          "Manually select the original exact output");
    display_device::active_devices[display_device::virtual_uuid] = "deferred-virtual";
    platf::output_owners["deferred-virtual"] = renderer;
    const auto deferred = config::set_runtime_output_name_override_with_lease(display_device::virtual_uuid);
    check(config::runtime_output_override_is_deferred(deferred) && !config::output_override,
          "The replacement is deferred while the manually selected output is still available");
    platf::native_attempts.clear();

    if (mode == "wrong-native") {
      platf::next_native_adapter = replacement_renderer;
    } else if (restart || (clone && mode != "healthy")) {
      platf::output_owners["panel"] = replacement_renderer;
      platf::persistent_ids = {{replacement_renderer, mode == "missing" ? "foreign-pnp" : "renderer-pnp"}};
      if (mode != "missing") platf::configured_adapters["renderer-pnp"] = replacement_renderer;
      if (mode == "changed") {
        // CCD changes after the renderer has successfully opened.
        platf::before_matching_native_open = [] {
          display_device::active_devices.erase("clone-target");
          display_device::active_devices["replacement-target"] = "panel";
        };
      }
    } else if (!clone) {
      display_device::forward_name_failures = mode == "transient" ? 1 : mode == "missing" ? 2 : 0;
      if (mode == "changed") display_device::final_panel_conflict = "reassigned";
    }

    run.recreate(4);
    const bool keeps_panel = restart || mode == "healthy" || mode == "transient";
    const int expected = keeps_panel ? (restart ? replacement_renderer : renderer) : primary;
    const bool correct_output = clone && mode == "missing" ? !run.disp :
      run.disp && run.disp->adapter == expected && platf::opened_output == (keeps_panel ? "panel" : "requested-output");
    check(correct_output,
          "Retain only the verified exact output through " + std::string(mode));
    if (restart) {
      check(run.switched_adapter.luid && run.switched_adapter.luid->LowPart == replacement_renderer,
            "Commit the verified replacement renderer for the next reopen");
      platf::configured_adapters.erase("renderer-pnp");
      run.recreate();
      check(run.disp && run.disp->adapter == replacement_renderer, "The refreshed renderer is reusable");
    }
    display_device::active_devices.erase("clone-target");
    display_device::active_devices.erase("replacement-target");
    display_device::active_devices.erase(display_device::virtual_uuid);
    display_device::source_adapters.erase("panel");
    config::set_runtime_output_name_override_impl(std::nullopt);
  }
}

void check_managed_inventory(std::string_view scenario = {}) {
  constexpr int physical = 1, renderer = 2;
  for (const bool sunshine : {true, false}) {
    for (const int outages : {0, 1, 2}) {
      if (scenario == "healthy" && outages != 0) continue;
      if (scenario == "boundary" && outages != 2) continue;
      run_t run(true);
      const std::string gdi = R"(\\.\DISPLAY12)";
      VDISPLAY::sunshine_driver = sunshine;
      display_device::active_devices[display_device::virtual_uuid] = gdi;
      display_device::active_devices["clone-target"] = gdi;
      display_device::source_adapters[gdi] = 7;
      platf::output_owners = {{"panel", physical}, {gdi, renderer}, {"requested-output", renderer}};
      platf::locked = true;
      run.display_names = {"panel", gdi};
      config::set_runtime_output_name_override_with_lease(gdi);
      auto client = run.add(60, 0, std::nullopt, capture_source_e::active_output, true, {}, 0, true);
      run.start();
      platf::locked = false;
      check(config::reapply_on_unlock(), "Publish the confirmed deferred clone");
      run.display_names = {gdi, "panel"};
      run.recreate(5);
      platf::output_owners["panel"] = renderer;
      run.switch_display_event->raise(1);
      run.recreate();
      check(run.disp && platf::opened_output == "panel", "Start the manual return from the panel");
      platf::native_attempts.clear();
      auto &coordinator = platf::display_helper::Coordinator::instance();
      const auto enumerations = coordinator.enumerations;
      coordinator.unavailable_inventories = outages;
      run.switch_display_event->raise(0);
      run.recreate();
      check(run.disp && platf::opened_output == (outages < 2 ? gdi : "panel") &&
              platf::native_attempts[gdi] == (outages < 2 ? 1 : 0),
            "A one-shot managed-display outage must not consume a valid switch");
      check(coordinator.enumerations - enumerations == (outages ? 2 : 1), "Managed ownership recheck is bounded");
      coordinator.unavailable_inventories = 0;
      config::set_runtime_output_name_override_impl(std::nullopt);
      display_device::active_devices.erase(display_device::virtual_uuid);
      display_device::active_devices.erase("clone-target");
      display_device::source_adapters.erase(gdi);
    }
  }
}

void check_recovered_panel_binding(bool returns_to_published_output, int shortcut = 0) {
  constexpr int amd = 1, nvidia = 2, new_amd = 3;
  auto &owners = platf::output_owners;
  for (const bool associated : {true, false}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    owners["requested-output"] = nvidia;
    owners["panel"] = associated ? nvidia : amd;
    platf::persistent_ids.clear();
    probe_cache.verified_adapter = platf::adapter_id_t {0, nvidia};
    probe_cache.recovered_adapter.reset();
    probe_cache.recovery_origin.reset();
    compatible_adapters = {amd, new_amd};
    const bool restarted = (shortcut == 16 || shortcut == 19 || shortcut == 22) && associated;
    const bool migrated = (shortcut == 20 || shortcut == 21) && associated;
    const int returned = restarted && shortcut != 16 ? 5 : nvidia;
    const int original = (restarted || migrated) ? 4 : nvidia;
    probe_cache.original_probe_adapter = platf::adapter_id_t {0, static_cast<std::uint32_t>(original)};
    if (restarted || migrated) {
      compatible_adapters.insert(nvidia);
      owners["requested-output"] = original;
      probe_cache.verified_adapter = probe_cache.original_probe_adapter;
      if (restarted) platf::configured_adapters["renderer-pnp"] = original;
    }
    auto client = run.add(60, 0, original, capture_source_e::active_output, true, restarted ? "renderer-pnp" : "");
    run.start();
    if (migrated) {
      owners["requested-output"] = nvidia;
      run.recreate();
      check(probe_cache.recovered_adapter == platf::adapter_id_t {0, nvidia}, "Validated replacement is active");
    }
    if (restarted) {
      owners["requested-output"] = nvidia;
      platf::configured_adapters["renderer-pnp"] = nvidia;
      run.recreate();
      check(probe_cache.verified_adapter == platf::adapter_id_t {0, nvidia}, "Persistent renderer confirmed after restart");
    }
    run.switch_display_event->raise(1);
    run.tick();
    check(run.disp && platf::opened_output == "panel" && (migrated || !probe_cache.recovered_adapter),
          "A manual panel switch alone does not rebind private Input");
    owners["panel"] = new_amd;
    validated_adapter = 0;
    run.recreate();
    check(run.disp && run.disp->adapter == new_amd && validated_adapter == new_amd,
          "The same independent panel reopens on a validated renderer without a persistent ID");
    check(associated ? probe_cache.recovered_adapter == platf::adapter_id_t {0, new_amd} : !probe_cache.recovered_adapter,
          "A recovered panel replaces only the corresponding private Input binding");
    if (returns_to_published_output && associated) {
      if (restarted) {
        check(probe_cache.verified_adapter != probe_cache.original_probe_adapter, "New LUID differs from original demand");
        owners["requested-output"] = returned;
        platf::configured_adapters["renderer-pnp"] = returned;
        compatible_adapters.insert(returned);
        if (shortcut == 22) run.switch_display_event->raise(0);
      } else if (migrated) {
        if (shortcut == 21) run.switch_display_event->raise(0);
      } else if (shortcut == 17 || shortcut == 18) {
        display_device::active_devices["clone-target"] = "requested-output";
        display_device::omitted_ccd_path = shortcut == 17 ? "virtual-device" : "clone-target";
        display_device::after_ccd_snapshot = [] {
          display_device::ccd_omissions = 1;
          display_device::after_ccd_snapshot = [] { display_device::empty_reverse_lookups = 2; };
        };
      } else if (shortcut == 8 || shortcut == 9) {
        display_device::empty_reverse_lookups = shortcut == 8 ? 4 : 8;
      } else if (shortcut >= 6) {
        if (shortcut >= 10) display_device::empty_reverse_lookups = 2;
        display_device::active_devices["clone-target"] = "requested-output";
        display_device::omitted_ccd_path = shortcut % 2 == 0 ? "virtual-device" : "clone-target";
        display_device::ccd_omissions = shortcut >= 14 ? 2 : 1;
        if (shortcut == 12 || shortcut == 13) {
          display_device::after_ccd_snapshot = [] { display_device::empty_reverse_lookups = 2; };
        }
      } else if (shortcut >= 4) {
        platf::before_matching_native_open = [shortcut] { display_device::empty_reverse_lookups = shortcut == 4 ? 2 : 4; };
      } else if (shortcut == 3) {
        display_device::empty_reverse_lookups = 2;
      } else if (shortcut) {
        compatible_adapters.insert(nvidia);
        run.switch_display_event->raise(0);
        if (shortcut == 2) run.tick();
      }
      display_device::active_devices.erase("panel-device");
      owners.erase("panel");
      run.recreate();
      check(run.disp && platf::opened_output == "requested-output" && run.disp->adapter == returned,
            "Removing the recovered panel returns capture to the published output");
      if (migrated) {
        check(probe_cache.verified_adapter == probe_cache.original_probe_adapter &&
                probe_cache.recovered_adapter == platf::adapter_id_t {0, nvidia},
              "Return restores the replacement without granting full-probe capabilities");
      } else if (shortcut == 5 || shortcut == 9) {
        check(probe_cache.pending_return && probe_cache.recovered_adapter && (*probe_cache.pending_return)(),
              "When CCD recovers, fresh input can verify the same source and lease");
        const auto previous = probe_cache.pending_return;
        bool checked_retirement = false;
        platf::before_native_open = [&] {
          checked_retirement = true;
          check(!probe_cache.pending_return && previous && !(*previous)(),
                "A delayed confirmation cannot publish the retired capture generation");
        };
        run.recreate();
        platf::before_native_open = {};
        check(checked_retirement, "Reinitialization releases the previously confirmed display");
        probe_cache.pending_return.reset();
      } else {
        check(probe_cache.verified_adapter == platf::adapter_id_t {0, static_cast<std::uint32_t>(returned)} &&
                !probe_cache.recovered_adapter && !probe_cache.recovery_origin,
              "Confirmed return to the verified renderer retires the private recovery binding");
      }
      display_device::active_devices.erase("clone-target");
      display_device::omitted_ccd_path = {};
      display_device::active_devices["panel-device"] = "panel";
    }
    probe_cache.recovered_adapter.reset();
    probe_cache.recovery_origin.reset();
    probe_cache.original_probe_adapter.reset();
    probe_cache.published_replacement.reset();
    probe_cache.published_replacement_demand.reset();
    if (restarted) platf::configured_adapters.erase("renderer-pnp");
    compatible_adapters.clear();
  }
}

void check_published_replacement_restart(std::string_view scenario) {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  const bool panel = scenario.starts_with("panel");
  const bool restart = scenario != "panel-control";
  for (const bool native : {false, true}) {
    run_t run(true);
    if (native) run.capture_encoder = &nvenc;
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    auto &owners = platf::output_owners;
    owners["requested-output"] = 4;
    owners["panel"] = 2;
    if (restart) platf::persistent_ids = {{2, "replacement-pnp"}};
    platf::configured_adapters["replacement-pnp"] = 2;
    compatible_adapters = {2, 3, 5, 6};
    probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
    auto client = run.add(60, 0, 4, capture_source_e::active_output, true, "", native ? 0 : 2);
    run.start();
    owners["requested-output"] = 2;
    run.recreate();
    check(run.disp && run.disp->adapter == 2 && probe_cache.recovered_adapter == gpu(2),
          "A compatible published replacement has private format validation pending");
    if (restart) {
      owners["requested-output"] = 5;
      platf::configured_adapters["replacement-pnp"] = 5;
      run.recreate();
      check(run.disp && run.disp->adapter == 5 && probe_cache.recovered_adapter == gpu(5),
            "The first verified persistent restart keeps the replacement usable");
      check(run.capture_ctxs.front().config.required_capture_adapter == gpu(2) &&
              probe_cache.published_replacement == gpu(5),
            "The worker retains its original demand across the persistent restart");
    }
    if (panel) {
      owners["panel"] = restart ? 5 : 2;
      platf::persistent_ids.clear();  // Panel lookup loses the GPU's PnP name.
      run.switch_display_event->raise(1);
      run.tick();
      check(run.disp && platf::opened_output == "panel", "Switch to the independent panel");
      owners["panel"] = 3;
      run.recreate();
      check(run.disp && run.disp->adapter == 3 && probe_cache.recovered_adapter == gpu(3),
            "The same panel migrates to a compatible third GPU");
      owners.erase("panel");
      display_device::active_devices.erase("panel-device");
      if (scenario == "panel-boundary") {
        platf::before_matching_native_open = [] { ++config::g_runtime_output_override_lease; };
      }
      run.recreate();
      const auto reopened = restart ? 5 : 2;
      check(run.disp && platf::opened_output == "requested-output" && run.disp->adapter == reopened,
            "The worker reopens the published output after the panel disappears");
      check(probe_cache.recovered_adapter == gpu(scenario == "panel-boundary" ? 3 : reopened),
            "Only a current published return retires the panel binding");
      display_device::active_devices["panel-device"] = "panel";
      config::g_runtime_output_override_lease = 0;
    } else if (scenario != "single") {
      const bool stale = scenario == "stale-lease";
      if (stale) ++probe_cache.pending_virtual_display_adapter_hint_lease;
      owners["requested-output"] = 6;
      platf::configured_adapters["replacement-pnp"] = 6;
      run.recreate();
      check(run.disp && run.disp->adapter == 6, "The second verified persistent reopen uses the current LUID");
      check(probe_cache.recovered_adapter == gpu(stale ? 5 : 6),
            "The original demand identifies the replacement only under its owning lease");
      if (stale) --probe_cache.pending_virtual_display_adapter_hint_lease;
    }
    check(probe_cache.verified_adapter == gpu(4), "A live replacement does not inherit the completed probe");
    probe_cache.verified_adapter.reset();
    probe_cache.original_probe_adapter.reset();
    probe_cache.recovered_adapter.reset();
    probe_cache.recovery_origin.reset();
    probe_cache.published_replacement.reset();
    probe_cache.published_replacement_demand.reset();
    probe_cache.pending_return.reset();
    platf::configured_adapters.erase("replacement-pnp");
    platf::persistent_ids.clear();
    compatible_adapters.clear();
  }
}

void check_manual_return_before_recovery() {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  for (const auto scenario : {"migrated"sv, "unchanged"sv, "stale-lease"sv, "incompatible"sv}) {
    run_t run(true);
    run.capture_encoder = &nvenc;
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    auto &owners = platf::output_owners;
    owners["requested-output"] = 4;
    owners["panel"] = 2;
    compatible_adapters = {2, 6};
    probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
    probe_cache.recovered_adapter.reset();
    probe_cache.recovery_origin.reset();
    probe_cache.published_replacement.reset();
    probe_cache.published_replacement_demand.reset();
    auto client = run.add(60, 0, 4, capture_source_e::active_output, true, "", 0);
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel" && !probe_cache.recovered_adapter,
          "An independent panel does not replace the published GPU binding");
    owners["requested-output"] = scenario == "unchanged" ? 4 : 6;
    if (scenario == "stale-lease") ++probe_cache.pending_virtual_display_adapter_hint_lease;
    if (scenario == "incompatible") nvenc_device_available = false;
    run.switch_display_event->raise(0);
    run.recreate();
    if (scenario == "migrated") {
      check(run.disp && run.disp->adapter == 6 && platf::opened_output == "requested-output" &&
              probe_cache.verified_adapter == gpu(4) && probe_cache.recovered_adapter == gpu(6) &&
              probe_cache.published_replacement == gpu(6) &&
              probe_cache.published_replacement_demand == gpu(4),
            "A verified manual return records the published replacement for fresh private Input");
      owners["requested-output"] = 7;
      compatible_adapters.insert(7);
      run.recreate();
      check(run.disp && run.disp->adapter == 7 && probe_cache.recovered_adapter == gpu(7),
            "The original capture demand remains eligible after a later published recovery");
    } else if (scenario == "unchanged") {
      check(run.disp && run.disp->adapter == 4 && !probe_cache.recovered_adapter,
            "Returning to the original renderer keeps the completed probe binding");
    } else {
      check(!probe_cache.recovered_adapter && !probe_cache.published_replacement,
            "An incompatible renderer or stale lease cannot change the private binding");
    }
    if (scenario == "stale-lease") --probe_cache.pending_virtual_display_adapter_hint_lease;
    nvenc_device_available = true;
    probe_cache.verified_adapter.reset();
    probe_cache.original_probe_adapter.reset();
    probe_cache.recovered_adapter.reset();
    probe_cache.recovery_origin.reset();
    probe_cache.published_replacement.reset();
    probe_cache.published_replacement_demand.reset();
    compatible_adapters.clear();
  }
}

void check_manual_return_after_recovery() {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  for (const bool superseded : {false, true}) {
    run_t run(true);
    run.capture_encoder = &nvenc;
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    auto &owners = platf::output_owners;
    owners["requested-output"] = 4;
    owners["panel"] = 3;
    compatible_adapters = {2, 3, 6};
    probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
    probe_cache.recovered_adapter.reset();
    probe_cache.published_replacement.reset();
    probe_cache.published_replacement_demand.reset();
    run.add(60, 0, 4, capture_source_e::active_output, true, "", 0);
    run.start();
    owners["requested-output"] = 2;
    run.recreate();
    check(run.disp && run.disp->adapter == 2 && probe_cache.recovered_adapter == gpu(2),
          "Direct recovery confirms the first published replacement");
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel", "The independent panel remains available");
    owners["requested-output"] = 6;
    if (superseded) ++probe_cache.pending_virtual_display_adapter_hint_lease;
    run.switch_display_event->raise(0);
    run.recreate();
    check(run.disp && run.disp->adapter == 6 && platf::opened_output == "requested-output",
          "Native capture validates the manual return");
    check(probe_cache.recovered_adapter == gpu(superseded ? 2 : 6),
          "Only the current lease records the second published replacement for fresh Input");
    if (superseded) --probe_cache.pending_virtual_display_adapter_hint_lease;
    probe_cache.verified_adapter.reset();
    probe_cache.original_probe_adapter.reset();
    probe_cache.recovered_adapter.reset();
    probe_cache.recovery_origin.reset();
    probe_cache.published_replacement.reset();
    probe_cache.published_replacement_demand.reset();
    compatible_adapters.clear();
  }
}

void check_renderer_refresh_after_migration() {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  run_t run(true);
  run.capture_encoder = &nvenc;
  config::output_override = "virtual-device";
  run.display_names.emplace_back("panel");
  auto &owners = platf::output_owners;
  owners["requested-output"] = 4;
  owners["panel"] = 2;
  compatible_adapters = {2, 5, 6};
  probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
  run.add(60, 0, 4, capture_source_e::active_output, true, "", 0);
  run.start();
  probe_cache.verified_renderer = std::make_shared<platf::adapter_id_t>(gpu(4));
  const auto original_renderer = probe_cache.verified_renderer;
  run.switch_display_event->raise(1);
  run.recreate();
  owners["requested-output"] = 6;
  run.switch_display_event->raise(0);
  run.recreate();
  check(run.disp && run.disp->adapter == 6 && probe_cache.recovered_adapter == gpu(6),
        "The published output migrates to another GPU");
  probe_cache.recovered_renderer = std::make_shared<platf::adapter_id_t>(gpu(6));
  const auto replacement_renderer = probe_cache.recovered_renderer;
  run.switch_display_event->raise(1);
  run.recreate();
  platf::persistent_ids[5] = "original-pnp";
  platf::configured_adapters["original-pnp"] = 5;
  run.capture_ctxs.front().config.required_capture_adapter_pnp_id = "original-pnp";
  run.producer_config.required_capture_adapter_pnp_id = "original-pnp";
  owners["requested-output"] = 5;
  run.switch_display_event->raise(0);
  run.recreate();
  check(run.disp && run.disp->adapter == 5, "The original GPU reopens after its restart");
  check(probe_cache.verified_adapter == gpu(5) && *original_renderer == gpu(5),
        "Only the original GPU's admitted renderer follows its verified restart");
  check(*replacement_renderer == gpu(6), "The replacement GPU keeps its separate admitted renderer");
  probe_cache.verified_adapter.reset();
  probe_cache.original_probe_adapter.reset();
  probe_cache.recovered_adapter.reset();
  probe_cache.recovery_origin.reset();
  probe_cache.published_replacement.reset();
  probe_cache.published_replacement_demand.reset();
  probe_cache.verified_renderer.reset();
  probe_cache.recovered_renderer.reset();
  platf::persistent_ids.clear();
  platf::configured_adapters.erase("original-pnp");
  compatible_adapters.clear();
}

void check_manual_replacement_restart() {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  run_t run(true);
  run.capture_encoder = &nvenc;
  config::output_override = "virtual-device";
  run.display_names.emplace_back("panel");
  auto &owners = platf::output_owners;
  owners["requested-output"] = 4;
  owners["panel"] = 3;
  platf::persistent_ids[4] = "original-pnp";
  platf::configured_adapters["original-pnp"] = 4;
  platf::persistent_ids[2] = "replacement-pnp";
  platf::configured_adapters["replacement-pnp"] = 2;
  compatible_adapters = {2, 3, 5};
  probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
  run.add(60, 0, 4, capture_source_e::active_output, true, "original-pnp", 0);
  run.start();
  run.switch_display_event->raise(1);
  run.recreate();
  owners["requested-output"] = 2;
  run.switch_display_event->raise(0);
  run.recreate();
  check(run.disp && run.disp->adapter == 2 && probe_cache.recovered_adapter == gpu(2),
        "Manual migration admits the published replacement");
  probe_cache.recovered_renderer = std::make_shared<platf::adapter_id_t>(gpu(2));
  const auto admitted = probe_cache.recovered_renderer;
  run.switch_display_event->raise(1);
  run.recreate();
  platf::persistent_ids[5] = "replacement-pnp";
  platf::configured_adapters["replacement-pnp"] = 5;
  owners["requested-output"] = 5;
  run.switch_display_event->raise(0);
  run.recreate();
  check(run.disp && run.disp->adapter == 5 && probe_cache.recovered_adapter == gpu(5),
        "Manual return opens the same persistent replacement after restart");
  check(*admitted == gpu(5) && probe_cache.recovered_renderer == admitted,
        "An admitted replacement follows only its own verified restart");
  check(probe_cache.verified_adapter == gpu(4), "The original GPU retains its probe identity");
}

void check_replacement_demand_alias(std::string_view transition = "") {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  run_t run(true);
  run.capture_encoder = &nvenc;
  config::output_override = "virtual-device";
  run.display_names.emplace_back("panel");
  auto &owners = platf::output_owners;
  owners["requested-output"] = 4;
  owners["panel"] = 3;
  platf::persistent_ids[2] = "earlier-pnp";
  platf::configured_adapters["earlier-pnp"] = 2;
  platf::persistent_ids[6] = "current-pnp";
  platf::configured_adapters["current-pnp"] = 6;
  compatible_adapters = {2, 3, 5, 6};
  probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
  run.add(60, 0, 4, capture_source_e::active_output, true, "", 0);
  run.start();
  owners["requested-output"] = 2;
  run.recreate();
  check(run.disp && run.disp->adapter == 2, "Direct recovery opens the earlier replacement");
  if (transition.starts_with("panel-retry")) {
    owners["requested-output"] = 6;
    run.recreate();
    platf::persistent_ids[5] = "current-pnp";
    platf::configured_adapters["current-pnp"] = 5;
    owners["requested-output"] = 5;
    run.recreate();
    platf::persistent_ids.clear();
    owners["panel"] = 5;
    run.switch_display_event->raise(1);
    run.recreate();
    owners["panel"] = 3;
    run.recreate();
    check(run.disp && run.disp->adapter == 3 && probe_cache.recovered_adapter == gpu(3),
          "Recovery admits a validated independent panel");
    probe_cache.recovered_renderer = std::make_shared<platf::adapter_id_t>(gpu(3));
    const bool shared = transition == "panel-retry-same";
    if (shared) {
      platf::persistent_ids[3] = "current-pnp";
      platf::configured_adapters["current-pnp"] = 3;
    }
    auto panel = probe_cache.admit_renderer(platf::confirmed_adapter_pnp_id({3, 0}), gpu(3));
    owners.erase("panel");
    display_device::active_devices.erase("panel-device");
    platf::persistent_ids[5] = "current-pnp";
    platf::configured_adapters["current-pnp"] = 5;
    platf::fail_matching_opens = 2;
    run.recreate();
    check(run.disp && run.disp->adapter == 5 && !platf::fail_matching_opens, "Direct retry on the published renderer");
    compatible_adapters.insert(7);
    owners["requested-output"] = 7;
    platf::configured_adapters["current-pnp"] = 7;
    platf::persistent_ids[7] = "current-pnp";
    run.recreate();
    check(probe_cache.recovered_adapter == gpu(7) && *panel == gpu(shared ? 7 : 3),
          "The retry refreshes the panel only on the same persistent device");
    return;
  }
  if (transition == "direct-restart" || transition == "direct-again") {
    const bool again = transition == "direct-again";
    if (again) {
      owners["requested-output"] = 6;
      run.recreate();
      check(run.disp && run.disp->adapter == 6, "Second direct migration succeeds");
    }
    const auto id = again ? "current-pnp" : "earlier-pnp";
    probe_cache.recovered_renderer = std::make_shared<platf::adapter_id_t>(gpu(again ? 6 : 2));
    const auto snapshot = probe_cache.recovered_renderer;
    compatible_adapters.insert(7);
    for (int destination : {5, 7}) {
      if (!again) {
        run.switch_display_event->raise(1);
        run.recreate();
      }
      platf::persistent_ids[destination] = id;
      platf::configured_adapters[id] = destination;
      owners["requested-output"] = destination;
      if (!again) run.switch_display_event->raise(0);
      run.recreate();
      check(run.disp && run.disp->adapter == destination && probe_cache.recovered_adapter == gpu(destination),
            "Fresh binding follows the live direct replacement");
      check(*snapshot == gpu(destination), "A same-device restart updates the admitted Input snapshot");
    }
    return;
  }
  run.switch_display_event->raise(1);
  run.recreate();
  owners["requested-output"] = 6;
  run.switch_display_event->raise(0);
  run.recreate();
  check(run.disp && run.disp->adapter == 6 && probe_cache.recovered_adapter == gpu(6),
        "Manual return admits a distinct replacement");
  probe_cache.recovered_renderer = std::make_shared<platf::adapter_id_t>(gpu(6));
  const auto admitted = probe_cache.admit_renderer(platf::confirmed_adapter_pnp_id({6, 0}), gpu(6));
  run.switch_display_event->raise(1);
  run.recreate();
  platf::persistent_ids[5] = "earlier-pnp";
  platf::configured_adapters["earlier-pnp"] = 5;
  owners["requested-output"] = 5;
  if (transition.starts_with("identity-")) {
    platf::persistent_ids[5] = "current-pnp";
    if (transition == "identity-conflict") platf::configured_adapters["current-pnp"] = 6;
    else {
      platf::configured_adapters.erase("current-pnp");
      platf::missing_identity_status = transition == "identity-ambiguous" ?
        platf::adapter_resolution_status_e::ambiguous : platf::adapter_resolution_status_e::unknown;
    }
    run.switch_display_event->raise(0);
    run.recreate();
    check(*admitted == gpu(6), "An unconfirmed PnP label cannot redirect an admission");
    return;
  }
  if (transition == "panel-gone" || transition == "return-intervening") {
    owners.erase("panel");
    display_device::active_devices.erase("panel-device");
  } else {
    run.switch_display_event->raise(0);
  }
  run.recreate();
  check(run.disp && run.disp->adapter == 5 && probe_cache.recovered_adapter == gpu(5),
        "The earlier replacement becomes the fresh binding after verified return");
  check(*admitted == gpu(6), "The distinct GPU's admitted renderer stays on its own LUID");
  if (transition == "return-intervening") {
    owners["panel"] = 3;
    display_device::active_devices["panel-device"] = "panel";
    compatible_adapters.insert(7);
    for (int destination : {6, 7}) {
      run.switch_display_event->raise(1);
      run.recreate();
      platf::persistent_ids[destination] = "current-pnp";
      platf::configured_adapters["current-pnp"] = destination;
      owners["requested-output"] = destination;
      run.switch_display_event->raise(0);
      run.recreate();
      check(run.disp && run.disp->adapter == destination && *admitted == gpu(destination),
            "Outstanding Input follows its own verified device after an intervening admission");
    }
  }
}

void check_fresh_recovery_cycle(std::string_view cycle) {
  const auto gpu = [](int low) { return platf::adapter_id_t {0, static_cast<std::uint32_t>(low)}; };
  run_t run(true);
  run.capture_encoder = &nvenc;
  config::output_override = "virtual-device";
  run.display_names.emplace_back("panel");
  auto &owners = platf::output_owners;
  owners["requested-output"] = 4;
  owners["panel"] = 3;
  compatible_adapters = {2, 3, 5, 6};
  probe_cache.verified_adapter = probe_cache.original_probe_adapter = gpu(4);
  run.add(60, 0, 4, capture_source_e::active_output, true, "", 0);
  run.start();
  owners["requested-output"] = 2;
  run.recreate();
  check(run.disp && run.disp->adapter == 2 && probe_cache.recovered_adapter == gpu(2),
        "Direct recovery establishes the retained capture demand");
  const auto manual_return = [&](int adapter) {
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel", "An unrelated panel does not publish recovery");
    owners["requested-output"] = adapter;
    run.switch_display_event->raise(0);
    run.recreate();
    check(run.disp && run.disp->adapter == adapter && platf::opened_output == "requested-output",
          "The current virtual output is validated before recovery");
  };
  if (cycle == "after-current") {
    manual_return(6);
    check(probe_cache.recovered_adapter == gpu(6), "A distinct published replacement is current");
  } else {
    manual_return(4);
    check(!probe_cache.recovered_adapter && probe_cache.verified_adapter == gpu(4),
          "The original GPU resumes the completed probe");
  }
  if (cycle == "independent") {
    owners["panel"] = 2;
    run.switch_display_event->raise(1);
    run.recreate();
    compatible_adapters.insert(7);
    owners["panel"] = 7;
    run.recreate();
    check(run.disp && run.disp->adapter == 7 && platf::opened_output == "panel", "Panel migrates independently");
    check(!probe_cache.recovered_adapter && probe_cache.verified_adapter == gpu(4),
          "The previous demand cannot give a panel authority over private Input");
    owners["panel"] = 2;
    run.recreate();
    check(!probe_cache.recovered_adapter, "Panel return alone cannot change fresh Input");
    owners["requested-output"] = 2;
    owners.erase("panel");
    display_device::active_devices.erase("panel-device");
    run.recreate();
    check(run.disp && run.disp->adapter == 2 && probe_cache.recovered_adapter == gpu(2),
          "A confirmed virtual return restores fresh Input even after independent panel migration");
    return;
  }
  const int destination = cycle == "after-new" ? 5 : 2;
  manual_return(destination);
  check(probe_cache.recovered_adapter == gpu(destination),
        "Fresh Input uses the verified current published renderer");
  check(probe_cache.verified_adapter == gpu(4), "The completed probe remains on the original GPU");
}

int main(int argc, char **argv) {
  if (argc == 2) {
    const std::string_view scenario = argv[1];
    if (scenario == "retained-clone") check_retained_output(true);
    else if (scenario == "retained-panel") check_retained_output(false);
    else if (scenario == "retained-return") {
      for (int shortcut = 0; shortcut <= 22; ++shortcut) check_recovered_panel_binding(true, shortcut);
    }
    else if (scenario == "managed-inventory") check_managed_inventory();
    else if (scenario.starts_with("published-")) check_published_replacement_restart(scenario.substr(10));
    else if (scenario == "manual-return-migration") check_manual_return_before_recovery();
    else if (scenario == "manual-return-after-recovery") check_manual_return_after_recovery();
    else if (scenario == "renderer-refresh-after-migration") check_renderer_refresh_after_migration();
    else if (scenario == "manual-replacement-restart") check_manual_replacement_restart();
    else if (scenario == "independent") check_fresh_recovery_cycle(scenario);
    else if (scenario == "direct-again" || scenario == "direct-restart" || scenario == "panel-gone" ||
             scenario == "return-intervening" || scenario.starts_with("panel-retry") || scenario.starts_with("identity-"))
      check_replacement_demand_alias(scenario);
    else if (scenario == "replacement-demand-alias") check_replacement_demand_alias();
    else if (scenario == "fresh-after-current") check_fresh_recovery_cycle("after-current");
    else if (scenario == "fresh-after-original") check_fresh_recovery_cycle("after-original");
    else if (scenario == "fresh-after-new") check_fresh_recovery_cycle("after-new");
    else if (scenario == "clone-healthy") check_retained_output(true, "healthy");
    else if (scenario == "clone-boundary") check_retained_output(true, "boundary");
    else if (scenario == "inventory-healthy") {
      check_retained_output(false, "healthy");
      check_managed_inventory("healthy");
    } else if (scenario == "inventory-boundary") {
      check_retained_output(false, "boundary");
      check_managed_inventory("boundary");
    }
    else check(false, "unknown scenario");
    return failures ? 1 : 0;
  }
''' + parity + r'''
  constexpr int amd = 1, nvidia = 2, new_amd = 3, second_nvidia = 4;
  platf::adapter_descriptions[second_nvidia] = "NVIDIA";
  auto &owners = platf::output_owners;
  {
    run_t run(true);
    auto client = run.add(60, 0, nvidia);
    owners["requested-output"] = amd;
    run.start();
    check(!run.disp, "initial capture refuses a device on the wrong adapter");
    run.disp.reset();
    owners["requested-output"] = nvidia;
    run.start();
    check(bool(run.disp), "initial capture admits the verified adapter after convergence");
    owners["requested-output"] = amd;
    run.recreate();
    check(!run.disp, "capture reinitialization still requires the verified adapter");
    owners["requested-output"] = nvidia;
    run.recreate();
    check(bool(run.disp), "capture reinitialization succeeds on the verified adapter");
  }
  {
    run_t run(true);
    run.formats.dev_type = platf::mem_type_e::system;
    auto client = run.add(60, 0, amd);
    owners["requested-output"] = nvidia;
    run.start();
    check(bool(run.disp), "software capture opens the named output after a late handoff");
    owners["requested-output"] = amd;
    run.recreate();
    check(bool(run.disp), "software capture can reopen on the original AMD adapter");
    owners["requested-output"] = nvidia;
    run.recreate();
    check(bool(run.disp), "software capture follows a new owner on reinit");
    owners.erase("requested-output");
    owners["panel"] = amd;
    run.recreate();
    check(!run.disp, "software capture waits when the named output is unpublished");
    owners["requested-output"] = nvidia;
    run.recreate();
    check(bool(run.disp), "software capture reopens the republished output on its current adapter");
  }

  for (const bool legacy : {false, true}) {
    run_t run(true);
    config::video.adapter_name = legacy ? "AMD" : "";
    platf::configured_adapters["amd-pnp"] = amd;
    owners["requested-output"] = amd;
    auto client = run.add(60, 0, amd, video::capture_source_e::active_output, !legacy, "amd-pnp");
    run.start();
    check(run.disp && run.disp->adapter == amd, "hardware capture opens the startup GPU");
    platf::configured_adapters["amd-pnp"] = new_amd;
    owners["requested-output"] = new_amd;
    run.recreate();
    check(run.disp && run.disp->adapter == new_amd, "hardware capture reopens the same PnP device");
    owners["requested-output"] = nvidia;
    run.recreate();
    check(!run.disp, "recovery cannot bind a different GPU without a switch");
    config::video.adapter_name.clear();
  }

  for (const auto [inferred_pnp, explicit_pnp, same_description] : {
         std::tuple {true, false, true}, {false, false, true}, {true, true, true}, {true, false, false}}) {
    run_t run(true);
    run.display_names.emplace_back("panel");
    config::video.adapter_name = "AMD";
    config::video.adapter_pnp_id = explicit_pnp ? "amd-pnp" : "";
    platf::configured_adapters = {{"AMD", amd}, {"amd-pnp", amd}};
    owners["requested-output"] = amd;
    owners["panel"] = same_description ? new_amd : nvidia;
    auto client = run.add(60, 0, amd, capture_source_e::active_output, false, inferred_pnp ? "amd-pnp" : "");
    run.start();
    check(run.disp && run.disp->adapter == amd, "LegacyNameSwitch starts on the preferred adapter");
    run.switch_display_event->raise(1);
    run.tick();
    if (same_description && !explicit_pnp) {
      check(run.disp && run.disp->adapter == new_amd && platf::opened_output == "panel",
            inferred_pnp ? "LegacyNameSwitch accepts a second matching adapter with an inferred PnP ID" :
                           "LegacyNameSwitch accepts a second matching adapter without an inferred PnP ID");
    } else {
      check(!run.disp || platf::opened_output == "requested-output",
            explicit_pnp ? "LegacyNameSwitch honors explicit PnP binding" :
                           "LegacyNameSwitch rejects a different adapter description");
    }
    config::video = {};
  }

  for (const auto type : {platf::mem_type_e::system, platf::mem_type_e::dxgi}) {
    for (const bool persistent : {false, true}) {
      run_t run(true);
      run.formats.dev_type = type;
      config::video.adapter_pnp_id = persistent ? "amd-pnp" : "";
      config::video.adapter_name = persistent ? "" : "AMD";
      const auto identity = persistent ? "amd-pnp" : "AMD";
      platf::configured_adapters[identity] = amd;
      owners["requested-output"] = amd;
      auto client = run.add(60, 0, amd);
      run.start();
      check(bool(run.disp), "initial capture uses the configured adapter");
      platf::configured_adapters[identity] = new_amd;
      owners["requested-output"] = new_amd;
      run.recreate();
      check(bool(run.disp), "capture reopens the same configured GPU after its LUID changes");
      owners["requested-output"] = nvidia;
      run.recreate();
      check(!run.disp, "capture rejects an output on a different GPU");
      platf::configured_adapters.erase(identity);
      run.recreate();
      check(!run.disp, "capture rejects an unavailable configured GPU");
      config::video = {};
    }
  }

  {
    run_t run(true);
    platf::configured_adapters["amd-pnp"] = amd;
    owners["requested-output"] = amd;
    auto client = run.add(60, 0, amd, capture_source_e::active_output, true, "amd-pnp");
    run.start();
    check(bool(run.disp), "inferred identity resolves at startup");
    platf::configured_adapters.erase("amd-pnp");
    platf::persistent_ids.erase(amd);
    run.recreate();
    check(run.disp && run.disp->adapter == amd, "unknown inferred PnP identity retains the verified output owner");
    owners["requested-output"] = nvidia;
    run.recreate();
    check(!run.disp, "unknown inferred PnP identity cannot admit another LUID");
    owners["requested-output"] = amd;
    platf::persistent_ids[amd] = "conflicting-pnp";
    run.recreate();
    check(!run.disp, "a conflicting output PnP identity rejects the old binding");
    platf::persistent_ids.erase(amd);
    for (const auto status : {platf::adapter_resolution_status_e::ambiguous, platf::adapter_resolution_status_e::not_found}) {
      platf::missing_identity_status = status;
      run.recreate();
      check(!run.disp, "definitive PnP resolution failures reject the old binding");
    }
    platf::missing_identity_status = platf::adapter_resolution_status_e::unknown;
    config::video.adapter_pnp_id = "amd-pnp";
    run.recreate();
    check(!run.disp, "unavailable explicit PnP identity rejects even the same LUID");
    config::video = {};
  }

  // The startup probe succeeded for H.264. Its adapter can still lose the
  // virtual output during the first native open. Exercise both directions.
  for (const auto [initial_owner, final_owner, missing_lookups, explicit_selection] : {
         std::tuple {amd, nvidia, 0, false}, std::tuple {nvidia, amd, 2, false},
         std::tuple {amd, amd, 0, false}, std::tuple {nvidia, nvidia, 0, false},
         std::tuple {amd, nvidia, 0, true}}) {
    run_t run(true);
    config::output_override = "virtual-device";
    config::video.adapter_name = explicit_selection ? "AMD" : "";
    platf::configured_adapters["AMD"] = amd;
    platf::persistent_ids.clear();
    owners["requested-output"] = initial_owner;
    run.encoder.native_adapter = initial_owner;
    auto client = run.add(60, 0, initial_owner, capture_source_e::active_output, !explicit_selection, {}, 0);
    reprobed_adapter = validated_adapter = 0;
    platf::before_native_open = [&] {
      owners["requested-output"] = final_owner;
      platf::unavailable_owner_lookups = missing_lookups;
    };
    run.start(5);
    const bool changed = final_owner != initial_owner && !explicit_selection;
    check(reprobed_adapter == (changed ? final_owner : 0), "only a confirmed Automatic handoff reprobes the final owner");
    check(validated_adapter == (changed ? final_owner : 0), "a late handoff validates the negotiated codec on the real output");
    check(explicit_selection ? !run.disp : run.disp && run.disp->adapter == final_owner,
          "startup hardware capture uses the verified final owner and keeps explicit selection strict");
    config::video = {};
    config::output_override.reset();
  }

  for (const auto [sunshine, spelling, outage, recycled] : {
         std::tuple {true, 0, 0, false}, {false, 1, 0, false}, {true, 1, 0, false},
         {true, 2, 0, false}, {true, 2, 0, true}, {true, 2, 1, false}, {true, 2, 2, false},
         {false, 2, 1, false}, {false, 2, 2, false}, {true, 2, 2, true}}) {
    run_t run(true);
    const std::string gdi = R"(\\.\DISPLAY12)";
    const auto &uuid = display_device::virtual_uuid;
    display_device::active_devices[uuid] = gdi;
    VDISPLAY::sunshine_driver = sunshine;
    run.encoder.native_adapter = amd;
    run.display_names = {"panel", gdi};
    owners["panel"] = amd;
    owners[gdi] = nvidia;
    platf::locked = true;
    auto &coordinator = platf::display_helper::Coordinator::instance();
    coordinator.enumerations = 0;
    coordinator.fail_on_enumeration = outage == 2 ? 2 : 0;
    display_device::fail_next_reverse_lookup = outage == 1;
    const auto lease = config::set_runtime_output_name_override_impl(
      spelling == 2 ? gdi : spelling == 1 ? "{ABCDEF01-1234-5678-ABCD-123456789ABC}" : uuid);
    display_device::fail_next_reverse_lookup = false;
    coordinator.fail_on_enumeration = 0;
    const bool deferred = config::runtime_output_override_is_deferred(lease);
    check(deferred && !config::output_override, "DeferredVirtualPanel keeps the override deferred while locked");
    auto client = run.add(60, 0, std::nullopt, capture_source_e::active_output, true, {}, 0, deferred);
    run.start();
    check(run.disp && run.disp->adapter == amd, "DeferredVirtualPanel opens the effective physical panel");
    check(capture_adapter_handoff_pending(1), "DeferredVirtualPanel keeps admission pending on the physical panel");
    if (recycled) {
      display_device::active_devices.erase(uuid);
      display_device::active_devices["replacement-device"] = gdi;
    }
    platf::locked = false;
    check(config::reapply_on_unlock(), "DeferredVirtualPanel republishes on unlock");
    run.display_names = {gdi, "panel"};
    reprobed_adapter = validated_adapter = 0;
    run.recreate();
    if (recycled) {
      check(config::output_override == uuid && !run.disp && !reprobed_adapter && capture_adapter_handoff_pending(1),
            "DeferredVirtualPanel rejects a recycled GDI name and keeps admission pending");
    } else {
      check(run.disp && run.disp->adapter == nvidia && reprobed_adapter == nvidia && validated_adapter == nvidia,
            spelling == 1 ? "DeferredVirtualPanel opens the same UUID with uppercase hex" :
            outage ? "DeferredGdiEnumerationOutage opens the original UUID on unlock" :
                     "DeferredVirtualPanel validates and opens the virtual owner on unlock");
      check(!capture_adapter_handoff_pending(1), "DeferredVirtualPanel clears pending admission after capture handoff");
    }
    config::output_override.reset();
    display_device::active_devices.erase("replacement-device");
    display_device::active_devices.erase(uuid);
    owners.erase(gdi);
  }

  const auto admit_rtsp = [] {
    return rtsp_stream::launch_session_raise(std::make_shared<rtsp_stream::launch_session_t>());
  };
  for (const bool stable : {false, true}) {
    run_t run(true);
    config::output_override = "virtual-device";
    owners["requested-output"] = nvidia;
    display_device::source_adapters["requested-output"] = 7;
    chosen_encoder = &reprobed_encoder;
    reprobed_encoder.native_adapter = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true, {}, 0);
    reprobed_adapter = 0;
    platf::before_native_open = [&] { owners["requested-output"] = amd; };
    if (!stable) during_probe = [&] { owners["requested-output"] = nvidia; };
    run.start(5);
    const auto expected = stable ? amd : nvidia;
    check(reprobed_adapter == amd && run.disp && run.disp->adapter == expected &&
          chosen_encoder->native_adapter == expected && admit_rtsp(),
          stable ? "AdapterChangesDuringProbe publishes a stable AMD handoff" :
                   "AdapterChangesDuringProbe keeps NVIDIA after a discarded AMD probe");
    config::output_override.reset();
    display_device::source_adapters.clear();
  }

  for (const bool sunshine : {true, false}) {
    for (const std::string_view topology : {"stable", "classification-outage", "changed-between-snapshots",
                                            "recycled", "changed-before", "changed-during",
                                            "missing-id", "missing-id-twice", "duplicate-id",
                                            "absent-once", "absent-twice", "subset-once", "subset-twice", "subset-reassigned",
                                            "owner-moved", "owner-incompatible", "owner-explicit", "owner-recycled",
                                            "owner-changed-during", "owner-republished-during",
                                            "return-stable", "return-subset-before", "return-subset-after",
                                            "return-changed-before", "return-changed-during", "return-republished-during",
                                            "panel-fails", "panel-healthy", "panel-fails-changed", "panel-fails-republished"}) {
      run_t run(true);
      const std::string gdi = R"(\\.\DISPLAY12)";
      const auto label = std::string(sunshine ? "Sunshine " : "SudoVDA ") + std::string(topology);
      const bool owner_change = topology.starts_with("owner-");
      const bool manual_return = topology.starts_with("return-");
      const bool panel_reopen = topology.starts_with("panel-");
      const auto &uuid = display_device::virtual_uuid;
      display_device::active_devices[uuid] = gdi;
      display_device::active_devices["clone-target"] = gdi;
      VDISPLAY::sunshine_driver = sunshine;
      run.display_names = {"panel", gdi};
      owners["panel"] = amd;
      owners[gdi] = nvidia;
      display_device::source_adapters[gdi] = 7;
      platf::locked = true;
      auto &coordinator = platf::display_helper::Coordinator::instance();
      coordinator.enumerations = 0;
      const auto replace_clone = [&] {
        display_device::active_devices.erase("clone-target");
        display_device::active_devices["replacement-target"] = gdi;
      };
      if (topology == "changed-between-snapshots") coordinator.after_enumeration = replace_clone;
      // The initial inventory is healthy. A second lookup of the virtual
      // member by device ID can be temporarily unavailable.
      coordinator.fail_on_enumeration = topology == "classification-outage" ? 2 : 0;
      display_device::missing_device_ids = topology == "missing-id" ? 1 : topology == "missing-id-twice" ? 2 : 0;
      display_device::duplicate_clone_id = topology == "duplicate-id";
      if (topology.starts_with("absent-") || topology.starts_with("subset-")) {
        display_device::omitted_ccd_path = topology.starts_with("absent-") ? std::string_view(gdi) : "clone-target";
        display_device::ccd_omissions = topology.ends_with("-twice") ? 2 : 1;
      }
      if (topology == "subset-reassigned") display_device::after_ccd_snapshot = [&] {
        display_device::source_adapters[gdi] = 8;
      };
      const auto lease = config::set_runtime_output_name_override_with_lease(gdi);
      coordinator.fail_on_enumeration = 0;
      display_device::duplicate_clone_id = false;
      display_device::omitted_ccd_path = {};
      display_device::ccd_omissions = 0;
      const bool deferred = config::runtime_output_override_is_deferred(lease);
      if (owner_change) compatible_adapters = {nvidia};
      auto client = run.add(60, 0, std::nullopt, capture_source_e::active_output, true, {}, owner_change ? 2 : 0, deferred);
      run.start();
      check(deferred && run.disp && platf::opened_output == "panel" && !admit_rtsp(),
            "DeferredClonedGdiOverride starts on the panel and blocks admission");
      if (topology == "recycled") display_device::active_devices.erase(uuid);
      if (topology == "changed-before") replace_clone();
      if (topology == "changed-during") platf::before_native_open = replace_clone;
      platf::locked = false;
      check(config::reapply_on_unlock(), "DeferredClonedGdiOverride republishes on unlock");
      run.display_names = {gdi, "panel"};
      platf::native_attempts.clear();
      run.recreate(5);
      const bool opens = topology == "stable" || topology == "classification-outage" || topology == "missing-id" ||
                         topology == "absent-once" || topology == "subset-once" || owner_change || manual_return || panel_reopen;
      check(platf::native_attempts[gdi] == (opens || topology == "changed-during" ? 1 : 0) &&
            (opens ? run.disp && run.disp->adapter == nvidia : !run.disp) && admit_rtsp() == opens,
            "DeferredClonedGdiOverride " + label);
      if (owner_change) {
        owners[gdi] = second_nvidia;
        compatible_adapters = topology == "owner-incompatible" ? std::set<int> {} : std::set<int> {second_nvidia};
        if (topology == "owner-explicit") config::video.adapter_pnp_id = "original-owner";
        if (topology == "owner-recycled") display_device::active_devices.erase(uuid);
        if (topology == "owner-changed-during") platf::before_matching_native_open = replace_clone;
        if (topology == "owner-republished-during") platf::before_matching_native_open = [&] {
          config::set_runtime_output_name_override_with_lease(gdi);
        };
        validated_adapter = reprobed_adapter = 0;
        run.recreate(1);
        const bool recover = topology == "owner-moved";
        const bool validate = topology != "owner-explicit" && topology != "owner-recycled";
        check((recover ? run.disp && run.disp->adapter == second_nvidia : !run.disp) &&
              validated_adapter == (validate ? second_nvidia : 0) && !reprobed_adapter,
              "Deferred clone recovery " + label);
        if (recover) {
          validated_adapter = 0;
          platf::native_attempts.clear();
          run.recreate(1);
          check(run.disp && run.disp->adapter == second_nvidia && !validated_adapter && platf::native_attempts[gdi] == 1,
                "Deferred clone keeps the recovered adapter " + label);
        }
        compatible_adapters.clear();
        config::video.adapter_pnp_id.clear();
        platf::before_matching_native_open = {};
      }
      if (manual_return || panel_reopen) {
        owners["panel"] = nvidia;
        run.switch_display_event->raise(1);
        run.recreate();
        check(run.disp && platf::opened_output == "panel", "Deferred clone switches to the panel " + label);
      }
      if (panel_reopen) {
        if (topology != "panel-healthy") platf::failed_output = "panel";
        if (topology == "panel-fails-changed") replace_clone();
        if (topology == "panel-fails-republished") platf::before_matching_native_open = [&] {
          config::set_runtime_output_name_override_with_lease(gdi);
        };
        platf::native_attempts.clear();
        run.recreate(2);
        const bool resumes_clone = topology == "panel-fails";
        check((resumes_clone ? run.disp && platf::opened_output == gdi :
               topology == "panel-healthy" ? run.disp && platf::opened_output == "panel" : !run.disp) &&
              platf::native_attempts[gdi] == (resumes_clone || topology == "panel-fails-republished" ? 1 : 0),
              "Failed panel only resumes a stable published clone " + label);
        if (resumes_clone) {
          check(platf::native_attempts["panel"] == 4, "Panel reopen and binding refresh are bounded before clone recovery");
        }
        platf::failed_output.clear();
        platf::before_matching_native_open = {};
      }
      if (manual_return) {
        display_device::omitted_ccd_path = "clone-target";
        if (topology == "return-subset-before") display_device::ccd_omissions = 1;
        if (topology == "return-subset-after") platf::before_matching_native_open = [] { display_device::ccd_omissions = 1; };
        if (topology == "return-changed-before") replace_clone();
        if (topology == "return-changed-during") platf::before_matching_native_open = replace_clone;
        if (topology == "return-republished-during") platf::before_matching_native_open = [&] {
          config::set_runtime_output_name_override_with_lease(gdi);
        };
        platf::native_attempts.clear();
        run.switch_display_event->raise(0);
        run.recreate();
        const bool returns = topology == "return-stable" || topology.starts_with("return-subset-");
        check(run.disp && run.disp->adapter == nvidia && platf::opened_output == (returns ? gdi : "panel") &&
              platf::native_attempts[gdi] == (topology == "return-changed-before" ? 0 : 1),
              "Manual return to deferred clone " + label);
        platf::before_matching_native_open = {};
        display_device::omitted_ccd_path = {};
        display_device::ccd_omissions = 0;
      }
      platf::before_native_open = {};
      config::set_runtime_output_name_override_impl(std::nullopt);
      display_device::active_devices.erase(uuid);
      display_device::active_devices.erase("clone-target");
      display_device::active_devices.erase("replacement-target");
      display_device::source_adapters.erase(gdi);
      owners.erase(gdi);
    }
  }

  for (const std::string_view outcome : {"healthy", "transient", "persistent", "unsupported", "no-device",
                                        "unsafe-cleanup", "cancelled", "no-idr"}) {
    run_t run(true);
    run.display_names = {"panel", "requested-output"};
    owners["panel"] = owners["requested-output"] = nvidia;
    platf::locked = true;
    const auto lease = config::set_runtime_output_name_override_with_lease("virtual-device");
    auto client = run.add(60, 0, std::nullopt, capture_source_e::active_output, true, {}, 0,
                          config::runtime_output_override_is_deferred(lease));
    run.start();
    check(run.disp && platf::opened_output == "panel" && !admit_rtsp(),
          "DeferredH264NvencInitRetry starts with pending admission");
    platf::locked = false;
    check(config::reapply_on_unlock(), "DeferredH264NvencInitRetry publishes the virtual output");
    run.display_names = {"requested-output", "panel"};
    probe_selects_nvenc = true;
    nvenc_initializations = nvenc_cleanups = 0;
    nvenc_failures = outcome == "persistent" ? 3 :
                     outcome == "transient" || outcome == "cancelled" || outcome == "unsafe-cleanup" ? 1 : 0;
    platf::codec_supported = outcome != "unsupported";
    nvenc_device_available = outcome != "no-device";
    nvenc_cleanup_succeeds = outcome != "unsafe-cleanup";
    nvenc_produces_idr = outcome != "no-idr";
    if (outcome == "cancelled") during_failed_init = [&] { client->stop(); };
    const int expected_attempts = outcome == "transient" || outcome == "persistent" ? 2 :
                                  outcome == "unsupported" || outcome == "no-device" ? 0 : 1;
    const int expected_cleanups = std::min(nvenc_failures, expected_attempts);
    run.recreate();
    const bool opens = outcome == "healthy" || outcome == "transient";
    check(nvenc_initializations == expected_attempts && nvenc_cleanups == expected_cleanups &&
          (opens ? run.disp && platf::opened_output == "requested-output" : !admit_rtsp()) &&
          admit_rtsp() == opens,
          outcome == "transient" ? "DeferredH264NvencInitRetry recovers after a clean initialization failure" :
          outcome == "persistent" ? "DeferredH264NvencInitRetry stops after two failed initializations" :
                                   "DeferredH264NvencInitRetry honors success, cancellation and failure classification");
    during_failed_init = {};
    nvenc_device_available = nvenc_cleanup_succeeds = nvenc_produces_idr = platf::codec_supported = true;
    probe_selects_nvenc = false;
    config::set_runtime_output_name_override_impl(std::nullopt);
  }

  for (const std::string_view outcome : {"same-gpu", "compatible", "incompatible", "changed-source", "unpublished",
                                         "unpublished-same-gpu", "inventory-once", "inventory-unavailable",
                                         "permanent", "permanent-empty", "permanent-changed"}) {
    run_t run(true);
    run.display_names.emplace_back("panel");
    const bool permanent = outcome.starts_with("permanent");
    const bool unpublished = outcome.starts_with("unpublished");
    const int owner = outcome == "same-gpu" || outcome == "unpublished-same-gpu" || permanent ? nvidia : second_nvidia;
    owners["requested-output"] = nvidia;
    owners["panel"] = owner;
    compatible_adapters = outcome == "incompatible" ? std::set<int> {} : std::set<int> {owner};
    display_device::source_adapters["panel"] = 7;
    config::output_override = "virtual-device";
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    if (unpublished) {
      display_device::active_devices.erase("panel-device");
      display_device::active_devices[display_device::virtual_uuid] = "panel";
    }
    if (permanent) {
      display_device::active_devices.erase("panel-device");
      display_device::active_devices["permanent-device"] = "panel";
    }
    if (outcome == "changed-source" || outcome == "permanent-changed") platf::before_matching_native_open = [] {
      display_device::active_devices["clone-target"] = "panel";
    };
    run.switch_display_event->raise(1);
    platf::native_attempts.clear();
    validated_adapter = 0;
    auto &inventory = platf::display_helper::Coordinator::instance();
    if (outcome == "permanent") inventory.fail_on_enumeration = inventory.enumerations + 3;
    if (outcome == "permanent-empty") inventory.empty_on_enumeration = inventory.enumerations + 3;
    // Each classification consults both managed-display drivers.
    inventory.unavailable_inventories = outcome == "inventory-once" ? 1 : outcome == "inventory-unavailable" ? 4 : 0;
    run.recreate();
    inventory.unavailable_inventories = inventory.fail_on_enumeration = 0;
    const bool opens = outcome == "same-gpu" || outcome == "compatible" || outcome == "permanent" || outcome == "permanent-empty" || outcome == "inventory-once";
    const bool rejected_before_open = unpublished || outcome == "inventory-unavailable";
    const auto expected_output = opens ? "panel" : "requested-output";
    check(platf::native_attempts["panel"] == (rejected_before_open ? 0 : 1) &&
          validated_adapter == (owner != nvidia && !rejected_before_open ? owner : 0) &&
          run.disp && platf::opened_output == expected_output && run.disp->adapter == (opens ? owner : nvidia),
          "ManualSwitchToIndependentIndirectDisplay opens only a stable compatible source on either GPU");
    run.recreate();
    check(run.disp && platf::opened_output == expected_output,
          "ManualSwitchToIndependentIndirectDisplay retains the verified selection on reinit");
    platf::before_matching_native_open = {};
    display_device::active_devices.erase("permanent-device");
    display_device::active_devices["panel-device"] = "panel";
    display_device::active_devices.erase("clone-target");
    display_device::active_devices.erase(display_device::virtual_uuid);
    display_device::source_adapters.clear();
    config::output_override.reset();
  }

  for (const std::string_view outcome : {"healthy", "transient", "persistent", "cancelled", "unsafe-cleanup", "no-idr"}) {
    run_t run(true);
    run.capture_encoder = &nvenc;
    run.display_names.emplace_back("panel");
    owners["requested-output"] = nvidia;
    owners["panel"] = second_nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true, {}, 0);
    run.start();
    nvenc_initializations = nvenc_cleanups = 0;
    nvenc_failures = outcome == "persistent" ? 3 :
                     outcome == "healthy" || outcome == "no-idr" ? 0 : 1;
    nvenc_cleanup_succeeds = outcome != "unsafe-cleanup";
    nvenc_produces_idr = outcome != "no-idr";
    if (outcome == "cancelled") during_failed_init = [&] { client->stop(); };
    const int expected_attempts = outcome == "transient" || outcome == "persistent" ? 2 : 1;
    const int expected_cleanups = std::min(nvenc_failures, expected_attempts);
    const bool opens = outcome == "healthy" || outcome == "transient";
    validated_adapter = 0;
    run.switch_display_event->raise(1);
    run.recreate();
    check(validated_adapter == second_nvidia && nvenc_initializations == expected_attempts && nvenc_cleanups == expected_cleanups &&
          (opens ? run.disp && run.disp->adapter == second_nvidia && platf::opened_output == "panel" :
                   (!run.disp || (run.disp->adapter == nvidia && platf::opened_output == "requested-output"))),
          outcome == "transient" ? "ManualSwitchH264NvencInitRetry opens the panel after a clean failure" :
          outcome == "persistent" ? "ManualSwitchH264NvencInitRetry stops after two failed initializations" :
                                    "ManualSwitchH264NvencInitRetry honors success, cancellation and failure classification");
    during_failed_init = {};
    nvenc_cleanup_succeeds = nvenc_produces_idr = true;
  }

  for (const bool sunshine : {true, false}) {
    for (const std::string_view topology : {"stable", "recycled", "changed", "startup"}) {
      run_t run(true);
      const auto &uuid = display_device::virtual_uuid;
      config::set_runtime_output_name_override_impl(std::nullopt);
      display_device::active_devices.erase("virtual-device");
      display_device::active_devices[uuid] = "requested-output";
      display_device::active_devices["clone-target"] = "requested-output";
      VDISPLAY::sunshine_driver = sunshine;
      run.encoder.native_adapter = amd;
      owners["panel"] = amd;
      owners["requested-output"] = nvidia;
      run.display_names = {"panel", "requested-output"};
      platf::locked = true;
      const auto lease = config::set_runtime_output_name_override_with_lease(uuid);
      const bool deferred = config::runtime_output_override_is_deferred(lease);
      auto client = run.add(60, 0, std::nullopt, capture_source_e::active_output, true, {}, 0, deferred);
      run.start();
      check(deferred && run.disp && platf::opened_output == "panel" && !admit_rtsp(),
            "DeferredVirtualPanelSharedSource starts on the panel and blocks admission");
      platf::locked = false;
      check(config::reapply_on_unlock(), "DeferredVirtualPanelSharedSource republishes the UUID");
      run.display_names = {"requested-output", "panel"};
      platf::native_attempts.clear();
      if (topology == "recycled") display_device::active_devices.erase(uuid);
      if (topology == "changed") platf::before_native_open = [] {
        display_device::active_devices.erase("clone-target");
        display_device::active_devices["replacement-target"] = "requested-output";
      };
      if (topology == "startup") {
        run.disp.reset();
        run.start();
      } else {
        run.recreate(1);
      }
      const bool opens = topology == "stable" || topology == "startup";
      check(platf::native_attempts["requested-output"] == (topology == "recycled" ? 0 : 1) &&
              (opens ? run.disp && run.disp->adapter == nvidia : !run.disp) &&
              admit_rtsp() == opens,
            "DeferredVirtualPanelSharedSource requires unchanged membership across native open before admission");
      if (topology == "changed") {
        run.recreate(1);
        check(run.disp && run.disp->adapter == nvidia && admit_rtsp(),
              "DeferredVirtualPanelSharedSource retries a newly stable source");
      }
      platf::before_native_open = {};
      display_device::active_devices.erase("replacement-target");
      display_device::active_devices.erase("clone-target");
      display_device::active_devices.erase(uuid);
      display_device::active_devices["virtual-device"] = "requested-output";
      config::set_runtime_output_name_override_impl(std::nullopt);
    }
  }

  {
    config::use_reapply_worker = true;
    owners["panel"] = amd;
    owners["requested-output"] = nvidia;
    for (const auto *unlock_check : {"DeferredWebRtcFirstUnlock reaches idle after reapply",
                                    "DeferredWebRtcSecondUnlock wakes the idle worker"}) {
      run_t run(true);
      run.encoder.native_adapter = amd;
      run.display_names = {"panel", "requested-output"};
      mail::manager.restart = run.switch_display_event;
      platf::locked = true;
      const auto lease = config::set_runtime_output_name_override_with_lease("virtual-device");
      const bool deferred = config::runtime_output_override_is_deferred(lease);
      auto client = run.add(60, 0, std::nullopt, capture_source_e::active_output, true, {}, 0, deferred);
      run.start();
      check(run.disp && run.disp->adapter == amd && !admit_rtsp(),
            "deferred WebRTC rejects RTSP while capture uses the lock-screen panel");
      platf::locked = false;
      const bool idle = config::reapply_idle.try_acquire_for(3s);
      check(idle, unlock_check);
      if (!idle) break;
      check(config::output_override == "virtual-device" && !admit_rtsp(),
            "publishing the deferred UUID still blocks admission until capture confirms");
      run.display_names = {"requested-output", "panel"};
      validated_adapter = 0;
      run.tick();
      check(run.disp && run.disp->adapter == nvidia && validated_adapter == nvidia && admit_rtsp(),
            "deferred WebRTC admits RTSP after validating and opening the virtual output");
      config::set_runtime_output_name_override_impl(std::nullopt);
    }
    config::use_reapply_worker = false;
    config::set_runtime_output_name_override_impl(std::nullopt);
  }

  for (const bool compatible : {false, true}) {
    for (const auto [inferred_pnp, exact_device, cloned, change_membership] : {
           std::tuple {false, false, false, false}, {false, true, false, false},
           {true, false, false, false}, {true, true, false, false},
           {false, false, true, false}, {false, true, true, false}, {false, true, true, true}}) {
      run_t run(true);
      config::output_override = exact_device ? "virtual-device" : "another-device";
      if (cloned) display_device::active_devices["clone-target"] = "requested-output";
      platf::persistent_ids.clear();
      if (inferred_pnp) {
        platf::persistent_ids = {{amd, "amd-pnp"}, {new_amd, "new-owner-pnp"}};
        platf::configured_adapters["amd-pnp"] = amd;
        platf::configured_adapters["new-owner-pnp"] = new_amd;
      }
      owners["requested-output"] = amd;
      auto client = run.add(60, 0, amd, capture_source_e::active_output, true, platf::persistent_ids[amd]);
      run.start();
      check(run.disp && run.disp->adapter == amd, "AutomaticCaptureRepublishedLuid opens the startup LUID");
      if (cloned) {
        validated_adapter = reprobed_adapter = 0;
        run.recreate();
        check(run.disp && run.disp->adapter == amd && !validated_adapter && !reprobed_adapter,
              "AutomaticCaptureRepublishedLuidSharedSource keeps the original binding on a stable owner");
      }
      owners["requested-output"] = new_amd;
      compatible_adapters = compatible ? std::set<int> {new_amd} : std::set<int> {};
      probe_cache.verified_adapter = platf::adapter_id_t {0, amd};
      probe_cache.recovered_adapter.reset();
      validated_adapter = reprobed_adapter = 0;
      if (change_membership) platf::before_matching_native_open = [] {
        display_device::active_devices["replacement-target"] = "requested-output";
      };
      run.recreate(change_membership ? 1 : 2);
      check(validated_adapter == (exact_device ? new_amd : 0) && reprobed_adapter == 0,
            "AutomaticCaptureRepublishedLuidSharedSource validates only a source containing the published device");
      const bool rebind = compatible && exact_device && !change_membership;
      check(rebind ? probe_cache.recovered_adapter == platf::adapter_id_t {0, new_amd} : !probe_cache.recovered_adapter,
            "Only a verified recovery publishes a replacement for private validation");
      check(rebind ? run.disp && run.disp->adapter == new_amd : !run.disp,
            "AutomaticCaptureRepublishedLuidSharedSource requires a compatible owner and stable membership");
      if (rebind) {
        validated_adapter = 0;
        run.recreate();
        check(run.disp && run.disp->adapter == new_amd && !validated_adapter,
              "AutomaticCaptureRepublishedLuid retains the validated binding");
      }
      platf::before_matching_native_open = {};
      display_device::active_devices.erase("clone-target");
      display_device::active_devices.erase("replacement-target");
      config::output_override.reset();
    }
  }

  for (const bool manual_switch : {false, true}) {
    for (const bool supported : {false, true}) {
      run_t run(true);
      config::output_override = "virtual-device";
      run.display_names.emplace_back("panel");
      owners["requested-output"] = amd;
      owners["panel"] = new_amd;
      platf::persistent_ids.clear();
      auto web = run.add(60, 0, amd, capture_source_e::active_output, true, {}, 0);
      run.start();
      check(run.disp && run.disp->adapter == amd && !run.disp->stable_images,
            "SharedPyroWave starts on the WebRTC adapter");

      auto game = std::make_shared<image_event_t>();
      config_t negotiated {30, 0, 30000, 2560};
      negotiated.videoFormat = pyrowave::protocol::BITSTREAM_FORMAT;
      negotiated.chromaSamplingType = 1;
      negotiated.dynamicRange = 1;
      check(run.capture_ctx_queue->try_raise(capture_ctx_t {game, negotiated}), "admit the PyroWave peer");
      run.tick();
      check(run.disp && run.disp->adapter == amd && run.disp->stable_images,
            "SharedPyroWave adds stable images without changing the adapter");

      run.encoder.native_adapter = new_amd;
      validated_adapter = pyrowave::host::validated_adapter = 0;
      pyrowave::host::compatible_adapters = supported ? std::set<int> {new_amd} : std::set<int> {};
      if (manual_switch) {
        run.switch_display_event->raise(1);
      } else {
        owners["requested-output"] = new_amd;
      }
      run.recreate();
      const auto &params = pyrowave::host::validated_params;
      check(validated_adapter == new_amd && pyrowave::host::validated_adapter == new_amd &&
              params.width == 2560 && params.height == 1080 && params.framerate == 30 &&
              params.yuv444 && params.colorspace.bit_depth == 10 && params.colorspace.colorspace == video::colorspace_e::bt2020,
            "SharedPyroWave validates both consumers and the negotiated PyroWave mode on the candidate adapter");
      if (supported) {
        check(run.disp && run.disp->adapter == new_amd && run.disp->stable_images && run.producer_config.videoFormat == 0 &&
                platf::opened_output == (manual_switch ? "panel" : "requested-output"),
              "SharedPyroWave accepts a compatible display with stable images");
      } else {
        check(manual_switch ? run.disp && run.disp->adapter == amd && run.disp->stable_images : !run.disp,
              "SharedPyroWave rejects a candidate without PyroWave support");
      }
      config::output_override.reset();
    }
  }

  for (const auto [republished_owner, exact_device, compatible, explicit_adapter] : {
         std::tuple {amd, true, true, false}, {new_amd, true, true, false}, {new_amd, false, true, false},
         {new_amd, true, false, false}, {new_amd, true, true, true}}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    platf::persistent_ids.clear();
    owners["requested-output"] = amd;
    owners["panel"] = nvidia;
    compatible_adapters = {amd, nvidia};
    auto client = run.add(60, 0, amd, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel", "ManualReturnRepublishedLuid opens the panel");
    run.switch_display_event->raise(0);
    run.recreate();
    check(run.disp && platf::opened_output == "requested-output", "ManualReturnRepublishedLuid returns to the original UUID");
    if (!exact_device) config::output_override = "another-device";
    if (compatible) compatible_adapters.insert(new_amd);
    if (explicit_adapter) config::video.adapter_name = "missing explicit adapter";
    owners["requested-output"] = republished_owner;
    validated_adapter = 0;
    run.recreate();
    const bool recovered = exact_device && compatible && !explicit_adapter;
    check(recovered ? run.disp && run.disp->adapter == republished_owner : !run.disp,
          "ManualReturnRepublishedLuid reopens only a compatible exact UUID on automatic selection");
    if (recovered) {
      validated_adapter = 0;
      run.recreate();
      check(run.disp && run.disp->adapter == republished_owner && !validated_adapter,
            "ManualReturnRepublishedLuid retains the verified LUID after recovery");
    }
    config::video = {};
    config::output_override.reset();
  }

  for (const auto [result, using_legacy, explicit_encoder, compatible, legacy_succeeds, codec] : {
         std::tuple {amf_result::success, false, false, true, true, 0},
         {amf_result::encoder_init, true, false, true, true, 0},
         {amf_result::encoder_init, false, false, true, true, 0},
         {amf_result::encoder_init, false, false, true, true, 1},
         {amf_result::encoder_init, false, true, true, true, 0},
         {amf_result::encoder_init, false, false, false, true, 0},
         {amf_result::encoder_init, false, false, true, false, 0},
         {amf_result::device_setup, false, false, true, true, 0},
         {amf_result::unsupported, false, false, true, true, 0},
         {amf_result::unsafe, false, false, true, true, 0}}) {
    run_t run(true);
    run.capture_encoder = &amdvce_experimental;
    config::output_override = "virtual-device";
    config::video.encoder = explicit_encoder ? "amdvce_experimental" : "";
    owners["requested-output"] = amd;
    platf::persistent_ids.clear();
    auto client = run.add(60, 0, amd, capture_source_e::active_output, true, {}, codec);
    auto &consumer = run.capture_ctxs.front();
    consumer.amf_uses_legacy->store(using_legacy);
    consumer.config.chromaSamplingType = compatible ? 0 : 1;
    run.start();
    check(run.disp && run.disp->adapter == amd, "AutomaticAmfRepublishedLuid opens the original capture GPU");
    owners["requested-output"] = new_amd;
    native_amf_result = result;
    legacy_amf_succeeds = legacy_succeeds;
    native_amf_attempts = legacy_amf_attempts = 0;
    run.recreate();
    const bool allows_legacy = using_legacy || (result == amf_result::encoder_init && !explicit_encoder && compatible);
    const bool recovered = result == amf_result::success || (allows_legacy && legacy_succeeds);
    check(recovered ? run.disp && run.disp->adapter == new_amd : !run.disp,
          "AutomaticAmfRepublishedLuid opens only with an eligible working implementation");
    check((native_amf_attempts > 0) == !using_legacy && (legacy_amf_attempts > 0) == allows_legacy,
          "AutomaticAmfRepublishedLuid validates the effective implementation and keeps fallback strict");
    check(validated_amf_codec == codec && consumer.amf_uses_legacy->load() == using_legacy,
          "AutomaticAmfRepublishedLuid preserves negotiated codec and stream-owned rollback");
    native_amf_lifecycle_gate.unsafe = false;
    config::video = {};
    config::output_override.reset();
  }

  for (const auto [failed_lookups, status] : {
         std::pair {0, platf::adapter_resolution_status_e::unknown},
         {1, platf::adapter_resolution_status_e::unknown}, {2, platf::adapter_resolution_status_e::unknown},
         {1, platf::adapter_resolution_status_e::not_found}, {2, platf::adapter_resolution_status_e::not_found}}) {
    run_t run(true);
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    platf::unavailable_owner_lookups = failed_lookups;
    platf::unavailable_owner_status = status;
    platf::transient_failure_output = failed_lookups ? "" : "panel";
    platf::native_attempts.clear();
    run.switch_display_event->raise(1);
    run.recreate();
    if (failed_lookups == 2) {
      check(run.disp && platf::opened_output == "requested-output" && !platf::native_attempts["panel"],
            "ManualHardwareSwitchTransientOwner falls back after the bounded retry");
    } else {
      check(run.disp && platf::opened_output == "panel" && platf::native_attempts["panel"] == (failed_lookups ? 1 : 2),
            status == platf::adapter_resolution_status_e::not_found ?
              "ManualHardwareSwitchTransientOwner recovers from a missing DXGI output" :
              "ManualHardwareSwitchTransientOwner recovers from a transient lookup or native open failure");
    }
    platf::unavailable_owner_lookups = 0;
    platf::unavailable_owner_status = platf::adapter_resolution_status_e::unknown;
  }

  for (const bool exact : {false, true}) {
    for (const bool same_adapter : {false, true}) {
      run_t run(true);
      run.formats.dev_type = platf::mem_type_e::system;
      run.display_names.emplace_back("panel");
      owners["requested-output"] = nvidia;
      owners["panel"] = same_adapter ? nvidia : amd;
      auto client = run.add(60, 0, nvidia, exact ? video::capture_source_e::exact_output : video::capture_source_e::active_output);
      run.start();
      if (!run.disp) return 1;
      run.switch_display_event->raise(1);
      check(run.tick() == exact, "only active-output software capture honors manual switches");
      check(run.disp && platf::opened_output == (exact ? "requested-output" : "panel"),
            "software capture opens the intentionally selected monitor");
    }
  }
  for (const auto condition : {"stable", "absent-before", "absent-after", "absent-twice",
                               "empty-before", "empty-after", "empty-twice", "name-before", "name-after",
                               "name-twice", "ambiguous", "reassigned", "id-before", "id-after", "id-twice",
                               "partial-final", "partial-final-twice", "duplicate-final", "reassigned-final"}) {
    run_t run(true);
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    const std::string_view mode = condition;
    display_device::omitted_ccd_path = "panel";
    if (mode == "absent-before") display_device::ccd_omissions = 1;
    if (mode == "absent-after") platf::before_native_open = [] { display_device::ccd_omissions = 1; };
    if (mode == "absent-twice") display_device::ccd_omissions = 2;
    if (mode == "empty-before") display_device::fail_next_reverse_lookup = true;
    if (mode == "empty-after") platf::before_native_open = [] { display_device::fail_next_reverse_lookup = true; };
    if (mode == "empty-twice") display_device::empty_reverse_lookups = 2;
    if (mode == "name-before") display_device::unrelated_name_failures = 1;
    if (mode == "name-after") platf::before_native_open = [] { display_device::unrelated_name_failures = 1; };
    if (mode == "name-twice") display_device::unrelated_name_failures = 2;
    if (mode == "id-before") display_device::missing_device_ids = 1;
    if (mode == "id-after") platf::before_native_open = [] { display_device::missing_device_ids = 1; };
    if (mode == "id-twice") display_device::missing_device_ids = 2;
    if (mode == "partial-final") platf::before_native_open = [] { display_device::missing_panel_names = 1; };
    if (mode == "partial-final-twice") platf::before_native_open = [] { display_device::missing_panel_names = 2; };
    if (mode == "duplicate-final") platf::before_native_open = [] { display_device::final_panel_conflict = "duplicate"; };
    if (mode == "reassigned-final") platf::before_native_open = [] { display_device::final_panel_conflict = "reassigned"; };
    if (mode == "ambiguous") display_device::active_devices["another-panel"] = "panel";
    if (mode == "reassigned") platf::before_native_open = [] {
      display_device::active_devices.erase("panel-device");
      display_device::active_devices["another-panel"] = "panel";
    };
    platf::native_attempts.clear();
    run.switch_display_event->raise(1);
    run.tick();
    const bool opens_panel = mode == "stable" || mode == "absent-before" || mode == "absent-after" ||
                           mode == "empty-before" || mode == "empty-after" ||
                           mode == "name-before" || mode == "name-after" ||
                           mode == "id-before" || mode == "id-after" || mode == "partial-final";
    check(run.disp && platf::opened_output == (opens_panel ? "panel" : "requested-output"), condition);
    if (opens_panel || mode.ends_with("-final") || mode == "partial-final-twice") {
      check(platf::native_attempts["panel"] == 1, "Final inventory runs after the panel opens");
    }
    if (mode == "absent-twice") check(platf::native_attempts["panel"] == 0, "Persistent absence blocks native open");
    display_device::omitted_ccd_path = {};
    display_device::ccd_omissions = 0;
    display_device::empty_reverse_lookups = 0;
    display_device::unrelated_name_failures = 0;
    display_device::missing_device_ids = 0;
    display_device::missing_panel_names = 0;
    display_device::final_panel_conflict = {};
    display_device::active_devices.erase("another-panel");
    display_device::active_devices["panel-device"] = "panel";
  }
  check_recovered_panel_binding(false);
  for (const std::string_view mode : {"panel", "stable", "changed", "subset-before",
                                      "subset-after", "subset-final", "subset-retained", "subset-persistent"}) {
    const bool cloned = mode != "panel";
    const bool change_membership = mode == "changed";
    run_t run(true);
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    if (cloned) display_device::active_devices["clone-target"] = "panel";
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    if (change_membership) {
      platf::before_native_open = [] {
        display_device::active_devices.erase("clone-target");
        display_device::active_devices["replacement-target"] = "panel";
      };
    }
    display_device::omitted_ccd_path = "clone-target";
    if (mode == "subset-before") display_device::ccd_omissions = 1;
    if (mode == "subset-after") platf::before_native_open = [] { display_device::ccd_omissions = 1; };
    if (mode == "subset-final") platf::before_native_open = [] {
      display_device::after_ccd_snapshot = [] { display_device::ccd_omissions = 1; };
    };
    if (mode == "subset-persistent") platf::before_native_open = [] { display_device::ccd_omissions = 2; };
    platf::native_attempts.clear();
    run.switch_display_event->raise(1);
    run.tick();
    const auto expected = change_membership || mode == "subset-persistent" ? "requested-output" : "panel";
    check(run.disp && platf::opened_output == expected && platf::native_attempts["panel"] == 1,
          change_membership ? "ManualSwitchToClonedSource rejects changed membership during open" :
          "ManualSwitchToClonedSource " + std::string(mode));
    if (mode == "subset-retained") display_device::ccd_omissions = 1;
    run.switch_display_event->raise(-1);
    run.tick();
    check(run.disp && platf::opened_output == expected, "ManualSwitchToClonedSource retains the verified output");
    platf::before_native_open = {};
    display_device::omitted_ccd_path = {};
    display_device::ccd_omissions = 0;
    display_device::active_devices.erase("clone-target");
    display_device::active_devices.erase("replacement-target");
  }
  for (const std::string_view mode : {"matching", "indirect", "unpublished", "source-changed", "clone-changed", "wrong-native"}) {
    run_t run(true);
    config::output_override = mode == "unpublished" ? "another-device" : "virtual-device";
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    display_device::source_adapters["requested-output"] = mode == "matching" ? nvidia : 7;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel", "ManualReturnToIndirectDisplay starts on the panel");
    if (mode == "source-changed") platf::before_native_open = [] {
      display_device::source_adapters["requested-output"] = 8;
    };
    if (mode == "clone-changed") platf::before_native_open = [] {
      display_device::active_devices["clone-target"] = "requested-output";
    };
    if (mode == "wrong-native") platf::next_native_adapter = amd;
    platf::native_attempts.clear();
    run.switch_display_event->raise(0);
    run.recreate();
    const auto expected = mode == "matching" || mode == "indirect" ? "requested-output" : "panel";
    check(run.disp && run.disp->adapter == nvidia && platf::opened_output == expected &&
            platf::native_attempts["requested-output"] == (mode == "unpublished" ? 0 : 1),
          "ManualReturnToIndirectDisplay requires published ownership, a stable source and the expected native adapter");
    config::output_override.reset();
    display_device::source_adapters.clear();
    display_device::active_devices.erase("clone-target");
    platf::before_native_open = {};
    platf::next_native_adapter.reset();
  }
  for (const bool compatible : {true, false}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    owners["requested-output"] = nvidia;
    owners["panel"] = amd;
    platf::persistent_ids.clear();
    compatible_adapters = {amd};
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.tick();
    check(run.disp && platf::opened_output == "panel", "LUID change starts on the panel without a PnP ID");
    owners["panel"] = new_amd;
    if (compatible) compatible_adapters.insert(new_amd);
    validated_adapter = 0;
    run.recreate();
    check(validated_adapter == new_amd, "LUID change validates the negotiated AV1 codec on the current owner");
    check(run.disp && run.disp->adapter == (compatible ? new_amd : nvidia) &&
            platf::opened_output == (compatible ? "panel" : "requested-output"),
          "LUID change keeps a compatible panel or resumes the published virtual output");
    config::output_override.reset();
  }
  {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.tick();
    run.switch_display_event->raise(-1);
    run.tick();
    check(run.disp && platf::opened_output == "panel", "ordinary restart retains the connected panel");
    run.recover_capture_display_event->raise("other-virtual-device");
    run.switch_display_event->raise(-1);
    run.tick();
    check(run.disp && platf::opened_output == "panel", "unrelated recovery retains the connected panel");
    capture_recovery::confirmation_t confirmation;
    confirmation.start(capture_recovery::observations().watch({"virtual-device"}), recovery_time);
    config::output_override = "VIRTUAL-DEVICE";
    run.display_names = {"panel", "requested-output"};
    run.recover_capture_display_event->raise("virtual-device");
    run.switch_display_event->raise(-1);
    run.tick();
    run.tick();
    check(run.disp && platf::opened_output == "requested-output" &&
            confirmation.poll(recovery_time) == capture_recovery::confirmation_status::confirmed,
          "owned recovery confirms a fresh frame on the published virtual output");
    config::output_override.reset();
  }
  for (const auto [request, owner, compatible] : {std::tuple {true, amd, true}, std::tuple {true, amd, false},
                                                   std::tuple {true, nvidia, true}, std::tuple {false, amd, true}}) {
    run_t run(true);
    run.display_names.emplace_back("panel");
    owners["requested-output"] = nvidia;
    owners["panel"] = owner;
    compatible_adapters = compatible ? std::set<int> {amd} : std::set<int> {};
    validated_adapter = 0;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    if (request) run.switch_display_event->raise(1);
    run.start(2);
    const auto expected = request && compatible ? "panel" : "requested-output";
    check(validated_adapter == (request && owner != nvidia ? owner : 0), "startup switch validates a different GPU");
    check(run.disp && platf::opened_output == expected, "startup switch opens only a compatible requested monitor");
    run.recreate();
    check(run.disp && platf::opened_output == expected, "an accepted startup switch survives an ordinary reinit");
  }
  for (const int return_owner : {amd, nvidia}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    platf::configured_adapters["amd-pnp"] = amd;
    owners["requested-output"] = amd;
    owners["panel"] = nvidia;
    compatible_adapters = {amd, nvidia};
    auto client = run.add(60, 0, amd, capture_source_e::active_output, true, "amd-pnp");
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel", "ManualSwitchPnpRecovery opens the panel");
    owners["requested-output"] = return_owner;
    platf::persistent_ids.erase(return_owner);
    run.switch_display_event->raise(0);
    run.recreate();
    check(run.disp && platf::opened_output == "requested-output", "ManualSwitchPnpRecovery returns to the original device");
    platf::configured_adapters["amd-pnp"] = new_amd;
    const auto expected_owner = return_owner == amd ? new_amd : nvidia;
    owners["requested-output"] = expected_owner;
    run.recreate();
    check(run.disp && run.disp->adapter == expected_owner && platf::opened_output == "requested-output",
          return_owner == amd ? "ManualSwitchPnpRecovery reopens the original device after its LUID changes" :
                                "ManualSwitchPnpRecovery keeps the distinct adapter when returning to the original output");
    config::output_override.reset();
  }
  for (const bool clone : {false, true}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    platf::persistent_ids.clear();
    owners["requested-output"] = amd;
    owners["panel"] = nvidia;
    if (clone) {
      display_device::source_adapters["panel"] = 7;
      display_device::active_devices["clone-target"] = "panel";
    }
    compatible_adapters = {nvidia, second_nvidia};
    auto client = run.add(60, 0, amd, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && run.disp->adapter == nvidia, "select independent panel before deferral");
    config::output_override.reset();
    owners["panel"] = second_nvidia;
    run.recreate();
    check(run.disp && platf::opened_output == "panel" && run.disp->adapter == second_nvidia,
          "retain validated panel or clone across renderer restart without a published fallback");
    display_device::source_adapters.erase("panel");
    display_device::active_devices.erase("clone-target");
  }
  for (const auto [owner, missing_pnp, restart] : {
         std::tuple {amd, true, true}, {amd, false, true}, {amd, true, false}, {nvidia, true, false}}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    platf::configured_adapters["amd-pnp"] = amd;
    platf::persistent_ids = missing_pnp ? std::map<int, std::string> {} : std::map<int, std::string> {{amd, "amd-pnp"}};
    owners["requested-output"] = amd;
    owners["panel"] = owner;
    compatible_adapters = {nvidia};
    auto client = run.add(60, 0, amd, capture_source_e::active_output, true, "amd-pnp");
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel" && run.disp->adapter == owner,
          "ManualPanelPnpRecovery opens the selected panel");
    if (restart) {
      platf::configured_adapters["amd-pnp"] = new_amd;
      platf::persistent_ids = {{new_amd, "amd-pnp"}};
      owners["requested-output"] = owners["panel"] = new_amd;
      platf::before_matching_native_open = [] { platf::miss_renderer_once = true; };
    }
    run.recreate();
    check(run.disp && platf::opened_output == "panel" && run.disp->adapter == (restart ? new_amd : owner),
          "ManualPanelPnpRecovery reopens the same panel after re-enumeration or an ordinary reinit");
    config::output_override.reset();
    platf::persistent_ids.clear();
  }
  for (const bool owner_changed : {false, true}) {
    run_t run(true);
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    platf::configured_adapters["amd-pnp"] = amd;
    platf::persistent_ids = {{amd, "amd-pnp"}};
    owners["requested-output"] = nvidia;
    owners["panel"] = amd;
    compatible_adapters = {amd};
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.tick();
    check(run.disp && platf::opened_output == "panel", "ManualPanelLostOwnerWithPnp starts on the panel");
    if (owner_changed) owners["panel"] = new_amd;
    else platf::failed_output = "panel";
    platf::native_attempts.clear();
    run.recreate();
    check(run.disp && platf::opened_output == "requested-output" && platf::native_attempts["panel"] == 2,
          owner_changed ? "ManualPanelLostOwnerWithPnp recovers after the owner changes" :
                          "ManualPanelLostOwnerWithPnp recovers after repeated native open failures");
    platf::failed_output.clear();
    config::output_override.reset();
    platf::persistent_ids.clear();
  }
  for (const std::string_view topology : {"unique", "recreated", "cloned", "changed", "superseded"}) {
    run_t run(true);
    const std::string device_id = topology == "unique" ? "virtual-device" : "replacement-virtual-device";
    config::output_override = "virtual-device";
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.tick();
    check(run.disp && platf::opened_output == "panel", "WebRtcRecreationAfterPanelSwitch starts on the panel");
    display_device::active_devices = {{device_id, "recovered-output"}, {"panel-device", "panel"},
                                      {"other-monitor", "requested-output"}};
    if (topology != "unique" && topology != "recreated") {
      display_device::active_devices["clone-target"] = "recovered-output";
    }
    run.display_names = {"panel", "requested-output", "recovered-output"};
    owners["recovered-output"] = nvidia;
    mail::manager = {run.switch_display_event, run.recover_capture_display_event};
    notify_webrtc_recreation(device_id);
    if (topology == "changed") platf::before_native_open = [] {
      display_device::active_devices.erase("clone-target");
    };
    if (topology == "superseded") platf::before_native_open = [&] {
      config::set_runtime_output_name_override_with_lease(device_id);
    };
    platf::native_attempts.clear();
    if (topology == "changed") run.recreate(1);
    else run.tick();
    check(config::output_override == device_id && platf::native_attempts["recovered-output"] == 1 &&
            (topology == "changed" ? !run.disp :
             run.disp && platf::opened_output == (topology == "superseded" ? "panel" : "recovered-output")),
          "WebRtcRecreationAfterPanelSwitchSharedSource requires stable membership and the current recovery lease");
    if (topology == "changed") {
      run.recreate(1);
      check(run.disp && platf::opened_output == "recovered-output",
            "WebRtcRecreationAfterPanelSwitchSharedSource retries a newly stable recovery source");
    }
    platf::before_native_open = {};
    display_device::active_devices = {{"virtual-device", "requested-output"}, {"panel-device", "panel"}};
    config::output_override.reset();
  }
  for (const std::string_view outcome : {"same-gpu", "compatible", "incompatible", "explicit-name", "explicit-pnp",
                                        "changed-source", "superseded", "unmarked"}) {
    run_t run(true);
    config::set_runtime_output_name_override_with_lease("virtual-device");
    owners["requested-output"] = owners["recovered-output"] = nvidia;
    const int panel_owner = outcome == "same-gpu" ? nvidia : outcome == "explicit-name" ? amd : second_nvidia;
    owners["panel"] = panel_owner;
    if (outcome == "explicit-name") config::video.adapter_name = "NVIDIA";
    if (outcome == "explicit-pnp") {
      config::video.adapter_pnp_id = "virtual-pnp";
      platf::configured_adapters["virtual-pnp"] = nvidia;
    }
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    check(run.disp && platf::opened_output == "requested-output", "DeferredRecreationAcrossCompatibleAdapters starts on the virtual output");
    platf::locked = true;
    const auto &device_id = display_device::virtual_uuid;
    display_device::active_devices = {{device_id, "recovered-output"}, {"panel-device", "panel"}};
    run.display_names = {"panel", "recovered-output"};
    mail::manager = {run.switch_display_event, run.recover_capture_display_event};
    if (outcome == "unmarked") config::set_runtime_output_name_override_with_lease(device_id);
    else notify_webrtc_recreation(device_id);
    if (outcome == "changed-source") platf::before_matching_native_open = [] {
      display_device::active_devices["clone-target"] = "panel";
    };
    if (outcome == "superseded") platf::before_matching_native_open = [&] {
      config::set_runtime_output_name_override_with_lease(device_id);
    };
    compatible_adapters = outcome == "incompatible" ? std::set<int> {} : std::set<int> {panel_owner};
    validated_adapter = 0;
    run.recreate(1);
    const bool opens = outcome == "same-gpu" || outcome == "compatible";
    const bool validates = outcome == "compatible" || outcome == "incompatible" || outcome == "changed-source" || outcome == "superseded";
    check(!config::output_override && validated_adapter == (validates ? panel_owner : 0) &&
          (opens ? run.disp && run.disp->adapter == panel_owner && platf::opened_output == "panel" : !run.disp),
          "DeferredRecreationAcrossCompatibleAdapters opens only a verified compatible panel while locked");
    check(run.capture_ctxs.front().config.required_capture_adapter == platf::adapter_id_t {0, nvidia} &&
          probe_cache.pending_virtual_display_adapter_hint && probe_cache.pending_virtual_display_adapter_hint->LowPart == nvidia,
          "DeferredRecreationAcrossCompatibleAdapters retains the virtual capture and probe bindings");
    platf::before_matching_native_open = {};
    display_device::active_devices.erase("clone-target");
    platf::locked = false;
    check(config::reapply_on_unlock(), "DeferredRecreationAcrossCompatibleAdapters publishes the replacement UUID");
    // Leave the panel first after a temporary rebind to exercise UUID-based recovery.
    if (outcome != "compatible") run.display_names = {"recovered-output", "panel"};
    run.recreate();
    check(config::output_override == device_id && run.disp && run.disp->adapter == nvidia && platf::opened_output == "recovered-output",
          "DeferredRecreationAcrossCompatibleAdapters resumes the recovered UUID on the original adapter");
    config::video.adapter_name.clear();
    config::video.adapter_pnp_id.clear();
    platf::configured_adapters.erase("virtual-pnp");
    display_device::active_devices = {{"virtual-device", "requested-output"}, {"panel-device", "panel"}};
    config::set_runtime_output_name_override_impl(std::nullopt);
  }

  for (const std::string_view superseded : {"never", "while-locked", "during-open"}) {
    run_t run(true);
    config::set_runtime_output_name_override_with_lease("virtual-device");
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = owners["recovered-output"] = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.tick();
    check(run.disp && platf::opened_output == "panel", "DeferredRecreationAfterPanelSwitch starts on the panel");
    platf::locked = true;
    const auto &device_id = display_device::virtual_uuid;
    display_device::active_devices = {{device_id, "recovered-output"}, {"panel-device", "panel"},
                                      {"other-monitor", "requested-output"}};
    run.display_names = {"panel", "requested-output", "recovered-output"};
    mail::manager = {run.switch_display_event, run.recover_capture_display_event};
    notify_webrtc_recreation(device_id);
    run.tick();
    check(!config::output_override && run.disp && platf::opened_output == "panel",
          "DeferredRecreationAfterPanelSwitch retains the panel while locked");
    run.recover_capture_display_event->raise("other-virtual-device");
    run.switch_display_event->raise(-1);
    run.tick();
    check(run.disp && platf::opened_output == "panel",
          "DeferredRecreationAfterPanelSwitch ignores unrelated recovery");
    if (superseded == "while-locked") config::set_runtime_output_name_override_with_lease(device_id);
    platf::locked = false;
    check(config::reapply_on_unlock(), "DeferredRecreationAfterPanelSwitch publishes the deferred override");
    if (superseded == "during-open") {
      platf::before_native_open = [&] { config::set_runtime_output_name_override_with_lease(device_id); };
    }
    run.switch_display_event->raise(-1);
    run.tick();
    check(config::output_override == device_id && run.disp &&
          platf::opened_output == (superseded == "never" ? "recovered-output" : "panel"),
          superseded == "never" ? "DeferredRecreationAfterPanelSwitch opens the recreated UUID on unlock" :
                                   "DeferredRecreationAfterPanelSwitch discards a superseded lease for the same UUID");
    platf::before_native_open = {};
    display_device::active_devices = {{"virtual-device", "requested-output"}, {"panel-device", "panel"}};
    config::set_runtime_output_name_override_impl(std::nullopt);
  }
  {
    run_t run(true);
    run.display_names.emplace_back("panel");
    owners["requested-output"] = owners["panel"] = nvidia;
    auto client = run.add(60, 0, nvidia, capture_source_e::active_output, true);
    run.start();
    run.switch_display_event->raise(1);
    run.recreate();
    check(run.disp && platf::opened_output == "panel", "manually selected panel opens before recovery");
    run.switch_display_event->raise(0);
    run.recreate();
    check(run.disp && platf::opened_output == "requested-output", "manual switch back opens the original virtual monitor");
    display_device::active_devices = {{"replacement-virtual-device", "recovered-output"},
                                      {"other-monitor", "requested-output"}, {"panel-device", "panel"}};
    run.display_names.insert(run.display_names.begin(), "recovered-output");
    owners["recovered-output"] = nvidia;
    run.switch_display_event->raise(-1);
    run.recreate();
    check(run.disp && platf::opened_output == "recovered-output", "recovery follows the recreated virtual monitor past a recycled name");
    display_device::active_devices = {{"virtual-device", "requested-output"}, {"panel-device", "panel"}};
  }
  for (const bool exact : {false, true}) {
    for (const auto destination : {std::pair {amd, false}, std::pair {amd, true}, std::pair {nvidia, true}}) {
      const auto [owner, compatible] = destination;
      run_t run(true);
      run.display_names.emplace_back("panel");
      owners["requested-output"] = nvidia;
      owners["panel"] = owner;
      platf::persistent_ids[amd] = "amd-pnp";
      platf::configured_adapters["amd-pnp"] = amd;
      compatible_adapters = compatible ? std::set<int> {amd} : std::set<int> {};
      validated_adapter = 0;
      const auto source = exact ? video::capture_source_e::exact_output : video::capture_source_e::active_output;
      auto client = run.add(60, 0, nvidia, source, true);
      run.start();
      if (!run.disp) return 1;
      run.switch_display_event->raise(1);
      check(run.tick() == exact, "exact-output hardware capture ignores a manual switch");
      check(validated_adapter == (exact || owner == nvidia ? 0 : owner),
            "a cross-GPU switch tests the negotiated codec on the destination");
      const auto expected = !exact && compatible ? "panel" : "requested-output";
      check(run.disp && platf::opened_output == expected, "hardware switch uses only a compatible destination");
      run.recreate();
      check(run.disp && platf::opened_output == expected, "reopen preserves the accepted hardware display");
      if (!exact && compatible) {
        run.display_names.pop_back();
        run.recreate();
        run.recreate();
        check(run.disp && platf::opened_output == "requested-output", "capture falls back when the switched display is removed");
      }
    }
  }
  for (bool event_driven : {false, true}) {
    {
      run_t run(event_driven);
      auto first = run.add(30); run.start(); first->stop();
      check(run.tick(), "empty callback must retain worker while admission queue stays open");
      auto pending = run.add(60, 6000); run.tick();
      check(run.at(60), "late join after empty callback still receives capture");
    }
    {
      run_t run(event_driven);
      auto first = run.add(30); auto pending = run.add(60, 6000);
      first->stop(); run.start();
      check(bool(run.disp), "stopped initial subscriber must not strand pending live join");
      if (run.disp) check(run.at(60), "pending live join supplies initial demand");
      check(pending->running(), "admitted pending subscriber stays live");
    }
    {
      run_t run(event_driven);
      auto first = run.add(30); run.start(); auto pending = run.add(60, 6000);
      first->stop(); run.capture_ctxs.clear(); run.recreate();
      check(run.at(60), "empty retry vector must admit queued live join");
      check(pending->running(), "retry keeps pending join live");
      check(platf::peak_active == 1, "pending retry never overlaps producers");
    }
    {
      run_t run(event_driven, {120000, 1001}, 120);
      auto automatic = run.add(60); run.start();
      check(run.at(60000, 1001), "automatic60 adjusts to actual fractional desktop");
      auto strict = run.add(60, 6000); run.tick();
      check(run.at(60), "strict60 join promotes automatic59.94 to exact60");
      strict->stop(); run.tick();
      check(run.at(60000, 1001), "strict departure restores automatic adjustment");
      check(platf::peak_active == 1, "auto/strict transitions keep one producer");
    }
    {
      run_t run(event_driven, {120000, 1001}, 120);
      auto strict = run.add(60, 6000); run.start(); auto automatic = run.add(60); run.tick();
      check(run.at(60) && platf::generations == 1, "strict-first join preserves exact60 without recreation");
      strict->stop(); run.tick();
      check(run.at(60000, 1001), "strict-first departure adopts automatic59.94");
    }
    {
      run_t run(event_driven, {120000, 1001}, 120);
      auto automatic = run.add(60); run.start(); auto strict = run.add(60, 5995); run.tick();
      check(run.at(5995, 100), "strict59.95 exceeds adjusted auto60 even with lower nominal rate");
      run.recreate();
      check(run.at(5995, 100), "fractional retry selects effective maximum");
    }
    {
      run_t run(event_driven, {120, 1}, 120);
      auto automatic = run.add(60); run.start(); auto strict = run.add(60, 6000); run.tick();
      check(run.at(60) && platf::generations == 1, "integral desktop keeps equal effective auto/strict pace");
    }
    {
      run_t run(event_driven);
      auto low = run.add(30); run.start();
      check(run.at(30), "solo30");
      auto high = run.add(60); run.tick();
      std::cout << "30->60 event_driven=" << event_driven << " simulated_packets=60 distinct_capture_ids=" << run.distinct_capture_ids(60) << '\n';
      check(run.at(60), "30->60 raises capture rate");
      check(run.distinct_capture_ids(60) == 60, "60 distinct source IDs rather than repeated packets");
      low->stop(); run.tick();
      check(run.at(60), "first low-rate client departure retains high-rate demand");
      run.recreate();
      check(run.at(60), "display recreation recomputes live demand");
      check(run.capture_ctxs.front().config.framerate == 60, "encoder config preserved after first departure");
      check(platf::peak_active == 1, "one producer during promotion and recreation");
    }
    {
      run_t run(event_driven);
      auto high = run.add(60); run.start(); auto low = run.add(30); run.tick();
      check(run.at(60), "60->30 preserves maximum demand");
      check(platf::generations == 1, "lower join does not recreate");
      high->stop(); run.tick();
      check(run.at(30), "fast first consumer departure lowers demand");
      check(run.distinct_capture_ids(60) == 30, "lower demand still distinguishes repeated packets");
      check(platf::peak_active == 1, "one producer during departure");
    }
    {
      run_t run(event_driven);
      auto first = run.add(60); run.start(); auto second = run.add(60); run.tick();
      check(run.at(60) && platf::generations == 1, "equal-rate join does not recreate");
      first->stop(); run.tick();
      check(run.at(60) && platf::generations == 1, "equal first departure does not recreate");
    }
    {
      run_t run(event_driven);
      auto fractional = run.add(60, 5994); run.start();
      check(run.at(60000, 1001), "fractional solo rate");
      auto integer = run.add(60); run.tick();
      check(run.at(60), "integer60 exceeds 59.94 despite equal integer fields");
      integer->stop(); run.tick();
      check(run.at(60000, 1001), "restore fractional demand after faster departure");
      check(run.capture_ctxs.front().config.framerateX100 == 5994, "original fractional encoder config retained");
      check(platf::peak_active == 1, "fractional transitions never overlap producers");
    }
    {
      run_t run(event_driven);
      auto fractional = run.add(120, 11988); run.start();
      check(run.at(120000, 1001), "119.88 solo rate");
      auto integer = run.add(120); run.tick();
      check(run.at(120), "120 exceeds 119.88 despite equal integer fields");
      integer->stop(); run.tick();
      check(run.at(120000, 1001), "restore 119.88 after faster departure");
      check(platf::peak_active == 1, "119.88 transitions never overlap producers");
    }
    {
      run_t run(event_driven);
      auto first = run.add(24, 2397); run.start(); auto second = run.add(24, 2398); run.tick();
      check(run.at(24000, 1001) && platf::generations == 1, "equivalent fractional aliases avoid recreation");
    }
  }
  check(platf::active == 0, "final producer released");
  check_retained_output(true);
  check_retained_output(false);
  check_managed_inventory();
  if (!failures) std::cout << "PASS: adapter selection, pending admission, Windows pacing and single producer\n";
  return failures ? 1 : 0;
}
'''


def run_fixture(root, compiler='g++', scenario=None, include_dirs=()):
    includes = ['-I' + path for path in include_dirs if path]
    text = fixture(root)
    # Before the repair these helpers do not exist. They are unused by the
    # shipping callback, allowing the exact same fixture to expose its behavior.
    if 'capture_config_for_consumers' not in (root / 'src/video_capture_source.h').read_text():
        text = text.replace('using video::capture_config_for_consumers;', '').replace('using video::same_capture_pacing;', '').replace('using video::same_capture_demand;', '')
    if 'await_capture_config' not in (root / 'src/video_capture_source.h').read_text():
        text = text.replace('using video::await_capture_config;', '')
    with tempfile.TemporaryDirectory(prefix='capture-demand-') as directory:
        directory = Path(directory)
        # Compile the actual header with minimal SDK types. The config slice must
        # resolve its own declarations, independently of the classifier definition.
        (directory / 'winsock2.h').touch()
        (directory / 'windows.h').write_text('''
#pragma once
using HRESULT = long;
using LSTATUS = long;
using LONG = long;
using HANDLE = void *;
struct GUID {};
struct LUID {};
constexpr HRESULT E_NOTIMPL = -1;
constexpr LONG ERROR_NOT_SUPPORTED = 50;
''')
        config_source = directory / 'config_declarations.cpp'
        config_source.write_text(config_declaration_fixture(root))
        config_check = subprocess.run([compiler, '-std=c++23', '-fsyntax-only', '-I' + str(directory),
                                       '-I' + str(root), '-I' + str(root / 'src'), *includes, str(config_source)],
                                      capture_output=True, text=True)
        if config_check.returncode:
            raise AssertionError(config_check.stderr)
        source = directory / 'fixture.cpp'
        source.write_text(text)
        binary = directory / 'fixture'
        build = subprocess.run([compiler, '-std=c++23', '-pthread', '-I' + str(root), *includes, str(source),
                                str(root / 'src/video_policy.cpp'), '-o', str(binary)],
                               capture_output=True, text=True)
        if build.returncode:
            raise AssertionError(build.stderr)
        result = subprocess.run([str(binary)] + ([scenario] if scenario else []), capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stderr)
        print(result.stdout, end='')


class VideoCaptureDemandTest(unittest.TestCase):
    def test_manual_replacement_restart(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='manual-replacement-restart')

    def test_admitted_renderer_identity(self):
        for transition in ("panel-retry-same", "identity-ambiguous", "identity-conflict", "identity-unknown"):
            with self.subTest(transition=transition):
                run_fixture(Path(__file__).resolve().parents[2], scenario=transition)

    def test_repeated_transitions(self):
        for transition in ("independent", "return-intervening", "panel-retry", "direct-restart", "direct-again", "panel-gone"):
            with self.subTest(transition=transition):
                run_fixture(Path(__file__).resolve().parents[2], scenario=transition)

    def test_replacement_demand_alias(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='replacement-demand-alias')

    def test_fresh_after_current(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='fresh-after-current')

    def test_fresh_after_original(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='fresh-after-original')

    def test_fresh_after_new(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='fresh-after-new')

    def test_manual_return_after_recovery(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='manual-return-after-recovery')

    def test_renderer_refresh_after_migration(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='renderer-refresh-after-migration')

    def test_manual_return_migration_before_recovery(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='manual-return-migration')

    def test_published_replacement_repeated_restart(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='published-repeated')

    def test_published_replacement_single_restart(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='published-single')

    def test_published_replacement_stale_lease(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='published-stale-lease')

    def test_panel_return_to_restarted_replacement(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='published-panel')

    def test_panel_return_control(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='published-panel-control')

    def test_panel_return_superseded_publication(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='published-panel-boundary')

    def test_retained_clone(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='retained-clone')

    def test_retained_panel(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='retained-panel')

    def test_retained_panel_return(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='retained-return')

    def test_managed_inventory(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='managed-inventory')

    def test_clone_healthy(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='clone-healthy')

    def test_clone_identity_boundary(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='clone-boundary')

    def test_complete_inventory(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='inventory-healthy')

    def test_persistent_inventory_failure(self):
        run_fixture(Path(__file__).resolve().parents[2], scenario='inventory-boundary')


if __name__ == '__main__':
    run_fixture(Path(sys.argv[1]).resolve(), sys.argv[2] if len(sys.argv) > 2 else 'g++',
                include_dirs=sys.argv[3].split(';') if len(sys.argv) > 3 else ())
