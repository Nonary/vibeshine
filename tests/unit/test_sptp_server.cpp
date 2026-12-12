/**
 * @file tests/unit/test_sptp_server.cpp
 * @brief Test src/sptp_server.* on loopback.
 */
#include "src/sptp_protocol.h"
#include "src/sptp_server.h"

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <gtest/gtest.h>
#include <memory>
#include <optional>
#include <thread>
#include <vector>

#include <boost/asio.hpp>

namespace {
  using boost::asio::ip::udp;

  const auto LOOPBACK = boost::asio::ip::address {boost::asio::ip::address_v4::loopback()};

  std::uint16_t read16(const std::uint8_t *p) {
    return static_cast<std::uint16_t>(p[0] << 8 | p[1]);
  }

  std::uint32_t read32(const std::uint8_t *p) {
    return static_cast<std::uint32_t>(read16(p)) << 16 | read16(p + 2);
  }

  /**
   * @brief Build a DelayReq, optionally followed by an AlternateResponsePort TLV.
   */
  std::vector<std::uint8_t> make_delay_req(std::uint16_t sequence, std::optional<std::uint16_t> tlv_offset = std::nullopt, std::uint16_t flags = 0x2400) {
    std::vector<std::uint8_t> p(sptp::SYNC_SIZE, 0);
    p[0] = 0x1;
    p[6] = static_cast<std::uint8_t>(flags >> 8);
    p[7] = static_cast<std::uint8_t>(flags);
    p[30] = static_cast<std::uint8_t>(sequence >> 8);
    p[31] = static_cast<std::uint8_t>(sequence);
    if (tlv_offset) {
      const std::array<std::uint8_t, 6> tlv {0x20, 0x07, 0x00, 0x02, static_cast<std::uint8_t>(*tlv_offset >> 8), static_cast<std::uint8_t>(*tlv_offset)};
      p.insert(p.end(), tlv.begin(), tlv.end());
    }
    return p;
  }

  /**
   * @brief Pick a loopback UDP port that is currently free.
   */
  std::uint16_t free_port() {
    boost::asio::io_context io;
    udp::socket sock {io, udp::endpoint {LOOPBACK, 0}};
    return sock.local_endpoint().port();
  }
}  // namespace

class SptpServerTest: public ::testing::Test {
protected:
  void SetUp() override {
    event_port = free_port();
    general_port = free_port();
    sptp::hooks_t hooks;
    hooks.on_thread_start = [this] {
      thread_started = true;
    };
    server = sptp::start_server(LOOPBACK, event_port, general_port, std::move(hooks));
    ASSERT_TRUE(server);
  }

  /**
   * @brief Send a request to the server and wait for the Sync.
   * @param request Datagram to send.
   * @param client Socket that sends the request and receives the Sync.
   * @param sync_from Receives the source of the Sync.
   * @return The Sync datagram, or an empty vector if none arrived.
   */
  std::vector<std::uint8_t> exchange(const std::vector<std::uint8_t> &request, udp::socket &client, udp::endpoint &sync_from) {
    client.send_to(boost::asio::buffer(request), udp::endpoint {LOOPBACK, event_port});

    wait_for_datagram(client);
    std::array<std::uint8_t, 512> buf;
    boost::system::error_code ec;
    auto n = client.receive_from(boost::asio::buffer(buf), sync_from, 0, ec);
    return ec ? std::vector<std::uint8_t> {} : std::vector<std::uint8_t> {buf.begin(), buf.begin() + n};
  }

  /**
   * @brief Wait up to a second for a datagram.
   */
  static void wait_for_datagram(udp::socket &client) {
    client.non_blocking(true);
    boost::system::error_code ec;
    for (int i = 0; i < 100 && client.available(ec) == 0; i++) {
      std::this_thread::sleep_for(std::chrono::milliseconds {10});
    }
  }

  std::uint16_t event_port {};
  std::uint16_t general_port {};
  std::atomic_bool thread_started {false};
  std::unique_ptr<sptp::server_t> server;
};

