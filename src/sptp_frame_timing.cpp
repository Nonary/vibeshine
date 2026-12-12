/**
 * @file src/sptp_frame_timing.cpp
 * @brief Frame timing metadata: maps each video frame's RTP timestamp to its capture time on the host clock.
 */
// standard includes
#include <algorithm>

// local includes
#include "sptp_frame_timing.h"

namespace sptp::frame_timing {

  namespace {
    void put_le(std::uint8_t *p, std::uint64_t value, std::size_t size) {
      for (std::size_t i = 0; i < size; i++) {
        p[i] = static_cast<std::uint8_t>(value >> (8 * i));
      }
    }

    std::uint64_t get_le(const std::uint8_t *p, std::size_t size) {
      std::uint64_t value = 0;
      for (std::size_t i = 0; i < size; i++) {
        value |= static_cast<std::uint64_t>(p[i]) << (8 * i);
      }
      return value;
    }
  }  // namespace

  std::uint32_t normalize_setting(std::int64_t value) {
    if (value <= 0) {
      return 0;
    }
    return static_cast<std::uint32_t>(std::min<std::int64_t>(value, MAX_INTERVAL_MS));
  }

  std::vector<std::uint8_t> encode_packet(std::span<const entry_t> entries) {
    if (entries.empty() || entries.size() > MAX_ENTRIES) {
      return {};
    }

    const auto payload_length = PAYLOAD_HEADER_SIZE + ENTRY_SIZE * entries.size();
    std::vector<std::uint8_t> packet(CONTROL_HEADER_SIZE + payload_length);
    auto *p = packet.data();
    put_le(p, PACKET_TYPE, 2);
    put_le(p + 2, payload_length, 2);
    p[4] = VERSION;
    p[5] = static_cast<std::uint8_t>(entries.size());
    p += CONTROL_HEADER_SIZE + PAYLOAD_HEADER_SIZE;
    for (const auto &entry : entries) {
      put_le(p, entry.frame_index, 4);
      put_le(p + 4, entry.rtp_timestamp, 4);
      put_le(p + 8, static_cast<std::uint64_t>(entry.capture_ns), 8);
      p += ENTRY_SIZE;
    }
    return packet;
  }

  std::optional<std::vector<entry_t>> decode_packet(std::span<const std::uint8_t> packet) {
    if (packet.size() < CONTROL_HEADER_SIZE + PAYLOAD_HEADER_SIZE || get_le(packet.data(), 2) != PACKET_TYPE) {
      return std::nullopt;
    }
    const auto payload_length = get_le(packet.data() + 2, 2);
    const auto version = packet[4];
    const auto count = packet[5];
    if (version != VERSION || count == 0 || count > MAX_ENTRIES ||
        payload_length != PAYLOAD_HEADER_SIZE + ENTRY_SIZE * count ||
        packet.size() < CONTROL_HEADER_SIZE + payload_length) {
      return std::nullopt;
    }

    std::vector<entry_t> entries;
    entries.reserve(count);
    const auto *p = packet.data() + CONTROL_HEADER_SIZE + PAYLOAD_HEADER_SIZE;
    for (std::size_t i = 0; i < count; i++, p += ENTRY_SIZE) {
      entries.push_back({
        .frame_index = static_cast<std::uint32_t>(get_le(p, 4)),
        .rtp_timestamp = static_cast<std::uint32_t>(get_le(p + 4, 4)),
        .capture_ns = static_cast<std::int64_t>(get_le(p + 8, 8)),
      });
    }
    return entries;
  }

  recorder_t::recorder_t(std::uint32_t setting):
      setting_ {normalize_setting(setting)} {
  }

  void recorder_t::record(const entry_t &entry) {
    if (!enabled()) {
      return;
    }

    std::lock_guard lg {mutex_};
    if (setting_ != EVERY_FRAME) {
      // Only the newest frame is ever sent.
      pending_.clear();
    } else if (pending_.size() >= MAX_PENDING) {
      pending_.pop_front();
      ++dropped_;
    }
    pending_.push_back(entry);
  }

  std::vector<entry_t> recorder_t::take(clock::time_point now) {
    std::lock_guard lg {mutex_};
    if (pending_.empty()) {
      return {};
    }
    if (setting_ != EVERY_FRAME) {
      if (last_sent_ && now - *last_sent_ < std::chrono::milliseconds {setting_}) {
        return {};
      }
      last_sent_ = now;
    }

    std::vector<entry_t> entries {pending_.begin(), pending_.end()};
    pending_.clear();
    return entries;
  }

  std::uint64_t recorder_t::dropped() const {
    std::lock_guard lg {mutex_};
    return dropped_;
  }
}  // namespace sptp::frame_timing
