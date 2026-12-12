/**
 * @file tests/unit/test_sptp_protocol.cpp
 * @brief Test src/sptp_protocol.*
 */
#include "src/sptp_protocol.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <gtest/gtest.h>
#include <optional>
#include <vector>

#ifdef _WIN32
  #include <windows.h>
#endif

namespace {
  constexpr std::uint64_t CLOCK_ID = 0x0102030405060708;

  std::uint16_t read16(const std::uint8_t *p) {
    return static_cast<std::uint16_t>(p[0] << 8 | p[1]);
  }

  std::uint32_t read32(const std::uint8_t *p) {
    return static_cast<std::uint32_t>(read16(p)) << 16 | read16(p + 2);
  }

  /**
   * @brief Build a DelayReq, optionally followed by an AlternateResponsePort TLV.
   */
  std::vector<std::uint8_t> make_delay_req(std::uint16_t sequence, std::optional<std::uint16_t> tlv_offset = std::nullopt, std::uint16_t flags = 0x2400, std::uint8_t type = 0x1) {
    std::vector<std::uint8_t> p(sptp::SYNC_SIZE, 0);
    p[0] = type;
    p[6] = static_cast<std::uint8_t>(flags >> 8);
    p[7] = static_cast<std::uint8_t>(flags);
    for (int i = 0; i < 8; i++) {
      p[8 + i] = static_cast<std::uint8_t>(0xA0 + i);
    }
    p[30] = static_cast<std::uint8_t>(sequence >> 8);
    p[31] = static_cast<std::uint8_t>(sequence);
    if (tlv_offset) {
      const std::array<std::uint8_t, 6> tlv {0x20, 0x07, 0x00, 0x02, static_cast<std::uint8_t>(*tlv_offset >> 8), static_cast<std::uint8_t>(*tlv_offset)};
      p.insert(p.end(), tlv.begin(), tlv.end());
    }
    return p;
  }
}  // namespace

TEST(SptpPortsTest, DefaultPortsFollowBasePort) {
  const auto ports = sptp::ports_for_base(47989);
  ASSERT_TRUE(ports);
  EXPECT_EQ(ports->event, 47319);
  EXPECT_EQ(ports->general, 47320);
}

TEST(SptpPortsTest, RejectsBasePortThatPutsPortsBelow1024) {
  EXPECT_TRUE(sptp::ports_for_base(1024 + 670));
  EXPECT_FALSE(sptp::ports_for_base(1024 + 669));
  EXPECT_FALSE(sptp::ports_for_base(1029));  // lowest base port the web UI accepts
}

TEST(SptpPortsTest, AcceptsHighestBasePort) {
  const auto ports = sptp::ports_for_base(65535 - 21);
  ASSERT_TRUE(ports);
  EXPECT_EQ(ports->event, 65535 - 21 - 670);
}

TEST(SptpNowTest, ReturnsCurrentTime) {
  const auto before = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::system_clock::now().time_since_epoch()).count();
  const auto now = sptp::now_ns();
  const auto after = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::system_clock::now().time_since_epoch()).count();

  EXPECT_GE(now, before);
  EXPECT_LE(now, after);
}

TEST(SptpMonoNowTest, ReturnsSteadyClockTime) {
  const auto before = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
  const auto now = sptp::mono_now_ns();
  const auto after = std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();

  EXPECT_GE(now, before);
  EXPECT_LE(now, after);
}

TEST(SptpWallMinusMonoTest, MatchesBothClocks) {
  const auto mono = sptp::mono_now_ns();
  const auto difference = sptp::wall_minus_mono_ns();
  const auto wall = sptp::now_ns();

  // Generous bound: the readings are taken a few calls apart.
  EXPECT_NEAR(static_cast<double>(mono + difference), static_cast<double>(wall), 50'000'000.0);
}

