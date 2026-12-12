/**
 * @file src/sptp_clock_sync.h
 * @brief Simple Precision Time Protocol is responsible for client<->host clock sync, RTT and E2E latency stats.
 * @details Starts the SPTP responder (see sptp_server.h) on ports derived from the configured base port, and tracks
 *          whether it is serving so serverinfo only advertises a port that answers.
 */
#pragma once

// standard includes
#include <cstdint>
#include <memory>
#include <optional>

// local includes
#include "platform/common.h"
#include "sptp_protocol.h"

namespace sptp {
  /**
   * @brief Start the UDP responder on the event port (base - 670, 47319 by default) and general port (base - 669).
   * @details Raw UDP keeps latency to a minimum and allows hardware timestamping if the packets pass through any
   *          PTP-aware switches. Time sync is disabled, with a warning, if the base port puts either port below 1024
   *          or the ports cannot be bound.
   * @return Shutdown guard, or an empty pointer if clock sync is disabled.
   */
  [[nodiscard]] std::unique_ptr<platf::deinit_t> start();

  /**
   * @brief Get the event port to advertise to clients.
   * @return The port while the responder is serving, otherwise `std::nullopt`.
   */
  std::optional<std::uint16_t> advertised_event_port();
}  // namespace sptp
