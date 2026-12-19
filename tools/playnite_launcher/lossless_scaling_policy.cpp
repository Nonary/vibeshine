#include "tools/playnite_launcher/lossless_scaling_policy.h"

#include <algorithm>
#include <cwctype>
#include <system_error>
#include <unordered_set>

namespace playnite_launcher::lossless::policy {

  namespace {
    constexpr std::size_t k_lossless_max_executables = 256;

    void lowercase_inplace(std::wstring &value) {
      std::transform(value.begin(), value.end(), value.begin(), [](wchar_t c) {
        return std::towlower(c);
      });
    }

    void add_executable(const std::filesystem::path &candidate, std::unordered_set<std::wstring> &seen, std::vector<std::wstring> &executables) {
      if (executables.size() >= k_lossless_max_executables) {
        return;
      }
      std::error_code ec;
      if (!std::filesystem::is_regular_file(candidate, ec)) {
        return;
      }
      auto ext = candidate.extension().wstring();
      lowercase_inplace(ext);
      if (ext != L".exe") {
        return;
      }
      auto name = candidate.filename().wstring();
      if (name.empty()) {
        return;
      }
      auto key = name;
      lowercase_inplace(key);
      if (seen.insert(key).second) {
        executables.push_back(name);
      }
    }

    void scan_directory_for_executables(const std::filesystem::path &base, std::unordered_set<std::wstring> &seen, std::vector<std::wstring> &executables) {
      if (base.empty()) {
        return;
      }
      std::error_code ec;
      auto options = std::filesystem::directory_options::skip_permission_denied;
      std::filesystem::recursive_directory_iterator it(base, options, ec);
      std::filesystem::recursive_directory_iterator end;
      for (; it != end && executables.size() < k_lossless_max_executables; it.increment(ec)) {
        if (ec) {
          ec.clear();
          continue;
        }
        if (it->is_regular_file(ec)) {
          add_executable(it->path(), seen, executables);
        }
      }
    }

    void sort_executable_names(std::vector<std::wstring> &executables) {
      std::sort(executables.begin(), executables.end(), [](std::wstring a, std::wstring b) {
        lowercase_inplace(a);
        lowercase_inplace(b);
        return a < b;
      });
    }
  }  // namespace

  bool should_launch_new_instance(restart_state state, bool force_launch) {
    return force_launch || state.running_process_count == 0 || state.stopped;
  }

  bool should_accept_focus_candidate(bool has_filter, bool path_matches, bool has_main_window) {
    return has_main_window && (!has_filter || path_matches);
  }

  std::optional<std::wstring> select_launch_executable(const launch_executables &executables) {
    return executables.lossless_scaling;
  }

  std::vector<std::wstring> collect_executable_names(const std::filesystem::path &base_dir, const std::optional<std::filesystem::path> &explicit_exe) {
    std::vector<std::wstring> executables;
    std::unordered_set<std::wstring> seen;
    if (explicit_exe) {
      add_executable(*explicit_exe, seen, executables);
    } else {
      scan_directory_for_executables(base_dir, seen, executables);
    }
    sort_executable_names(executables);
    return executables;
  }

  std::vector<std::wstring> collect_executable_names_for_wait(const std::filesystem::path &base_dir, const std::optional<std::filesystem::path> &explicit_exe) {
    // An action outside the install directory may be a launcher that has already exited.
    if (explicit_exe && !base_dir.empty()) {
      std::error_code ec;
      const auto relative = std::filesystem::relative(*explicit_exe, base_dir, ec);
      if (ec || std::find(relative.begin(), relative.end(), L"..") != relative.end()) {
        return {};
      }
    }
    return collect_executable_names(base_dir, explicit_exe);
  }

  std::wstring build_executable_filter(const std::vector<std::wstring> &executable_names) {
    std::wstring filter;
    for (const auto &name : executable_names) {
      std::wstring lowercase_name = name;
      for (auto &character : lowercase_name) {
        character = static_cast<wchar_t>(std::towlower(character));
      }
      if (lowercase_name.empty()) {
        continue;
      }
      if (!filter.empty()) {
        filter.push_back(L';');
      }
      filter.append(lowercase_name);
    }
    return filter;
  }

}  // namespace playnite_launcher::lossless::policy
