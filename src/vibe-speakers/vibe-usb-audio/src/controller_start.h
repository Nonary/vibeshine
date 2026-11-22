// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

namespace vibe::usb_audio::detail {
// A pending driver completion may retain the controller for exact late detach.
// Callbacks that borrow the caller's audio objects must finish before returning.
template<class Controller>
bool start_with_borrowed_callbacks(Controller& controller) {
  try {
    if (controller.start()) return true;
  } catch (...) {
    controller.stop_worker();
    throw;
  }
  controller.stop_worker();
  return false;
}
}
