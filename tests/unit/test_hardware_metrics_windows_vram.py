#!/usr/bin/env python3
"""Execute production Windows PDH and KMT sampling and GPU association.

Windows types and dynamically loaded OS functions are fixture boundaries. The
production collectors and sampling code are compiled against these fakes.
"""
import pathlib
import subprocess
import sys
import tempfile
import unittest

project_args = sys.argv[1:] if __name__ == "__main__" else []
root = pathlib.Path(project_args[0]) if project_args else pathlib.Path(__file__).resolve().parents[2]
compiler = project_args[1] if len(project_args) > 1 else "c++"
source = (root / "src/platform/windows/host_stats.cpp").read_text()


def between(first, last):
    begin = source.index(first)
    return source[begin:source.index(last, begin)]


kmt_types = between("  namespace kmt {", "  class d3dkmt_gpu_stats_t {")
kmt_class = between("  class d3dkmt_gpu_stats_t {", "  /**\n   * @brief NVIDIA NVML temperature")
fallback = between("      // Fallback B: D3DKMT segment residency", "      if (vram_source && (!_logged_vram_source")
association = between('      // NVML fallbacks are not matched to the DXGI adapter;', "      s.gpu_temp_c = _kmt.gpu_temp_c();")
program = r'''
#include <algorithm>
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string_view>
#include "src/host_stats_types.h"
using UINT = std::uint32_t;
using UINT32 = std::uint32_t;
using ULONG = std::uint32_t;
using UINT64 = std::uint64_t;
using ULONGLONG = std::uint64_t;
using UCHAR = unsigned char;
using LONG = std::int32_t;
using VOID = void;
using HANDLE = void *;
using HMODULE = void *;
struct LUID { std::uint32_t LowPart; std::int32_t HighPart; };
#define APIENTRY
constexpr int LOAD_LIBRARY_SEARCH_SYSTEM32 = 0;
HMODULE LoadLibraryExW(const wchar_t *, void *, int) { return reinterpret_cast<void *>(1); }
void *GetProcAddress(HMODULE, const char *);
''' + kmt_types + r'''
enum class query_mode_t { zero, positive, failed_adapter, failed_segment, aperture, empty };
query_mode_t mode;
int adapter_calls, segment_calls, nvml_calls;
LONG fake_query(const kmt::query_statistics_t *query) {
  assert(query->adapter_luid.LowPart == 17 && query->adapter_luid.HighPart == 3);
  // OS API fills an out union through the const pointer ABI used by production.
  auto &result = const_cast<kmt::query_statistics_t *>(query)->query_result;
  if (query->type == kmt::QUERYSTATISTICS_ADAPTER) {
    ++adapter_calls;
    if (mode == query_mode_t::failed_adapter) return -1;
    result.adapter_information.nb_segments = 1;
  } else {
    assert(query->type == kmt::QUERYSTATISTICS_SEGMENT && query->segment_id == 0);
    ++segment_calls;
    if (mode == query_mode_t::failed_segment) return -1;
    result.segment_information.aperture = mode == query_mode_t::aperture;
    result.segment_information.commit_limit = mode == query_mode_t::empty ? 0 : 4096;
    result.segment_information.bytes_resident = mode == query_mode_t::positive ? 512 : 0;
  }
  return 0;
}
void *GetProcAddress(HMODULE, const char *name) {
  return std::strcmp(name, "D3DKMTQueryStatistics") == 0 ? reinterpret_cast<void *>(&fake_query) : nullptr;
}
''' + kmt_class + r'''
struct nvml_t {
  struct memory_t { std::uint64_t used, total; };
  static nvml_t &instance() { static nvml_t value; return value; }
  memory_t gpu_memory(std::uint64_t) { ++nvml_calls; return {128, 4096}; }
};
platf::client_gpu_stats_t sample(d3dkmt_gpu_stats_t &_kmt, std::uint64_t _vram_total_cached = 4096) {
  platf::host_stats_t s;
  s.vram_total_bytes = _vram_total_cached;
  platf::client_gpu_stats_t gpu;
  const char *vram_source = nullptr;
''' + fallback + association + r'''
  return gpu;
}
int main() {
  for (auto current : {query_mode_t::zero, query_mode_t::positive, query_mode_t::failed_adapter,
                       query_mode_t::failed_segment, query_mode_t::aperture, query_mode_t::empty}) {
    mode = current;
    adapter_calls = segment_calls = nvml_calls = 0;
    d3dkmt_gpu_stats_t collector;
    collector.set_adapter_luid({17, 3});
    const auto result = sample(collector);
    assert(adapter_calls == 1);
    assert(segment_calls == (mode == query_mode_t::failed_adapter ? 0 : 1));
    if (mode == query_mode_t::zero || mode == query_mode_t::positive) {
      assert(result.vram_used_bytes.has_value());
      assert(*result.vram_used_bytes == (mode == query_mode_t::zero ? 0u : 512u));
      assert(result.vram_total_bytes == 4096);
      assert(collector.statistics_work());
      assert(nvml_calls == 0);
      // A later failed read cannot borrow last success or unrelated NVML.
      mode = query_mode_t::failed_adapter;
      const auto failed = sample(collector);
      assert(!failed.vram_used_bytes && !failed.vram_total_bytes && nvml_calls == 0);
    } else {
      assert(!result.vram_used_bytes && !result.vram_total_bytes);
      assert(!collector.statistics_work());
      // Positive unmatched NVML stays out of the selected-DXGI client GPU.
      assert(nvml_calls == 1);
    }
  }
  mode = query_mode_t::zero;
  d3dkmt_gpu_stats_t without_dxgi_capacity;
  without_dxgi_capacity.set_adapter_luid({17, 3});
  const auto zero = sample(without_dxgi_capacity, 0);
  assert(zero.vram_used_bytes && *zero.vram_used_bytes == 0);
  assert(zero.vram_total_bytes == 4096); // successful KMT total fills missing DXGI total
  std::puts("Windows production KMT/fallback/association: known zero, positive, failures, aperture, unknown and unmatched NVML passed");
}
'''

