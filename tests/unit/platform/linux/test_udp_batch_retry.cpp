#include <gtest/gtest.h>

#include "src/platform/linux/udp_batch_retry.h"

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

    ssize_t send() {
      return batch.send(
        [&]() -> ssize_t {
          const auto error = errors.at(attempts++);
          if (error == 0) {
            return 1;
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
