/**
 * @file src/sptp_protocol.cpp
 * @brief Wire format of Simple Precision Time Protocol (SPTP) messages served by the host.
 * @details Based on https://github.com/facebook/time/tree/main/ptp/sptp.
 */
// standard includes
#include <chrono>
#include <cstring>

// local includes
#include "sptp_protocol.h"

namespace sptp {

  namespace {
    constexpr std::uint8_t MSG_SYNC = 0x0;
    constexpr std::uint8_t MSG_DELAY_REQ = 0x1;
    constexpr std::uint8_t MSG_ANNOUNCE = 0xB;
    constexpr std::uint8_t VERSION = 0x12;

    constexpr std::uint16_t FLAG_TWO_STEP = 1 << (8 + 1);
    constexpr std::uint16_t FLAG_UNICAST = 1 << (8 + 2);
    constexpr std::uint16_t FLAG_PROFILE_SPECIFIC_1 = 1 << (8 + 5);
    constexpr std::uint16_t FLAG_PROFILE_SPECIFIC_2 = 1 << (8 + 6);  ///< Moonlight extension, see delay_req_t::moonlight.
    constexpr std::uint16_t FLAG_PTP_TIMESCALE = 1 << 3;
    constexpr std::uint16_t TLV_ALTERNATE_RESPONSE_PORT = 0x2007;
    constexpr std::uint8_t TIME_SOURCE_GNSS = 0x20;
    constexpr std::uint8_t TIME_SOURCE_INTERNAL_OSCILLATOR = 0xA0;

    constexpr std::size_t TLV_OFFSET_POS = SYNC_SIZE + 4;  ///< type(2) length(2) offset(2)
    constexpr std::size_t CORRECTION_POS = 8;
    constexpr std::size_t SEQUENCE_POS = 30;

    constexpr std::uint8_t CLOCK_CLASS = 6;  ///< Primary reference clock.
    constexpr std::uint8_t CLOCK_ACCURACY = 0x21;  ///< Within 100ns.
    constexpr std::uint8_t PRIORITY = 128;
    constexpr std::uint16_t OFFSET_SCALED_LOG_VARIANCE = 23008;

    constexpr ns_t NS_PER_SEC = 1'000'000'000;

    std::uint16_t get16(const std::uint8_t *p) {
      return static_cast<std::uint16_t>(p[0] << 8 | p[1]);
    }

    void put16(std::uint8_t *p, std::uint16_t v) {
      p[0] = static_cast<std::uint8_t>(v >> 8);
      p[1] = static_cast<std::uint8_t>(v);
    }

    void put32(std::uint8_t *p, std::uint32_t v) {
      for (int i = 0; i < 4; i++) {
        p[i] = static_cast<std::uint8_t>(v >> (24 - 8 * i));
      }
    }

    void put64(std::uint8_t *p, std::uint64_t v) {
      for (int i = 0; i < 8; i++) {
        p[i] = static_cast<std::uint8_t>(v >> (56 - 8 * i));
      }
    }

    /**
     * @brief Write a PTP timestamp: 48-bit seconds, 32-bit nanoseconds.
     */
    void put_timestamp(std::uint8_t *p, ns_t ns) {
      auto sec = static_cast<std::uint64_t>(ns / NS_PER_SEC);
      put16(p, static_cast<std::uint16_t>(sec >> 32));
      put32(p + 2, static_cast<std::uint32_t>(sec));
      put32(p + 6, static_cast<std::uint32_t>(ns % NS_PER_SEC));
    }

    /**
     * @brief Write the common header of a message and zero the rest of it.
     */
    void put_header(std::uint8_t *b, std::uint8_t msg_type, std::size_t len, std::uint16_t flags, const std::uint8_t *correction, std::uint64_t clock_id, std::uint16_t sequence, std::uint8_t control, std::uint8_t log_interval) {
      std::memset(b, 0, len);
      b[0] = msg_type;
      b[1] = VERSION;
      put16(b + 2, static_cast<std::uint16_t>(len));
      put16(b + 6, flags);
      if (correction) {
        std::memcpy(b + CORRECTION_POS, correction, 8);
      }
      put64(b + 20, clock_id);
      put16(b + 28, 1);  // port number
      put16(b + SEQUENCE_POS, sequence);
      b[32] = control;
      b[33] = log_interval;
    }
  }  // namespace

  std::optional<ports_t> ports_for_base(int base_port) {
    const int event = base_port + PTP_EVENT_PORT;
    const int general = base_port + PTP_GENERAL_PORT;
    for (const int port : {event, general}) {
      if (port < 1024 || port > 65535) {
        return std::nullopt;
      }
    }
    return ports_t {static_cast<std::uint16_t>(event), static_cast<std::uint16_t>(general)};
  }