# Compile the production PDH collectors and the provider's sampling methods.
# Replace only OS boundaries, the clock, and the unrelated network methods.
pdh_collectors = between("  class pdh_wildcard_sum_t {", "  double clamp_throughput_bps(")
provider = between("  class windows_host_stats_t:", "    // -- Network sampling")
members = between("    bool _have_cpu_baseline = false;", "    // Network state")
factory = source[source.index("namespace platf {"):]
pdh_program = r'''
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cwchar>
#include <ostream>
#include <string_view>
#include "src/hardware_metrics_gpu.h"
#include "src/host_stats_types.h"

using namespace std::chrono_literals;
using DWORD = std::uint32_t;
using PDH_STATUS = int;
constexpr PDH_STATUS ERROR_SUCCESS = 0;
constexpr PDH_STATUS PDH_CSTATUS_VALID_DATA = 0;
constexpr PDH_STATUS PDH_CSTATUS_NEW_DATA = 1;
constexpr PDH_STATUS PDH_MORE_DATA = 2;
constexpr PDH_STATUS PDH_NO_DATA = 3;
#define ARRAYSIZE(array) (sizeof(array) / sizeof((array)[0]))
std::ostream ignored_log {nullptr};
#define BOOST_LOG(level) ignored_log

struct fake_clock_t {
  using time_point = std::chrono::steady_clock::time_point;
  static inline time_point current {};
  static time_point now() { return current; }
};
struct query_t {
  int collections = 0;
};
using PDH_HQUERY = query_t *;
using PDH_HCOUNTER = query_t *;
struct PDH_FMT_COUNTERVALUE_ITEM_W {
  const wchar_t *szName;
  struct {
    PDH_STATUS CStatus;
    double doubleValue;
  } FmtValue;
};
constexpr DWORD PDH_FMT_DOUBLE = 1;
bool registration_available = true;
int registration_attempts = 0;
int formatted_reads = 0;
bool fail_next_collection = false;
PDH_STATUS selected_status = PDH_CSTATUS_NEW_DATA;
double selected_usage = 35;

PDH_STATUS PdhOpenQueryW(const wchar_t *, DWORD, PDH_HQUERY *query) {
  *query = new query_t;
  return ERROR_SUCCESS;
}
PDH_STATUS PdhCloseQuery(PDH_HQUERY query) {
  delete query;
  return ERROR_SUCCESS;
}
PDH_STATUS PdhAddEnglishCounterW(PDH_HQUERY query, std::wstring_view path, DWORD, PDH_HCOUNTER *counter) {
  if (path != LR"(\GPU Engine(*engtype_3D)\Utilization Percentage)") return PDH_NO_DATA;
  ++registration_attempts;
  if (!registration_available) return PDH_NO_DATA;
  *counter = query;
  return ERROR_SUCCESS;
}
PDH_STATUS PdhAddCounterW(PDH_HQUERY, const wchar_t *, DWORD, PDH_HCOUNTER *) {
  return PDH_NO_DATA;
}
PDH_STATUS PdhCollectQueryData(PDH_HQUERY query) {
  if (fail_next_collection) {
    fail_next_collection = false;
    return PDH_NO_DATA;
  }
  ++query->collections;
  return ERROR_SUCCESS;
}
PDH_STATUS PdhGetFormattedCounterArrayW(PDH_HCOUNTER counter, DWORD format, DWORD *size,
                                        DWORD *count, PDH_FMT_COUNTERVALUE_ITEM_W *items) {
  assert(format == PDH_FMT_DOUBLE);
  if (counter->collections < 2) return PDH_NO_DATA;
  if (!items) {
    *size = 2 * sizeof(*items);
    return PDH_MORE_DATA;
  }
  assert(*size >= 2 * sizeof(*items));
  ++formatted_reads;
  *count = 2;
  items[0] = {L"pid_7_luid_0x00000000_0x0000cc7f_phys_0_eng_0_engtype_3D", {selected_status, selected_usage}};
  items[1] = {L"pid_8_luid_0x00000000_0x0000cc80_phys_0_eng_0_engtype_3D", {PDH_CSTATUS_VALID_DATA, 55}};
  return ERROR_SUCCESS;
}

struct FILETIME {};
using filetime_u64_t = std::uint64_t;
bool GetSystemTimes(FILETIME *, FILETIME *, FILETIME *) { return false; }
filetime_u64_t to_u64(const FILETIME &) { return 0; }
struct SYSTEM_INFO { DWORD dwNumberOfProcessors; };
void GetSystemInfo(SYSTEM_INFO *info) { info->dwNumberOfProcessors = 4; }
struct MEMORYSTATUSEX { DWORD dwLength; std::uint64_t ullTotalPhys, ullAvailPhys; };
bool GlobalMemoryStatusEx(MEMORYSTATUSEX *) { return false; }
std::string read_processor_name() { return "Fake CPU"; }

struct LUID { std::uint32_t LowPart; std::int32_t HighPart; };
void query_dxgi(std::uint64_t &total, LUID &luid, std::string &model) {
  total = 4096;
  luid = {0xcc7f, 0};
  model = "AMD Radeon RX 6600";
}
struct memory_t { std::uint64_t used, total; };
struct d3dkmt_gpu_stats_t {
  void set_adapter_luid(LUID) {}
  memory_t gpu_vram() { return {512, 4096}; }
  float gpu_temp_c() { return 42; }
  bool statistics_work() const { return true; }
  bool perfdata_works() const { return true; }
  bool last_query_failed() const { return false; }
};
struct nvml_t {
  static nvml_t &instance() { static nvml_t value; return value; }
  memory_t gpu_memory(std::uint64_t) { return {}; }
  float gpu_temp_c() { return -1; }
};

''' + pdh_collectors + r'''
std::uint64_t collect_vram_used_bytes(pdh_wildcard_sum_t &, const std::wstring &, std::uint64_t) {
  return 0;
}
''' + (provider + members).replace("std::chrono::steady_clock", "fake_clock_t") + r'''
    void refresh_primary_interface() {}
    void sample_network(platf::host_stats_t &) {}
    bool _have_net_baseline = false;
    std::string _net_iface_name;
    std::uint64_t _net_link_speed_mbps = 0;
  };
''' + factory + r'''
void assert_usage(const platf::host_stats_t &sample, float selected, float aggregate) {
  assert(sample.client_gpus.size() == 1);
  const auto &gpu = sample.client_gpus.front();
  assert(gpu.id == 1 && gpu.name == "AMD Radeon RX 6600");
  assert(gpu.vram_used_bytes == 512 && gpu.temperature_c == 42);
  assert(gpu.usage_percent == selected);
  assert(sample.gpu_percent == aggregate);
}

int main(int argc, char **argv) {
  assert(argc == 2);
  const std::string_view test = argv[1];
  if (test == "first_sample") {
    auto provider = platf::create_host_stats_provider();
    assert(registration_attempts == 0);
    provider->reset_rate_baselines();
    assert(registration_attempts == 1 && formatted_reads == 0);
    assert_usage(provider->sample(), 35, 90);
    provider->reset_rate_baselines();
    assert_usage(provider->sample(), 35, 90);
    assert(registration_attempts == 1);
  } else if (test == "failed_seed_load" || test == "failed_seed_idle") {
    const float usage = test == "failed_seed_load" ? 35.f : 0.f;
    selected_usage = usage;
    fail_next_collection = true;
    auto provider = platf::create_host_stats_provider();
    provider->reset_rate_baselines();
    assert_usage(provider->sample(), usage, usage + 55.f);
    assert(registration_attempts == 1 && formatted_reads == 1);
  } else if (test == "recovery") {
    registration_available = false;
    auto provider = platf::create_host_stats_provider();
    provider->reset_rate_baselines();
    assert_usage(provider->sample(), -1, -1);
    fake_clock_t::current += 5s;
    assert_usage(provider->sample(), -1, -1);
    registration_available = true;
    fake_clock_t::current += 4999ms;
    assert_usage(provider->sample(), -1, -1);
    fake_clock_t::current += 1ms;
    assert_usage(provider->sample(), -1, -1);
    assert(formatted_reads == 0);
    fake_clock_t::current += 500ms;
    assert_usage(provider->sample(), 35, 90);
    assert(registration_attempts == 3 && formatted_reads == 1);
  } else {
    assert(test == "adapter_isolation");
    auto provider = platf::create_host_stats_provider();
    provider->reset_rate_baselines();
    selected_status = PDH_NO_DATA;
    assert_usage(provider->sample(), -1, 55);
    selected_status = PDH_CSTATUS_NEW_DATA;
    selected_usage = 0;
    assert_usage(provider->sample(), 0, 55);
    assert(registration_attempts == 1);
  }
}
'''


class WindowsHardwareMetricsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="metrics-windows-")
        cls.addClassCleanup(directory.cleanup)
        cls.directory = pathlib.Path(directory.name)
        cls.vram = cls.compile("vram", program)
        cls.pdh = cls.compile("pdh", pdh_program)

    @classmethod
    def compile(cls, name, code):
        file = cls.directory / (name + ".cpp")
        binary = cls.directory / name
        file.write_text(code)
        subprocess.run([compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                        "-I", str(root), str(file), "-o", str(binary)], check=True)
        return binary

    def run_binary(self, binary, *args):
        subprocess.run([str(binary), *args], cwd=self.directory, check=True, timeout=10)

    def test_vram_fallback(self):
        self.run_binary(self.vram)

    def test_pdh_registers_on_demand_and_samples(self):
        self.run_binary(self.pdh, "first_sample")

    def test_pdh_reports_load_after_failed_seed(self):
        self.run_binary(self.pdh, "failed_seed_load")

    def test_pdh_reports_idle_after_failed_seed(self):
        self.run_binary(self.pdh, "failed_seed_idle")

    def test_pdh_retries_and_recovers_without_recreating_provider(self):
        self.run_binary(self.pdh, "recovery")

    def test_pdh_keeps_idle_distinct_from_unavailable(self):
        self.run_binary(self.pdh, "adapter_isolation")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]], verbosity=2)
