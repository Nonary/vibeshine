"""CPU regression fixture for shared capture demand and adapter selection.

Compile the actual async subscription callback, display-create/reset calls and
Windows rate initialization/selection with a fake display. Count distinct
capture IDs separately from simulated encoded packets; never open a display.
"""
from pathlib import Path
import subprocess
import sys
import tempfile


def block(text, marker):
    start = text.index(marker)
    opening = text.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end + 1]


def fixture(root):
    video = (root / 'src/video.cpp').read_text()
    capture = block(video, '  void captureThread(')
    callback = block(capture, 'auto push_captured_image_callback = ')
    create = next(line.strip() for line in capture.splitlines() if 'disp = platf::display(' in line)
    reset = next(line.strip() for line in capture.splitlines() if 'reset_display(disp,' in line)
    initial_loop = capture.index('while (capture_ctx_queue->running()) {')
    initial = capture[capture.index('{', initial_loop) + 1:capture.index('if (capture_config.capture_source', initial_loop)]
    reinit = capture.index('case platf::capture_e::reinit:')
    retry_loop = capture.index('while (capture_ctx_queue->running()) {', capture.index('std::size_t display_retry_failures = 0;', reinit))
    retry = capture[capture.index('{', retry_loop) + 1:capture.index('// Release the display before', retry_loop)]
    switch_output = capture[capture.index('// Process any pending display switch', retry_loop):capture.index('if (disp) {', capture.index(reset, retry_loop))]
    switch_helper = (block(capture, 'const auto try_hardware_display_switch = ') + ';'
                     if 'const auto try_hardware_display_switch = ' in capture else '')
    switch_policy = capture[capture.index('const auto manual_switch_selection'):capture.index('// Get all the monitor names')]
    switch_policy = switch_policy.removeprefix('const auto ')
    # The existing production reinit must release the old producer first.
    assert capture.index('disp.reset();', retry_loop) < capture.index(reset, retry_loop)
    windows = (root / 'src/platform/windows/display_base.cpp').read_text()
    display_factory = windows[windows.index('  std::shared_ptr<display_t> display('):windows.index('    const auto &capture_mode = config::video.capture;')]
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
#include "src/video_policy.h"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <future>
#include <map>
#include <set>
#include <vector>
using namespace std::chrono_literals;
#define _WIN32 1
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
struct adapter_id_t { int high_part, low_part; bool operator==(const adapter_id_t &) const = default; };
enum class mem_type_e { dxgi, system };
}
namespace config {
struct { std::string adapter_name, adapter_pnp_id; } video;
}
struct config_t {
  int framerate = 30;
  int framerateX100 = 0;
  int encodingFramerate = 30000;
  int width = 1920;
  video::capture_source_e capture_source = video::capture_source_e::active_output;
  std::optional<platf::adapter_id_t> required_capture_adapter;
  std::string required_capture_adapter_pnp_id;
  std::optional<unsigned> capture_adapter_hint_lease;
  int videoFormat = 0;
};
namespace video { using config_t = ::config_t; }
using video::capture_source_e;
namespace platf {
struct img_t { int capture_id; };
int active = 0, peak_active = 0, generations = 0;
struct LUID { int LowPart, HighPart; };
struct adapter_resolution_t {
  std::optional<LUID> luid;
  std::string pnp_id {};
  explicit operator bool() const { return luid.has_value(); }
};
std::map<std::string, int> output_owners {{"requested-output", 0}};
std::map<std::string, int> configured_adapters;
std::map<int, std::string> persistent_ids;
std::string opened_output;
adapter_resolution_t resolve_output_adapter(const std::string &output) {
  const auto found = output_owners.find(output);
  if (found == output_owners.end()) return {};
  return {LUID {found->second, 0}, persistent_ids[found->second]};
}
adapter_resolution_t resolve_adapter(const std::string &name, const std::string &pnp) {
  const auto found = configured_adapters.find(pnp.empty() ? name : pnp);
  return {found == configured_adapters.end() ? std::nullopt : std::optional {LUID {found->second, 0}}};
}
DXGI_RATIONAL desktop_refresh {0, 1};
int desktop_refresh_rounded = 0;
struct display_t {
  int adapter = 0;
  int recovery_capture_instance = 0;
  auto capture_adapter_id() const { return adapter_id_t {0, adapter}; }
  bool is_codec_supported(const std::string &, const config_t &) const { return true; }
  int client_frame_rate = 0;
  DXGI_RATIONAL client_frame_rate_strict {0, 0};
  DXGI_RATIONAL display_refresh_rate {0, 1};
  int display_refresh_rate_rounded = 0;
  explicit display_t(const config_t &config) {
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
  const auto owner = resolve_output_adapter(display_name).luid;
  if (!owner || (required_adapter_luid && required_adapter_luid->LowPart != owner->LowPart)) return {};
  opened_output = display_name;
  auto display = std::make_shared<display_t>(config);
  display->adapter = owner->LowPart;
  return display;
}
}
platf::adapter_id_t adapter_id_from_luid(const platf::LUID &luid) {
  return {luid.HighPart, luid.LowPart};
}
namespace mail {
auto process_shutdown_event() { return std::shared_ptr<safe::signal_t> {}; }
}
namespace capture_recovery {
struct observations_t { int begin_capture() { return 1; } };
observations_t observations() { return {}; }
}
void reset_display(std::shared_ptr<platf::display_t> &disp, platf::mem_type_e type, const std::string &name,
                   const config_t &config, const std::optional<platf::adapter_id_t> &required_adapter = std::nullopt) {
  disp = platf::display(type, name, config, required_adapter);
}
using image_event_t = safe::event_t<std::shared_ptr<platf::img_t>>;
struct formats_t { platf::mem_type_e dev_type = platf::mem_type_e::dxgi; };
struct encoder_t {
  formats_t *platform_formats;
  struct codec_t {
    std::string name;
    int capability_flags() const { return 0; }
  };
  codec_t codec_from_config(const config_t &) const { return {"av1"}; }
};
std::set<int> compatible_adapters;
int validated_adapter = 0;
int validate_config(std::shared_ptr<platf::display_t> disp, const encoder_t &, const config_t &config,
                    safe::signal_t *, int, bool &) {
  validated_adapter = disp->adapter;
  return config.videoFormat == 2 && compatible_adapters.contains(disp->adapter) ? 0 : -1;
}
void wait_before_display_retry(std::size_t &) {}
void observe_recovery_capture_frame(const std::string &, int) {}
struct capture_ctx_t { std::shared_ptr<image_event_t> images; config_t config; };
using video::capture_config_for_consumers;
using video::same_capture_pacing;
using video::same_capture_demand;
using video::await_capture_config;
int failures = 0;
void check(bool value, const char *label) {
  if (!value) { ++failures; std::cerr << "FAIL: " << label << '\n'; }
}
struct run_t {
  std::vector<capture_ctx_t> capture_ctxs;
  std::shared_ptr<safe::queue_t<capture_ctx_t>> capture_ctx_queue = std::make_shared<safe::queue_t<capture_ctx_t>>(30);
  std::shared_ptr<platf::display_t> disp;
  config_t producer_config {};
  formats_t formats;
  encoder_t encoder {&formats};
  std::vector<std::string> display_names {"requested-output"};
  int display_p = 0;
  bool event_driven_capture;
  bool artificial_reinit = false;
  video::policy::capture_selection_e manual_switch_selection;
  auto add(int fps, int x100 = 0, std::optional<int> adapter = std::nullopt,
           video::capture_source_e source = video::capture_source_e::active_output,
           bool automatic_hardware = false, std::string pnp_id = {}) {
    auto images = std::make_shared<image_event_t>();
    config_t config {fps, x100, fps * 1000};
    if (adapter) {
      config.required_capture_adapter = platf::adapter_id_t {0, *adapter};
      config.required_capture_adapter_pnp_id = pnp_id.empty() ? config::video.adapter_pnp_id : pnp_id;
    }
    if (automatic_hardware) {
      config.capture_adapter_hint_lease = 1;
      config.videoFormat = 2;
    }
    config.capture_source = source;
    if (capture_ctxs.empty() && !disp) capture_ctxs.push_back({images, config});
    else check(capture_ctx_queue->try_raise(capture_ctx_t {images, config}), "admit consumer");
    return images;
  }
  explicit run_t(bool event_driven, DXGI_RATIONAL refresh = {0, 1}, int rounded = 0): event_driven_capture(event_driven) {
    check(platf::active == 0, "previous producer released");
    platf::peak_active = 0; platf::generations = 0;
    platf::desktop_refresh = refresh; platf::desktop_refresh_rounded = rounded;
  }
''' + pacing_method + r'''
  void start() {
''' + initial + switch_policy + create + r'''
  }
  void recreate() {
    std::size_t display_retry_failures = 0;
''' + switch_helper + r'''
    do {
''' + retry + r'''
    disp.reset();
    // Model the refreshed list preferring the primary virtual output.
    display_p = 0;
''' + switch_output + r'''
    } while (false);
  }
  std::optional<std::string> switched_output;
  platf::adapter_resolution_t switched_adapter;
  std::shared_ptr<safe::event_t<int>> switch_display_event = std::make_shared<safe::event_t<int>>();
  std::uint64_t switch_display_generation = 0;
  std::optional<std::string> pending_switch_output;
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
int main() {
''' + parity + r'''
  constexpr int amd = 1, nvidia = 2, new_amd = 3;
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

  for (const auto type : {platf::mem_type_e::system, platf::mem_type_e::dxgi}) {
    for (const bool persistent : {false, true}) {
      if (!persistent && type == platf::mem_type_e::dxgi) continue;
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
  if (!failures) std::cout << "PASS: adapter selection, pending admission, Windows pacing and single producer\n";
  return failures ? 1 : 0;
}
'''


def main():
    root = Path(sys.argv[1]).resolve()
    compiler = sys.argv[2] if len(sys.argv) > 2 else 'g++'
    text = fixture(root)
    # Before the repair these helpers do not exist. They are unused by the
    # shipping callback, allowing the exact same fixture to expose its behavior.
    if 'capture_config_for_consumers' not in (root / 'src/video_capture_source.h').read_text():
        text = text.replace('using video::capture_config_for_consumers;', '').replace('using video::same_capture_pacing;', '').replace('using video::same_capture_demand;', '')
    if 'await_capture_config' not in (root / 'src/video_capture_source.h').read_text():
        text = text.replace('using video::await_capture_config;', '')
    with tempfile.TemporaryDirectory(prefix='capture-demand-') as directory:
        source = Path(directory) / 'fixture.cpp'
        source.write_text(text)
        binary = Path(directory) / 'fixture'
        subprocess.run([compiler, '-std=c++23', '-pthread', '-I' + str(root), str(source),
                        str(root / 'src/video_policy.cpp'), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    main()
