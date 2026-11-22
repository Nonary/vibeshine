#include "src/audio_usb_session.h"
#include <cstdio>
#include <exception>
#include <new>
#include <windows.h>

namespace audio { thread_local bool reject_nothrow_allocation = false; }
void* operator new(std::size_t size, const std::nothrow_t&) noexcept {
  if (audio::reject_nothrow_allocation) return nullptr;
  try { return ::operator new(size); } catch (...) { return nullptr; }
}

int main(int argc, char** argv) {
  if (argc == 2) {
    const auto gate = OpenEventA(SYNCHRONIZE, FALSE, argv[1]);
    if (!gate) return 2;
    const auto result = WaitForSingleObject(gate, 10000);
    CloseHandle(gate);
    return result == WAIT_OBJECT_0 ? 0 : 3;
  }
  try { audio::test_usb_session_guards(); }
  catch(const std::exception& error) { std::fprintf(stderr,"%s\n",error.what());return 1; }
  std::puts("PASS production USB session guards and controller ownership until exact child exit");
}