TEST(SptpQpcTicksToNsTest, ScalesTicks) {
  EXPECT_EQ(sptp::qpc_ticks_to_ns(0, 10'000'000), 0);
  EXPECT_EQ(sptp::qpc_ticks_to_ns(250, 10'000'000), 25'000);
  EXPECT_EQ(sptp::qpc_ticks_to_ns(10'000'000, 10'000'000), 1'000'000'000);
}

TEST(SptpQpcTicksToNsTest, HandlesFrequencyThatDoesNotDivideASecond) {
  // 3 ticks at 3 MHz is exactly 1 us, and 1 tick at 3 MHz is 333 ns after truncation.
  EXPECT_EQ(sptp::qpc_ticks_to_ns(3, 3'000'000), 1000);
  EXPECT_EQ(sptp::qpc_ticks_to_ns(3'000'001, 3'000'000), 1'000'000'333);
}

TEST(SptpQpcTicksToNsTest, DoesNotOverflowForLargeCounterValues) {
  // A year of uptime on a 10 MHz counter would overflow a plain ticks * 1e9.
  const std::uint64_t year_ticks = 365ULL * 24 * 3600 * 10'000'000;
  EXPECT_EQ(sptp::qpc_ticks_to_ns(year_ticks, 10'000'000), sptp::ns_t {365} * 24 * 3600 * 1'000'000'000);
}

#ifdef _WIN32
TEST(SptpQpcTicksToNsTest, MatchesSteadyClock) {
  LARGE_INTEGER frequency, before, after;
  QueryPerformanceFrequency(&frequency);
  QueryPerformanceCounter(&before);
  const auto now = sptp::mono_now_ns();
  QueryPerformanceCounter(&after);

  EXPECT_GE(now, sptp::qpc_ticks_to_ns(static_cast<std::uint64_t>(before.QuadPart), static_cast<std::uint64_t>(frequency.QuadPart)));
  EXPECT_LE(now, sptp::qpc_ticks_to_ns(static_cast<std::uint64_t>(after.QuadPart), static_cast<std::uint64_t>(frequency.QuadPart)));
}
#endif

TEST(SptpQpcToMonoTest, ConvertsRecentTimestamp) {
  EXPECT_EQ(sptp::qpc_to_mono_ns(1'000'000, 1'000'250, 10'000'000), 100'000'000);
}

TEST(SptpQpcToMonoTest, AcceptsAgeUpToOneSecond) {
  EXPECT_EQ(sptp::qpc_to_mono_ns(1, 1 + 10'000'000, 10'000'000), 100);
  EXPECT_EQ(sptp::qpc_to_mono_ns(777, 777, 10'000'000), 77'700);
}

TEST(SptpQpcToMonoTest, RejectsMissingTimestamp) {
  EXPECT_FALSE(sptp::qpc_to_mono_ns(0, 1'000'000, 10'000'000));
}

TEST(SptpQpcToMonoTest, RejectsZeroFrequency) {
  EXPECT_FALSE(sptp::qpc_to_mono_ns(5, 10, 0));
}

TEST(SptpQpcToMonoTest, RejectsTimestampInTheFuture) {
  EXPECT_FALSE(sptp::qpc_to_mono_ns(1'000'001, 1'000'000, 10'000'000));
}

TEST(SptpQpcToMonoTest, RejectsTimestampOlderThanOneSecond) {
  EXPECT_FALSE(sptp::qpc_to_mono_ns(1, 1 + 10'000'001, 10'000'000));
  EXPECT_FALSE(sptp::qpc_to_mono_ns(1, 1 + 20'000'000, 10'000'000));
}

TEST(SptpQpcToMonoTest, RejectsHardwareClockValueFarFromTheCounter) {
  // A NIC clock in a different timebase looks like a huge age (or a future time) when read as QPC ticks.
  EXPECT_FALSE(sptp::qpc_to_mono_ns(9'000'000'000'000, 1'000'000, 10'000'000));
  EXPECT_FALSE(sptp::qpc_to_mono_ns(1, 9'000'000'000'000, 10'000'000));
}

TEST(SptpParseDelayReqTest, AcceptsMinimalRequest) {
  const auto packet = make_delay_req(0x1234);
  const auto req = sptp::parse_delay_req(packet);

  ASSERT_TRUE(req);
  EXPECT_EQ(req->sequence, 0x1234);
  EXPECT_EQ(req->sender, 0u);
  EXPECT_FALSE(req->moonlight);
  for (std::size_t i = 0; i < req->correction.size(); i++) {
    EXPECT_EQ(req->correction[i], 0xA0 + i);
  }
}

TEST(SptpParseDelayReqTest, SelectsSenderFromTlvOffset) {
  EXPECT_EQ(sptp::parse_delay_req(make_delay_req(1, 2))->sender, 2u);
  EXPECT_EQ(sptp::parse_delay_req(make_delay_req(1, 7))->sender, 3u);
  EXPECT_EQ(sptp::parse_delay_req(make_delay_req(1, 0x0104))->sender, 0u);
}

TEST(SptpParseDelayReqTest, AcceptsMoonlightFlag) {
  const auto req = sptp::parse_delay_req(make_delay_req(0x4321, std::nullopt, 0x6400));

  ASSERT_TRUE(req);
  EXPECT_TRUE(req->moonlight);
  EXPECT_EQ(req->sequence, 0x4321);
  EXPECT_EQ(req->correction[0], 0xA0);
}

TEST(SptpParseDelayReqTest, MoonlightRequestIgnoresAlternateResponsePort) {
  // The replies must come from the port the client sent to, or NAT drops them.
  const auto req = sptp::parse_delay_req(make_delay_req(1, 2, 0x6400));

  ASSERT_TRUE(req);
  EXPECT_EQ(req->sender, 0u);
}

TEST(SptpParseDelayReqTest, IgnoresOtherTlvTypes) {
  auto packet = make_delay_req(1, 3);
  packet[sptp::SYNC_SIZE] = 0x20;
  packet[sptp::SYNC_SIZE + 1] = 0x08;

  EXPECT_EQ(sptp::parse_delay_req(packet)->sender, 0u);
}

TEST(SptpParseDelayReqTest, IgnoresTruncatedTlv) {
  auto packet = make_delay_req(1, 3);
  packet.resize(packet.size() - 1);

  const auto req = sptp::parse_delay_req(packet);
  ASSERT_TRUE(req);
  EXPECT_EQ(req->sender, 0u);
}

TEST(SptpParseDelayReqTest, RejectsShortPacket) {
  auto packet = make_delay_req(1);
  packet.resize(sptp::SYNC_SIZE - 1);

  EXPECT_FALSE(sptp::parse_delay_req(packet));
}

TEST(SptpParseDelayReqTest, RejectsOtherMessageTypes) {
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x2400, 0x0)));
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x2400, 0xB)));
}

