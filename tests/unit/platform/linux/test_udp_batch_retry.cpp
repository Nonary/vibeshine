#include <gtest/gtest.h>

#include "src/platform/linux/udp_batch_retry.h"
#include "src/video_send.h"

#include <algorithm>
#include <cstddef>
#include <vector>

namespace {
  namespace retry = platf::udp_batch_retry;
  using namespace std::chrono_literals;

  struct sender_t {
    retry::retry_t batch {};
    std::chrono::steady_clock::time_point time {};
    std::vector<int> errors;
    std::size_t attempts = 0;
    unsigned waits = 0;
    bool cancelled = false;
    bool cancel_during_wait = false;
    bool writable = true;

    ssize_t send(ssize_t accepted = 1) {
      return batch.send(
        [&]() -> ssize_t {
          const auto error = errors.at(attempts++);
          if (error == 0) {
            return accepted;
          }
          errno = error;
          return -1;
        },
        [&](auto remaining) {
          EXPECT_GT(remaining, 0ms);
          EXPECT_LE(remaining, retry::retry_budget);
          ++waits;
          time += std::min(remaining, std::chrono::steady_clock::duration {1ms});
          cancelled |= cancel_during_wait;
          return writable;
        },
        [&] { return cancelled; },
        [&] { return time; }
      );
    }
  };
}  // namespace

TEST(LinuxUdpBatchRetry, PressureBudgetIsSharedAcrossPartialProgress) {
  sender_t sender {.errors = {EAGAIN, 0, EWOULDBLOCK}};
  ASSERT_EQ(sender.send(), 1);
  const auto sent = sender.send();
  EXPECT_EQ(errno, EAGAIN);
  EXPECT_EQ(sent, -1);
  EXPECT_EQ(sender.attempts, 3u);
  EXPECT_EQ(sender.waits, 2u);
  EXPECT_EQ(sender.time.time_since_epoch(), retry::retry_budget);
}

TEST(LinuxUdpBatchRetry, ExpiredBudgetStillAttemptsRemainingChunk) {
  sender_t sender {.errors = {EAGAIN, 0, 0}};
  std::size_t blocks_accepted = 0;
  std::vector<std::size_t> chunk_offsets;
  const auto error = retry::send_blocks(46, blocks_accepted, [&](std::size_t offset) {
    chunk_offsets.push_back(offset);
    if (offset == 0) {
      return sender.send(43);
    }
    sender.time += 1ms;
    return sender.send(3);
  });
  EXPECT_EQ(error, 0);
  EXPECT_EQ(blocks_accepted, 46u);
  EXPECT_EQ(chunk_offsets, (std::vector<std::size_t> {0, 43}));
  EXPECT_EQ(sender.attempts, 3u);
  EXPECT_EQ(sender.waits, 1u);
}

TEST(LinuxUdpBatchRetry, ExpiredBudgetDoesNotWaitWhenRemainingChunkWouldBlock) {
  sender_t sender {.errors = {EAGAIN, 0, EWOULDBLOCK}};
  ASSERT_EQ(sender.send(43), 43);
  sender.time += 1ms;
  const auto sent = sender.send(3);
  EXPECT_EQ(errno, EAGAIN);
  EXPECT_EQ(sent, -1);
  EXPECT_EQ(sender.attempts, 3u);
  EXPECT_EQ(sender.waits, 1u);
}

TEST(LinuxUdpBatchRetry, CancellationBeforeSendAndAfterWaitPreventsFurtherAttempts) {
  sender_t stopped {.errors = {}, .cancelled = true};
  const auto stopped_result = stopped.send();
  EXPECT_EQ(errno, ECANCELED);
  EXPECT_EQ(stopped_result, -1);
  EXPECT_EQ(stopped.attempts, 0u);

  sender_t sender {.errors = {EAGAIN}, .cancel_during_wait = true};
  const auto sent = sender.send();
  EXPECT_EQ(errno, ECANCELED);
  EXPECT_EQ(sent, -1);
  EXPECT_EQ(sender.attempts, 1u);
  EXPECT_EQ(sender.waits, 1u);
}

TEST(LinuxUdpBatchRetry, SocketWithoutWriteReadinessFailsTheBatch) {
  sender_t sender {.errors = {EAGAIN}, .writable = false};
  const auto sent = sender.send();
  EXPECT_EQ(errno, EAGAIN);
  EXPECT_EQ(sent, -1);
  EXPECT_EQ(sender.attempts, 1u);
}

TEST(LinuxUdpBatchRetry, PressureAndCancellationDoNotIndicateOffloadRejection) {
  EXPECT_FALSE(retry::offload_rejected(EAGAIN));
  EXPECT_FALSE(retry::offload_rejected(ENOBUFS));
  EXPECT_FALSE(retry::offload_rejected(ECANCELED));
  EXPECT_TRUE(retry::offload_rejected(EOPNOTSUPP));
}

TEST(LinuxUdpBatchRetry, PartialBatchTimeoutReportsAcceptedPacketsWithoutReplaying) {
  // Model a sendmmsg() prefix and a full GSO chunk followed by pressure.
  for (const std::size_t prefix : {3u, 43u}) {
    sender_t sender {.errors = {0, EAGAIN, EAGAIN}};
    std::vector<std::size_t> chunk_offsets;
    unsigned individual_calls = 0;
    const auto result = stream::send_video_batch(46,
      [&] {
        stream::video_batch_attempt_t attempt {.allow_fallback = false};
        attempt.socket_errno = retry::send_blocks(46, attempt.packets_accepted, [&](std::size_t offset) {
          chunk_offsets.push_back(offset);
          return sender.send(static_cast<ssize_t>(prefix));
        });
        attempt.sent = attempt.socket_errno == 0;
        return attempt;
      },
      [&](std::size_t) { ++individual_calls; return true; },
      [] { return false; });
    EXPECT_FALSE(result.sent);
    EXPECT_FALSE(result.cancelled);
    EXPECT_FALSE(result.used_fallback);
    EXPECT_EQ(result.packets_accepted, prefix);
    EXPECT_EQ(result.socket_errno, EAGAIN);
    EXPECT_EQ(chunk_offsets, (std::vector<std::size_t> {0, prefix}));
    EXPECT_EQ(individual_calls, 0u);
    EXPECT_EQ(sender.attempts, 3u);
    EXPECT_EQ(sender.waits, 2u);
    EXPECT_EQ(sender.time.time_since_epoch(), retry::retry_budget);
  }
}

TEST(LinuxUdpBatchRetry, HardSendErrorAppearsInFrameAbortWarning) {
  sender_t sender {.errors = {EMSGSIZE}};
  const auto result = stream::send_video_batch(46,
    [&] {
      stream::video_batch_attempt_t attempt {.allow_fallback = false};
      attempt.socket_errno = retry::send_blocks(46, attempt.packets_accepted, [&](std::size_t) { return sender.send(); });
      attempt.sent = attempt.socket_errno == 0;
      return attempt;
    },
    [](std::size_t) { return false; },
    [] { return false; });
  ASSERT_FALSE(result.sent);
  EXPECT_EQ(result.packets_accepted, 0u);
  EXPECT_EQ(result.socket_errno, EMSGSIZE);
  EXPECT_EQ(sender.attempts, 1u);
  EXPECT_EQ(sender.waits, 0u);
  EXPECT_EQ(stream::video_send_failure_message(27, 2, result.packets_accepted, result.socket_errno, 1),
    "Video frame send aborted: frame=27; block=2; packets accepted in failed batch=0; socket errno=" +
      std::to_string(EMSGSIZE) + "; failed frames since previous report=1");
}
