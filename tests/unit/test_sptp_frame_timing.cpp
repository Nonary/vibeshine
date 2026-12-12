/**
 * @file tests/unit/test_sptp_frame_timing.cpp
 * @brief Test src/sptp_frame_timing.*
 */
#include "src/sptp_frame_timing.h"

#include <chrono>
#include <cstdint>
#include <gtest/gtest.h>
#include <vector>

using namespace std::chrono_literals;
namespace ft = sptp::frame_timing;

namespace {
  ft::entry_t make_entry(std::uint32_t i) {
    return {.frame_index = i, .rtp_timestamp = i * 1500, .capture_ns = 1'000'000'000'000LL + i * 16'666'667LL};
  }
}  // namespace

TEST(SptpFrameTiming, NormalizeSetting) {
  EXPECT_EQ(ft::normalize_setting(-5), 0u);
  EXPECT_EQ(ft::normalize_setting(0), 0u);
  EXPECT_EQ(ft::normalize_setting(1), ft::EVERY_FRAME);
  EXPECT_EQ(ft::normalize_setting(2), 2u);
  EXPECT_EQ(ft::normalize_setting(1000), 1000u);
  EXPECT_EQ(ft::normalize_setting(10'000'000), ft::MAX_INTERVAL_MS);
}

TEST(SptpFrameTiming, EncodesLittleEndianLayout) {
  const std::vector<ft::entry_t> entries {{.frame_index = 0x04030201, .rtp_timestamp = 0x08070605, .capture_ns = 0x100F0E0D0C0B0A09}};
  const auto packet = ft::encode_packet(entries);
  const std::vector<std::uint8_t> expected {
    0x19, 0x03,  // type 0x0319
    0x12, 0x00,  // payload length 18
    0x01,  // version
    0x01,  // count
    0x01, 0x02, 0x03, 0x04,
    0x05, 0x06, 0x07, 0x08,
    0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10,
  };
  EXPECT_EQ(packet, expected);
}

TEST(SptpFrameTiming, RoundTripsAndRejectsBadPackets) {
  std::vector<ft::entry_t> entries;
  for (std::uint32_t i = 0; i < ft::MAX_ENTRIES; i++) {
    entries.push_back(make_entry(i));
  }
  entries.back().capture_ns = -1;  // Negative values survive the trip.

  auto packet = ft::encode_packet(entries);
  ASSERT_EQ(packet.size(), ft::MAX_PACKET_SIZE);
  EXPECT_EQ(ft::decode_packet(packet), entries);

  EXPECT_TRUE(ft::encode_packet({}).empty());
  entries.push_back(make_entry(99));
  EXPECT_TRUE(ft::encode_packet(entries).empty());

  auto truncated = packet;
  truncated.pop_back();
  EXPECT_FALSE(ft::decode_packet(truncated));

  auto bad_version = packet;
  bad_version[4] = 2;
  EXPECT_FALSE(ft::decode_packet(bad_version));

  auto bad_type = packet;
  bad_type[0] = 0x18;
  EXPECT_FALSE(ft::decode_packet(bad_type));
}

TEST(SptpFrameTiming, DisabledRecordsNothing) {
  ft::recorder_t recorder {0};
  EXPECT_FALSE(recorder.enabled());
  recorder.record(make_entry(1));
  EXPECT_TRUE(recorder.take(ft::recorder_t::clock::now()).empty());
}

TEST(SptpFrameTiming, EveryFrameReturnsAllInOrder) {
  ft::recorder_t recorder {ft::EVERY_FRAME};
  const auto now = ft::recorder_t::clock::now();
  EXPECT_TRUE(recorder.take(now).empty());

  for (std::uint32_t i = 0; i < 5; i++) {
    recorder.record(make_entry(i));
  }
  const auto taken = recorder.take(now);
  ASSERT_EQ(taken.size(), 5u);
  for (std::uint32_t i = 0; i < 5; i++) {
    EXPECT_EQ(taken[i], make_entry(i));
  }

  // Nothing is held back by an interval.
  recorder.record(make_entry(5));
  EXPECT_EQ(recorder.take(now), std::vector {make_entry(5)});
}

TEST(SptpFrameTiming, EveryFrameDropsOldestWhenFull) {
  ft::recorder_t recorder {ft::EVERY_FRAME};
  for (std::uint32_t i = 0; i < ft::MAX_PENDING + 3; i++) {
    recorder.record(make_entry(i));
  }
  EXPECT_EQ(recorder.dropped(), 3u);
  const auto taken = recorder.take(ft::recorder_t::clock::now());
  ASSERT_EQ(taken.size(), ft::MAX_PENDING);
  EXPECT_EQ(taken.front(), make_entry(3));
}

TEST(SptpFrameTiming, IntervalSendsNewestOncePerInterval) {
  ft::recorder_t recorder {1000};
  const auto t0 = ft::recorder_t::clock::now();

  // Nothing recorded yet: the interval does not start.
  EXPECT_TRUE(recorder.take(t0).empty());

  recorder.record(make_entry(1));
  recorder.record(make_entry(2));
  EXPECT_EQ(recorder.take(t0), std::vector {make_entry(2)});

  recorder.record(make_entry(3));
  EXPECT_TRUE(recorder.take(t0 + 999ms).empty());
  recorder.record(make_entry(4));
  EXPECT_EQ(recorder.take(t0 + 1000ms), std::vector {make_entry(4)});

  // Taken entries are not sent again.
  EXPECT_TRUE(recorder.take(t0 + 5000ms).empty());
  EXPECT_EQ(recorder.dropped(), 0u);
}
