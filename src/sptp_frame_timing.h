/**
 * @file src/sptp_frame_timing.h
 * @brief Frame timing metadata: maps each video frame's RTP timestamp to its capture time on the host clock.
 * @details A client that syncs to the host clock over SPTP (see sptp_clock_sync.h) requests this metadata in the SDP
 *          with `x-ml-video.enableFrameTiming`:
 *          - `0` (or absent): off.
 *          - `1`: every frame.
 *          - `N >= 2`: the newest frame, at most once every N ms.
 *
 *          The host sends it over the control stream as packet type 0x319, unreliable on channel 0x07, so a lost
 *          packet never holds back other control messages. Several frames may share one packet. All fields are
 *          little-endian:
 *
 *          | Offset | Size | Field                                                                  |
 *          |-------:|-----:|------------------------------------------------------------------------|
 *          | 0      | 2    | Packet type, 0x0319                                                    |
 *          | 2      | 2    | Payload length (2 + 16 * count)                                        |
 *          | 4      | 1    | Version, 1                                                             |
 *          | 5      | 1    | Entry count, 1 to MAX_ENTRIES                                          |
 *          | 6      | 16 * count | Entries, oldest first:                                           |
 *          |        | 4    | Frame index, as in the video packet header                             |
 *          |        | 4    | RTP timestamp (90 kHz), as in the RTP header                           |
 *          |        | 8    | Capture time in ns, on the SPTP monotonic timescale served to Moonlight |
 *
 *          The capture time is the frame's source timestamp, the same value its RTP timestamp is derived from, so the
 *          client gets the end-to-end latency of a presented frame with
 *          `LiClockConvertHostToClient(captureNs, &captureClientUs)` and `presentClientUs - captureClientUs`.
 *          Repeated (duplicate) frames carry no capture time and are never sent.
 *
 *          Entries are sent from the control thread, so they can reach the client up to one control loop wait
 *          (150 ms when idle) after the frame. Clients should hold presented frames until their entry arrives.
 */
#pragma once

// standard includes
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <mutex>
#include <optional>
#include <span>
#include <vector>

namespace sptp::frame_timing {
  constexpr std::uint16_t PACKET_TYPE = 0x0319;  ///< Control stream packet type ("3-19", as in port 47319).
  constexpr std::uint8_t CHANNEL = 0x07;  ///< ENet channel, unused by other control messages.
  constexpr std::uint8_t VERSION = 1;  ///< Payload version.
  constexpr std::size_t CONTROL_HEADER_SIZE = 4;  ///< Packet type and payload length.
  constexpr std::size_t PAYLOAD_HEADER_SIZE = 2;  ///< Version and entry count.
  constexpr std::size_t ENTRY_SIZE = 16;  ///< Size of one entry on the wire.
  constexpr std::size_t MAX_ENTRIES = 64;  ///< Most entries in one packet (1030 bytes before encryption).
  constexpr std::size_t MAX_PACKET_SIZE = CONTROL_HEADER_SIZE + PAYLOAD_HEADER_SIZE + ENTRY_SIZE * MAX_ENTRIES;
  constexpr std::size_t MAX_PENDING = 1024;  ///< Entries held for the control thread before the oldest are dropped.
  constexpr std::uint32_t EVERY_FRAME = 1;  ///< Setting value that asks for every frame.
  constexpr std::uint32_t MAX_INTERVAL_MS = 60'000;  ///< Longest accepted interval.

  /**
   * @brief One frame's mapping.
   */
  struct entry_t {
    std::uint32_t frame_index;  ///< Frame index, as in the video packet header.
    std::uint32_t rtp_timestamp;  ///< RTP timestamp (90 kHz), as in the RTP header.
    std::int64_t capture_ns;  ///< Capture time in ns, on the SPTP monotonic timescale.

    bool operator==(const entry_t &) const = default;
  };

  /**
   * @brief Normalize the SDP value of `x-ml-video.enableFrameTiming`.
   * @param value Value requested by the client.
   * @return 0 (off), EVERY_FRAME, or an interval in ms, at most MAX_INTERVAL_MS.
   */
  std::uint32_t normalize_setting(std::int64_t value);

  /**
   * @brief Encode one control stream packet, before encryption.
   * @param entries Entries to send, 1 to MAX_ENTRIES, oldest first.
   * @return The packet, or an empty vector if the entry count is out of range.
   */
  std::vector<std::uint8_t> encode_packet(std::span<const entry_t> entries);

  /**
   * @brief Decode a control stream packet, as a client would. Used by tests.
   * @param packet The packet, starting at the packet type.
   * @return The entries, or `std::nullopt` if the packet is malformed or another version.
   */
  std::optional<std::vector<entry_t>> decode_packet(std::span<const std::uint8_t> packet);

  /**
   * @brief Collects frame mappings from the video thread and hands them to the control thread when they are due.
   * @details Thread-safe: record() is called by the video send thread, take() by the control thread.
   */
  class recorder_t {
  public:
    using clock = std::chrono::steady_clock;

    /**
     * @param setting Normalized setting (see normalize_setting()).
     */
    explicit recorder_t(std::uint32_t setting);

    /**
     * @brief Whether the client asked for frame timing.
     */
    bool enabled() const {
      return setting_ != 0;
    }

    /**
     * @brief Record a frame that was sent. Does nothing when disabled.
     */
    void record(const entry_t &entry);

    /**
     * @brief Take the entries that are due.
     * @details Every-frame mode returns everything recorded since the last call. Interval mode returns the newest
     *          frame once the interval has passed since the last one it returned, and nothing otherwise.
     * @param now Current time.
     * @return The entries, oldest first.
     */
    std::vector<entry_t> take(clock::time_point now);

    /**
     * @brief Entries dropped because the control thread fell behind (every-frame mode only).
     */
    std::uint64_t dropped() const;

  private:
    const std::uint32_t setting_;
    mutable std::mutex mutex_;
    std::deque<entry_t> pending_;
    std::uint64_t dropped_ = 0;
    std::optional<clock::time_point> last_sent_;
  };
}  // namespace sptp::frame_timing
