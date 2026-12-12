/**
 * @file src/sptp_protocol.h
 * @brief Wire format of Simple Precision Time Protocol (SPTP) messages served by the host.
 * @details This header has no Sunshine runtime dependencies so the encoding can be tested on its own.
 */
#pragma once

// standard includes
#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>

namespace sptp {
  constexpr int PTP_EVENT_PORT = -670;  ///< Base-port offset of the event port: client -> server DelayReq, server -> client Sync.
  constexpr int PTP_GENERAL_PORT = -669;  ///< Base-port offset of the general port: server -> client Announce.

  constexpr std::size_t SENDER_COUNT = 4;  ///< Number of send sockets per port, selected by the request's AlternateResponsePort TLV.
  constexpr std::size_t HEADER_SIZE = 34;  ///< Size of the common PTP message header.
  constexpr std::size_t SYNC_SIZE = HEADER_SIZE + 10;  ///< Size of a Sync message, also the minimum size of a DelayReq.
  constexpr std::size_t ANNOUNCE_SIZE = HEADER_SIZE + 30;  ///< Size of an Announce message.
  constexpr int UTC_OFFSET_S = 37;  ///< Seconds added to the system clock to get the PTP (TAI) timescale.

  using ns_t = std::int64_t;  ///< Nanoseconds, on the clock named where it is used.

  /**
   * @brief Timescale of the timestamps in a reply.
   */
  enum class timescale_e {
    ptp,  ///< PTP timescale (TAI): the system clock plus UTC_OFFSET_S. Served to standard SPTP clients.
    monotonic,  ///< Arbitrary timescale: the host's monotonic clock (see mono_now_ns()). Served to Moonlight clients.
  };

  /**
   * @brief Event and general ports derived from the configured base port.
   */
  struct ports_t {
    std::uint16_t event;  ///< Receives DelayReq, sends Sync.
    std::uint16_t general;  ///< Sends Announce.
  };

  /**
   * @brief Derive the SPTP ports from the configured base port.
   * @details The ports sit below the base port, so a low base port would put them in the privileged range.
   * @param base_port Configured base port.
   * @return The ports, or `std::nullopt` if either falls outside 1024-65535.
   */
  std::optional<ports_t> ports_for_base(int base_port);

  /**
   * @brief Fields of a client request that are needed to build the replies.
   */
  struct delay_req_t {
    std::uint16_t sequence;  ///< sequenceId to echo in the replies.
    std::array<std::uint8_t, 8> correction;  ///< correctionField of the request, echoed in the Announce.
    std::size_t sender;  ///< Index of the send socket the replies must leave from.
    /**
     * @brief The request set the Moonlight extension flag (ProfileSpecific2).
     * @details Both replies then go to the request's source address and port, from the event port, so a client behind
     *          NAT or an inbound firewall needs no open port. The replies carry the host's monotonic clock, the clock
     *          of the host's frame timestamps, instead of the PTP timescale.
     */
    bool moonlight;
  };

  /**
   * @brief Get the current system clock time.
   * @return Nanoseconds since the Unix epoch.
   */
  ns_t now_ns();

  /**
   * @brief Get the current time of the host's monotonic clock.
   * @details This is `std::chrono::steady_clock`, which the host also uses for its frame timestamps. On Windows it is
   *          QueryPerformanceCounter scaled to nanoseconds (see qpc_ticks_to_ns()).
   * @return Nanoseconds since an arbitrary epoch.
   */
  ns_t mono_now_ns();

  /**
   * @brief Get the difference between the system clock and the monotonic clock, from back-to-back readings.
   * @return `now_ns() - mono_now_ns()`.
   */
  ns_t wall_minus_mono_ns();

  /**
   * @brief Scale a QueryPerformanceCounter value to nanoseconds the way MSVC's `steady_clock` does.
   * @details The split keeps the multiplication from overflowing, and makes the result equal to the `steady_clock`
   *          reading taken at the same counter value.
   * @param ticks Counter value.
   * @param ticks_per_sec Counter frequency, nonzero.
   * @return Nanoseconds on the monotonic clock.
   */
  ns_t qpc_ticks_to_ns(std::uint64_t ticks, std::uint64_t ticks_per_sec);

  /**
   * @brief Convert a QueryPerformanceCounter timestamp from the kernel to the monotonic clock.
   * @details Timestamps that cannot be QPC values from the last moments are rejected, for example NIC hardware clock
   *          values, zero from a path with no timestamping, or values in the future.
   * @param timestamp Counter value attached to the packet by the kernel.
   * @param now_ticks Current counter value.
   * @param ticks_per_sec Counter frequency.
   * @return Monotonic time of the packet, or `std::nullopt` if the timestamp is not usable.
   */
  std::optional<ns_t> qpc_to_mono_ns(std::uint64_t timestamp, std::uint64_t now_ticks, std::uint64_t ticks_per_sec);

  /**
   * @brief Validate a received packet and extract the request fields.
   * @param packet Received datagram.
   * @return The request, or `std::nullopt` if it is not a unicast SPTP DelayReq, with or without the Moonlight
   *         extension flag.
   */
  std::optional<delay_req_t> parse_delay_req(std::span<const std::uint8_t> packet);

  /**
   * @brief Build a Sync message.
   * @param clock_id Clock identity of this host.
   * @param sequence sequenceId of the request.
   * @param t4 Receive time of the request on the served timescale.
   * @return Encoded message.
   */
  std::array<std::uint8_t, SYNC_SIZE> build_sync(std::uint64_t clock_id, std::uint16_t sequence, ns_t t4);

  /**
   * @brief Build an Announce message.
   * @param clock_id Clock identity of this host.
   * @param sequence sequenceId of the request.
   * @param t1 Transmit time of the Sync on the served timescale.
   * @param correction correctionField of the request.
   * @param timescale Timescale of `t1`, which sets the PTPTimescale flag, currentUtcOffset and timeSource.
   * @return Encoded message.
   */
  std::array<std::uint8_t, ANNOUNCE_SIZE> build_announce(std::uint64_t clock_id, std::uint16_t sequence, ns_t t1, const std::array<std::uint8_t, 8> &correction, timescale_e timescale = timescale_e::ptp);
}  // namespace sptp
