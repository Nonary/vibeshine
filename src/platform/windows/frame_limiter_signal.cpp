/**
 * @file src/platform/windows/frame_limiter_signal.cpp
 * @brief Signal to in-game frame pacers that the stream frame limiter is active.
 */

#ifdef _WIN32

  #include "frame_limiter_signal.h"

  #include "src/logging.h"

  #include <string>

  // Windows (sddl.h needs windows.h first)
  #include <windows.h>

  #include <sddl.h>

namespace platf::frame_limiter_signal {

  namespace {

    constexpr const wchar_t *kSignalName = L"ReLimiter_ExternalFrameLimiter";
    HANDLE g_signal = nullptr;

  }  // namespace

  void set_active(bool active) {
    if (active == (g_signal != nullptr)) {
      return;
    }
    if (!active) {
      CloseHandle(g_signal);
      g_signal = nullptr;
      BOOST_LOG(info) << "External frame-limiter signal cleared";
      return;
    }
    // SYSTEM and administrators: full access; interactive users (the game): SYNCHRONIZE, enough to see it.
    PSECURITY_DESCRIPTOR descriptor = nullptr;
    SECURITY_ATTRIBUTES attributes {sizeof(attributes), nullptr, FALSE};
    if (ConvertStringSecurityDescriptorToSecurityDescriptorW(
          L"D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x00100000;;;AU)",
          SDDL_REVISION_1,
          &descriptor,
          nullptr
        )) {
      attributes.lpSecurityDescriptor = descriptor;
    }
    // Global\ needs SeCreateGlobalPrivilege (the service); a portable, non-elevated run falls back to its session.
    for (const wchar_t *prefix : {L"Global\\", L"Local\\"}) {
      const std::wstring name = std::wstring(prefix) + kSignalName;
      g_signal = CreateEventW(&attributes, TRUE, TRUE, name.c_str());
      if (g_signal) {
        BOOST_LOG(info) << "External frame-limiter signal raised (" << (prefix[0] == L'G' ? "Global" : "Local") << ")";
        break;
      }
    }
    if (!g_signal) {
      BOOST_LOG(warning) << "External frame-limiter signal could not be raised: " << GetLastError();
    }
    if (descriptor) {
      LocalFree(descriptor);
    }
  }

}  // namespace platf::frame_limiter_signal

#endif  // _WIN32