  ns_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::system_clock::now().time_since_epoch()).count();
  }

  ns_t mono_now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
  }

  ns_t wall_minus_mono_ns() {
    // Read the monotonic clock on both sides of the system clock and use the midpoint.
    const auto before = mono_now_ns();
    const auto wall = now_ns();
    const auto after = mono_now_ns();
    return wall - (before + (after - before) / 2);
  }

  ns_t qpc_ticks_to_ns(std::uint64_t ticks, std::uint64_t ticks_per_sec) {
    const auto whole = static_cast<ns_t>(ticks / ticks_per_sec) * NS_PER_SEC;
    const auto part = static_cast<ns_t>((ticks % ticks_per_sec) * static_cast<std::uint64_t>(NS_PER_SEC) / ticks_per_sec);
    return whole + part;
  }

  std::optional<ns_t> qpc_to_mono_ns(std::uint64_t timestamp, std::uint64_t now_ticks, std::uint64_t ticks_per_sec) {
    if (timestamp == 0 || ticks_per_sec == 0 || timestamp > now_ticks) {
      return std::nullopt;
    }

    // A kernel timestamp older than a second cannot be from the packet being handled.
    const auto age_ticks = now_ticks - timestamp;
    if (age_ticks > ticks_per_sec) {
      return std::nullopt;
    }

    return qpc_ticks_to_ns(timestamp, ticks_per_sec);
  }

  std::optional<delay_req_t> parse_delay_req(std::span<const std::uint8_t> packet) {
    // Only SPTP requests: a DelayReq with both Unicast and ProfileSpecific1 set, and optionally the Moonlight flag.
    constexpr std::uint16_t sptp_flags = FLAG_UNICAST | FLAG_PROFILE_SPECIFIC_1;
    if (packet.size() < SYNC_SIZE || (packet[0] & 0x0f) != MSG_DELAY_REQ) {
      return std::nullopt;
    }
    const auto flags = get16(packet.data() + 6);
    if (flags != sptp_flags && flags != (sptp_flags | FLAG_PROFILE_SPECIFIC_2)) {
      return std::nullopt;
    }

    delay_req_t req {};
    req.sequence = get16(packet.data() + SEQUENCE_POS);
    req.moonlight = (flags & FLAG_PROFILE_SPECIFIC_2) != 0;
    std::memcpy(req.correction.data(), packet.data() + CORRECTION_POS, req.correction.size());

    // A Moonlight client expects the replies from the port it sent to, the only one that NAT lets back in, so the
    // alternate response port does not apply to it.
    if (!req.moonlight && packet.size() >= TLV_OFFSET_POS + 2 && get16(packet.data() + SYNC_SIZE) == TLV_ALTERNATE_RESPONSE_PORT) {
      req.sender = get16(packet.data() + TLV_OFFSET_POS) % SENDER_COUNT;
    }

    return req;
  }

  std::array<std::uint8_t, SYNC_SIZE> build_sync(std::uint64_t clock_id, std::uint16_t sequence, ns_t t4) {
    std::array<std::uint8_t, SYNC_SIZE> b;
    put_header(b.data(), MSG_SYNC, b.size(), FLAG_UNICAST | FLAG_TWO_STEP, nullptr, clock_id, sequence, 0, 0x7f);
    put_timestamp(b.data() + HEADER_SIZE, t4);
    return b;
  }

  std::array<std::uint8_t, ANNOUNCE_SIZE> build_announce(std::uint64_t clock_id, std::uint16_t sequence, ns_t t1, const std::array<std::uint8_t, 8> &correction, timescale_e timescale) {
    const bool ptp = timescale == timescale_e::ptp;
    std::array<std::uint8_t, ANNOUNCE_SIZE> b;
    put_header(b.data(), MSG_ANNOUNCE, b.size(), ptp ? FLAG_UNICAST | FLAG_PTP_TIMESCALE : FLAG_UNICAST, correction.data(), clock_id, sequence, 5, 0);
    auto *body = b.data() + HEADER_SIZE;
    put_timestamp(body, t1);
    put16(body + 10, ptp ? UTC_OFFSET_S : 0);
    body[13] = PRIORITY;  // priority1
    body[14] = CLOCK_CLASS;
    body[15] = CLOCK_ACCURACY;
    put16(body + 16, OFFSET_SCALED_LOG_VARIANCE);
    body[18] = PRIORITY;  // priority2
    put64(body + 19, clock_id);
    put16(body + 27, 0);  // stepsRemoved
    body[29] = ptp ? TIME_SOURCE_GNSS : TIME_SOURCE_INTERNAL_OSCILLATOR;
    return b;
  }
}  // namespace sptp