TEST(SptpParseDelayReqTest, RejectsMissingFlags) {
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x0400)));  // no ProfileSpecific1
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x2000)));  // no Unicast
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x2600)));  // extra TwoStep
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x4400)));  // Moonlight flag without ProfileSpecific1
  EXPECT_FALSE(sptp::parse_delay_req(make_delay_req(1, std::nullopt, 0x6600)));  // Moonlight flag and extra TwoStep
}

TEST(SptpBuildSyncTest, EncodesHeaderAndTimestamp) {
  // 5 s and 123456789 ns past the epoch, plus a seconds value that needs more than 32 bits.
  const sptp::ns_t seconds = (sptp::ns_t {1} << 32) + 5;
  const sptp::ns_t t4 = seconds * 1'000'000'000 + 123456789;
  const auto sync = sptp::build_sync(CLOCK_ID, 0xBEEF, t4);

  EXPECT_EQ(sync.size(), sptp::SYNC_SIZE);
  EXPECT_EQ(sync[0], 0x0);
  EXPECT_EQ(sync[1], 0x12);
  EXPECT_EQ(read16(sync.data() + 2), sptp::SYNC_SIZE);
  EXPECT_EQ(read16(sync.data() + 6), 0x0600);  // Unicast | TwoStep
  EXPECT_EQ(read32(sync.data() + 20), 0x01020304u);
  EXPECT_EQ(read32(sync.data() + 24), 0x05060708u);
  EXPECT_EQ(read16(sync.data() + 28), 1);
  EXPECT_EQ(read16(sync.data() + 30), 0xBEEF);
  EXPECT_EQ(sync[32], 0);
  EXPECT_EQ(sync[33], 0x7f);
  EXPECT_EQ(read16(sync.data() + 34), 1);  // seconds, high 16 bits
  EXPECT_EQ(read32(sync.data() + 36), 5u);  // seconds, low 32 bits
  EXPECT_EQ(read32(sync.data() + 40), 123456789u);
  for (int i = 8; i < 16; i++) {
    EXPECT_EQ(sync[i], 0) << "correctionField byte " << i;
  }
}

