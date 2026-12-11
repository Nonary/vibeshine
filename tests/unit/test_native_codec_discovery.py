"""Exercise the Windows discovery XML field writers with a stubbed probe snapshot."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root = Path(sys.argv[1])
compiler = sys.argv[2]
source = (root / "src/nvhttp.cpp").read_text()


def section(start, end, offset=0):
    first = source.index(start, offset)
    return source[first:source.index(end, first + len(start))]


def windows_snapshot(handler):
    start = source.index(handler)
    end = source.index("\n#else\n    const auto advertised_video = video::advertised_encoder_capabilities(true);", start)
    guard = "#ifdef _WIN32\n"
    return source[source.rindex(guard, start, end) + len(guard):end]


snapshot_types = section("  enum class http_encoder_probe_pending_e", "\n  namespace {")
writer = re.search(
    r"^    video::advertised_encoder_capabilities_t advertised_encoder_capabilities_for_native_http\([^\n]*\n.*?^    }",
    source,
    re.MULTILINE | re.DOTALL,
)
serverinfo = windows_snapshot("  void serverinfo(") + "\n" + section(
    '    tree.put("root.MaxLumaPixelsHEVC"', "\n\n    // This is the host's outbound physical link",
    source.index("  void serverinfo("),
)
applist = windows_snapshot("  void applist(") + "\n" + section(
    '      app.put("IsHdrSupported"', "\n", source.index("  void applist("),
)

# Stand in for Limelight.h's classic codec bits. The PyroWave mask is first-party.
classic_flags = sorted(set(re.findall(r"\bSCM_[A-Z0-9_]+\b", serverinfo)) - {"SCM_MASK_PYROWAVE"})
flags = "\n".join(f"constexpr uint32_t {name} = 1U << {index};" for index, name in enumerate(classic_flags))

support = r'''
#include "src/pyrowave_protocol.h"
#include <array>
#include <cassert>
#include <map>
#include <string>

using std::uint32_t;
using namespace std::string_literals;

namespace video {
  struct advertised_encoder_capabilities_t {
    int hevc_mode = 0, av1_mode = 0, pyrowave_mode = 0;
    std::array<bool, 3> yuv444_for_codec {};
  };
}

namespace pt {
  struct ptree {
    std::map<std::string, std::string> fields;
    void put(const std::string &key, const std::string &value) { fields[key] = value; }
    void put(const std::string &key, unsigned int value) { put(key, std::to_string(value)); }
  };
}
'''

checks = r'''
void check_discovery(http_encoder_capabilities_t snapshot, bool pending, bool expect_advanced = false) {
  const std::string marker = "root.<xmlattr>.encoder_probe_pending";
  const auto server = serverinfo(snapshot);
  const auto [catalogue, app] = applist(snapshot);
  for (const auto *tree : {&server, &catalogue}) {
    assert(tree->fields.contains(marker) == pending);
    if (pending) {
      assert(tree->fields.at(marker) == "1");
    }
  }

  const uint32_t codecs = std::stoul(server.fields.at("root.ServerCodecModeSupport"));
  const uint32_t advanced = SCM_HEVC | SCM_HEVC_MAIN10 | SCM_AV1_MAIN8 | SCM_AV1_MAIN10 |
                            pyrowave::protocol::SCM_MASK_PYROWAVE;
  assert(codecs == (SCM_H264 | (expect_advanced ? advanced : 0U)));
  assert(server.fields.at("root.MaxLumaPixelsHEVC") == (expect_advanced ? "1869449984" : "0"));
  assert(app.fields.at("IsHdrSupported") == (expect_advanced ? "1" : "0"));
}

int main() {
  using pending = http_encoder_probe_pending_e;
  check_discovery({{}, false, pending::cold_boot}, true);
  check_discovery({{}, false, pending::lifecycle_busy}, true);
  check_discovery({{}, false, pending::none}, false);
  check_discovery({{1, 1, 1, {}}, true, pending::none}, false);
  check_discovery({{3, 3, 2, {}}, true, pending::none}, false, true);
}
'''

# Keep the handler slices executable on the pinned head as a negative control.
# The only substituted boundaries are the probe result and XML field sink.
harness = "\n".join([
    support,
    flags,
    snapshot_types,
    "http_encoder_capabilities_t fixture;",
    "http_encoder_capabilities_t advertised_encoder_capabilities_for_http() { return fixture; }",
    writer.group() if writer else "",
    "pt::ptree serverinfo(http_encoder_capabilities_t snapshot) {",
    "fixture = snapshot; pt::ptree tree;",
    serverinfo,
    "return tree; }",
    "std::array<pt::ptree, 2> applist(http_encoder_capabilities_t snapshot) {",
    "fixture = snapshot; pt::ptree tree, app;",
    applist,
    "return {tree, app}; }",
    checks,
])

with tempfile.TemporaryDirectory(prefix="native-codec-discovery-") as directory:
    cpp = Path(directory) / "discovery.cpp"
    binary = cpp.with_suffix(".exe")
    cpp.write_text(harness)
    subprocess.run(
        [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror", "-I", str(root), str(cpp), "-o", str(binary)],
        check=True,
    )
    subprocess.run([str(binary)], check=True)