TEST_F(SptpServerTest, AnswersDelayReqWithSync) {
  boost::asio::io_context io;
  udp::socket client {io, udp::endpoint {LOOPBACK, 0}};
  udp::endpoint from;

  const auto before = sptp::now_ns();
  const auto sync = exchange(make_delay_req(0x7777), client, from);
  const auto after = sptp::now_ns();

  ASSERT_EQ(sync.size(), sptp::SYNC_SIZE);
  EXPECT_EQ(sync[0], 0x0);
  EXPECT_EQ(read16(sync.data() + 30), 0x7777);
  EXPECT_EQ(from.port(), event_port);
  EXPECT_TRUE(thread_started);

  const auto offset_ns = sptp::ns_t {sptp::UTC_OFFSET_S} * 1'000'000'000;
  const auto t4 = (static_cast<sptp::ns_t>(read32(sync.data() + 36)) * 1'000'000'000) + read32(sync.data() + 40);
  EXPECT_GE(t4, before + offset_ns - 1'000'000'000);
  EXPECT_LE(t4, after + offset_ns + 1'000'000'000);
}

#ifdef __APPLE__
TEST_F(SptpServerTest, UsesKernelRxTimestamp) {
  boost::asio::io_context io;
  udp::socket client {io, udp::endpoint {LOOPBACK, 0}};
  udp::endpoint from;

  // The macOS kernel timestamp has microsecond resolution, while a userspace clock reading is a multiple of
  // 1000 ns only one time in a thousand. Ten consecutive hits cannot be a coincidence.
  for (std::uint16_t i = 0; i < 10; i++) {
    const auto sync = exchange(make_delay_req(i), client, from);
    ASSERT_EQ(sync.size(), sptp::SYNC_SIZE);
    EXPECT_EQ(read32(sync.data() + 40) % 1000, 0u) << "exchange " << i;
  }
}
#endif

TEST_F(SptpServerTest, RepliesFromAlternateSenderSocket) {
  boost::asio::io_context io;
  udp::socket client {io, udp::endpoint {LOOPBACK, 0}};
  udp::endpoint from;

  const auto sync = exchange(make_delay_req(5, 3), client, from);

  ASSERT_EQ(sync.size(), sptp::SYNC_SIZE);
  EXPECT_EQ(read16(sync.data() + 30), 5);
  EXPECT_NE(from.port(), event_port);
}

TEST_F(SptpServerTest, MoonlightRequestGetsBothRepliesAtSourcePort) {
  boost::asio::io_context io;
  udp::socket client {io, udp::endpoint {LOOPBACK, 0}};
  udp::endpoint from;

  // The Moonlight flag, plus an alternate response port that must be ignored.
  const auto before = sptp::mono_now_ns();
  const auto sync = exchange(make_delay_req(0x0102, 3, 0x6400), client, from);
  const auto after = sptp::mono_now_ns();

  ASSERT_EQ(sync.size(), sptp::SYNC_SIZE);
  EXPECT_EQ(sync[0], 0x0);
  EXPECT_EQ(read16(sync.data() + 30), 0x0102);
  EXPECT_EQ(from.port(), event_port);

  // T4 is on the monotonic clock. Kernel timestamps on the system clock are converted, so allow some slack.
  const auto t4 = (static_cast<sptp::ns_t>(read32(sync.data() + 36)) * 1'000'000'000) + read32(sync.data() + 40);
  EXPECT_GE(t4, before - 10'000'000);
  EXPECT_LE(t4, after + 10'000'000);

  wait_for_datagram(client);
  std::array<std::uint8_t, 512> buf;
  boost::system::error_code ec;
  const auto n = client.receive_from(boost::asio::buffer(buf), from, 0, ec);
  ASSERT_FALSE(ec);
  ASSERT_EQ(n, sptp::ANNOUNCE_SIZE);
  EXPECT_EQ(buf[0], 0xB);
  EXPECT_EQ(read16(buf.data() + 6), 0x0400);  // monotonic: no PTPTimescale
  EXPECT_EQ(read16(buf.data() + 30), 0x0102);
  EXPECT_EQ(from.port(), event_port);

  const auto *body = buf.data() + sptp::HEADER_SIZE;
  const auto t1 = (static_cast<sptp::ns_t>(read32(body + 2)) * 1'000'000'000) + read32(body + 6);
  EXPECT_GE(t1, t4 - 10'000'000);
  EXPECT_LE(t1, sptp::mono_now_ns() + 10'000'000);
}

TEST_F(SptpServerTest, KeepsServingMoonlightRequests) {
  boost::asio::io_context io;
  udp::socket client {io, udp::endpoint {LOOPBACK, 0}};
  udp::endpoint from;

  for (std::uint16_t i = 0; i < 20; i++) {
    const auto sync = exchange(make_delay_req(i, std::nullopt, 0x6400), client, from);
    ASSERT_EQ(sync.size(), sptp::SYNC_SIZE) << "exchange " << i;
    EXPECT_EQ(read16(sync.data() + 30), i);

    // Discard the Announce before the next exchange.
    wait_for_datagram(client);
    std::array<std::uint8_t, 512> buf;
    boost::system::error_code ec;
    client.receive_from(boost::asio::buffer(buf), from, 0, ec);
  }
}

TEST_F(SptpServerTest, IgnoresInvalidRequestsAndKeepsServing) {
  boost::asio::io_context io;
  udp::socket client {io, udp::endpoint {LOOPBACK, 0}};
  udp::endpoint from;

  EXPECT_TRUE(exchange(make_delay_req(1, std::nullopt, 0x0400), client, from).empty());
  EXPECT_EQ(exchange(make_delay_req(2), client, from).size(), sptp::SYNC_SIZE);
}

TEST(SptpStartTest, FailsWhenEventPortIsInUse) {
  boost::asio::io_context io;
  udp::socket blocker {io, udp::endpoint {LOOPBACK, 0}};
  const auto port = blocker.local_endpoint().port();
  std::vector<sptp::log_level_e> levels;
  sptp::hooks_t hooks;
  hooks.log = [&levels](sptp::log_level_e level, const std::string &) {
    levels.push_back(level);
  };

  EXPECT_FALSE(sptp::start_server(LOOPBACK, port, free_port(), std::move(hooks)));
  ASSERT_FALSE(levels.empty());
  EXPECT_EQ(levels.back(), sptp::log_level_e::error);
}

TEST(SptpStartTest, FailsWhenGeneralPortIsInUse) {
  boost::asio::io_context io;
  udp::socket blocker {io, udp::endpoint {LOOPBACK, 0}};
  const auto port = blocker.local_endpoint().port();

  EXPECT_FALSE(sptp::start_server(LOOPBACK, free_port(), port));
}

TEST(SptpStartTest, StopsWhenDestroyed) {
  const auto event_port = free_port();
  {
    auto server = sptp::start_server(LOOPBACK, event_port, free_port());
    ASSERT_TRUE(server);
  }

  // The event port is free again once the server is gone.
  boost::asio::io_context io;
  udp::socket sock {io};
  sock.open(udp::v4());
  boost::system::error_code ec;
  sock.bind(udp::endpoint {LOOPBACK, event_port}, ec);
  EXPECT_FALSE(ec) << ec.message();
}
