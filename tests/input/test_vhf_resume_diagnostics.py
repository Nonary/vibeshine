#!/usr/bin/env python3
"""Exercise the Windows VHF resume diagnostic with fake power and PnP APIs."""

import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
source = (ROOT / "src/platform/windows/vhf_gamepad.cpp").read_text()
diagnostics = source[source.index("    void check_vhf_after_resume()"):
                     source.index("    // The wire protocol reuses")]

code = r'''
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cwchar>
#include <cwctype>
#include <iterator>
#include <sstream>
#include <string_view>
#include <vector>

using namespace std::literals;
using ULONG = unsigned long;
using DEVINST = unsigned;
using PVOID = void *;
#define CALLBACK
constexpr unsigned CM_GETIDLIST_FILTER_ENUMERATOR = 1, CM_GETIDLIST_FILTER_PRESENT = 2;
constexpr unsigned CM_LOCATE_DEVNODE_NORMAL = 0, CR_SUCCESS = 0, DN_HAS_PROBLEM = 1;
constexpr unsigned PBT_APMSUSPEND = 4, PBT_APMRESUMEAUTOMATIC = 18;
constexpr unsigned ERROR_SUCCESS = 0, ERROR_GEN_FAILURE = 31;

std::ostringstream log_output;
#define BOOST_LOG(level) log_output
constexpr wchar_t unrelated[] = L"ROOT\\VIBESHINEVIRTUALGAMEPAD_OTHER\\0000\0";
constexpr wchar_t with_source[] =
    L"ROOT\\VIBESHINEVIRTUALGAMEPAD_OTHER\\0000\0root\\vibeshinevirtualgamepad\\0007\0";
bool present = true;
bool list_ok = true;
ULONG problem = 0;

int CM_Get_Device_ID_List_SizeW(ULONG *size, const wchar_t *enumerator, unsigned flags) {
    assert(std::wstring_view(enumerator) == L"ROOT");
    assert(flags == (CM_GETIDLIST_FILTER_ENUMERATOR | CM_GETIDLIST_FILTER_PRESENT));
    *size = present ? std::size(with_source) : std::size(unrelated);
    return CR_SUCCESS;
}
int CM_Get_Device_ID_ListW(const wchar_t *, wchar_t *ids, ULONG count, unsigned) {
    std::copy_n(present ? with_source : unrelated, count, ids);
    return list_ok ? CR_SUCCESS : 1;
}
int _wcsnicmp(const wchar_t *left, const wchar_t *right, std::size_t count) {
    for (std::size_t i = 0; i < count; ++i) {
        if (std::towlower(left[i]) != std::towlower(right[i])) return 1;
        if (left[i] == L'\0') break;
    }
    return 0;
}
int CM_Locate_DevNodeW(DEVINST *node, const wchar_t *id, unsigned) {
    assert(std::wstring_view(id) == L"root\\vibeshinevirtualgamepad\\0007");
    *node = 7;
    return CR_SUCCESS;
}
int CM_Get_DevNode_Status(ULONG *status, ULONG *code, DEVINST node, unsigned) {
    assert(node == 7);
    *status = problem ? DN_HAS_PROBLEM : 0;
    *code = problem;
    return CR_SUCCESS;
}

struct {
    void (*pending)() = nullptr;

    void pushDelayed(void (*check)(), std::chrono::seconds delay) {
        assert(delay > 0s);
        pending = check;
    }
} task_pool;
''' + diagnostics + r'''
int main() {
    assert(on_vhf_power_event(nullptr, PBT_APMSUSPEND, nullptr) == ERROR_SUCCESS);
    assert(!task_pool.pending);

    assert(on_vhf_power_event(nullptr, PBT_APMRESUMEAUTOMATIC, nullptr) == ERROR_SUCCESS);
    assert(task_pool.pending && log_output.str().empty());
    task_pool.pending();
    assert(log_output.str().empty());

    problem = 43;
    task_pool.pending();
    assert(log_output.str().find("after system resume (code 43)") != std::string::npos);

    log_output.str("");
    present = false;
    task_pool.pending();
    assert(log_output.str().find("missing after system resume") != std::string::npos);

    log_output.str("");
    list_ok = false;
    task_pool.pending();
    assert(log_output.str().empty());
}
'''

with tempfile.TemporaryDirectory(prefix="vhf-resume-") as directory:
    work = Path(directory)
    (work / "test.cpp").write_text(code)
    subprocess.run(["g++", "-std=c++20", str(work / "test.cpp"), "-o", str(work / "test")],
                   check=True)
    subprocess.run([str(work / "test")], check=True)
