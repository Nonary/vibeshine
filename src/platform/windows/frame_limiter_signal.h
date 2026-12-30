/**
 * @file src/platform/windows/frame_limiter_signal.h
 * @brief Signal to in-game frame pacers that the stream frame limiter is active.
 */
#pragma once

#ifdef _WIN32

namespace platf::frame_limiter_signal {

  /**
   * @brief Raise or clear the external frame-limiter signal.
   *
   * While raised, the named kernel object `ReLimiter_ExternalFrameLimiter` exists (`Global\` first, then `Local\`).
   * In-game frame pacers such as ReLimiter stand aside while it exists, so they do not fight the stream's limit.
   * The object lives only as long as this process holds it, so it also goes away if Sunshine exits or crashes.
   * Repeated calls with the same value do nothing. Callers serialize calls (the frame limiter lifecycle lock).
   */
  void set_active(bool active);

}  // namespace platf::frame_limiter_signal

#endif  // _WIN32