TEST(SptpBuildAnnounceTest, EncodesHeaderAndBody) {
  const std::array<std::uint8_t, 8> correction {1, 2, 3, 4, 5, 6, 7, 8};
  const auto announce = sptp::build_announce(CLOCK_ID, 0x0042, 9 * 1'000'000'000LL + 42, correction);

  EXPECT_EQ(announce.size(), sptp::ANNOUNCE_SIZE);
  EXPECT_EQ(announce[0], 0xB);
  EXPECT_EQ(announce[1], 0x12);
  EXPECT_EQ(read16(announce.data() + 2), sptp::ANNOUNCE_SIZE);
  EXPECT_EQ(read16(announce.data() + 6), 0x0408);  // Unicast | PTPTimescale
  EXPECT_TRUE(std::equal(correction.begin(), correction.end(), announce.begin() + 8));
  EXPECT_EQ(read32(announce.data() + 20), 0x01020304u);
  EXPECT_EQ(read16(announce.data() + 30), 0x0042);
  EXPECT_EQ(announce[32], 5);
  EXPECT_EQ(announce[33], 0);

  const auto *body = announce.data() + sptp::HEADER_SIZE;
  EXPECT_EQ(read32(body + 2), 9u);
  EXPECT_EQ(read32(body + 6), 42u);
  EXPECT_EQ(read16(body + 10), sptp::UTC_OFFSET_S);
  EXPECT_EQ(body[13], 128);  // priority1
  EXPECT_EQ(body[14], 6);  // clockClass
  EXPECT_EQ(body[15], 0x21);  // clockAccuracy
  EXPECT_EQ(read16(body + 16), 23008);
  EXPECT_EQ(body[18], 128);  // priority2
  EXPECT_EQ(read32(body + 19), 0x01020304u);
  EXPECT_EQ(read32(body + 23), 0x05060708u);
  EXPECT_EQ(read16(body + 27), 0);
  EXPECT_EQ(body[29], 0x20);  // GNSS
}

TEST(SptpBuildAnnounceTest, EncodesMonotonicTimescale) {
  const std::array<std::uint8_t, 8> correction {};
  const auto announce = sptp::build_announce(CLOCK_ID, 7, 12 * 1'000'000'000LL + 34, correction, sptp::timescale_e::monotonic);

  EXPECT_EQ(read16(announce.data() + 6), 0x0400);  // Unicast only, no PTPTimescale
  const auto *body = announce.data() + sptp::HEADER_SIZE;
  EXPECT_EQ(read32(body + 2), 12u);
  EXPECT_EQ(read32(body + 6), 34u);
  EXPECT_EQ(read16(body + 10), 0);  // currentUtcOffset
  EXPECT_EQ(body[29], 0xA0);  // internal oscillator
}
