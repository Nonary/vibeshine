#pragma once

#include <cerrno>
#include <chrono>
#include <cstddef>
#include <optional>
#include <sys/types.h>

namespace platf::udp_batch_retry {
  constexpr auto retry_budget = std::chrono::milliseconds {2};

  inline bool offload_rejected(int error) {
    return error == EINVAL || error == EMSGSIZE || error == ENOPROTOOPT ||
           error == EOPNOTSUPP || error == EIO;
  }

  // Each successful chunk reports the number of datagrams it accepted.
  template<class SendChunk>
  int send_blocks(std::size_t block_count, std::size_t &blocks_accepted, SendChunk &&send_chunk) {
    while (blocks_accepted < block_count) {
      const auto sent = send_chunk(blocks_accepted);
      if (sent < 0) {
        return errno;
      }
      blocks_accepted += static_cast<std::size_t>(sent);
    }
    return 0;
  }

  class retry_t {
  public:
    // Give each chunk one nonblocking attempt. Share a single pressure deadline
    // across the batch for any waits and retries.
    template<class Send, class Wait, class Cancelled, class Now>
    ssize_t send(Send &&attempt, Wait &&wait, Cancelled &&cancelled, Now &&now) {
      bool retrying = false;
      for (;;) {
        if (cancelled()) {
          errno = ECANCELED;
          return -1;
        }
        if (retrying && now() >= *deadline) {
          errno = EAGAIN;
          return -1;
        }

        const auto sent = attempt();
        if (sent >= 0 || (errno != EAGAIN && errno != EWOULDBLOCK)) {
          return sent;
        }

        const auto after_send = now();
        if (!deadline) {
          deadline = after_send + retry_budget;
        }
        const auto remaining = *deadline - after_send;
        if (remaining <= decltype(remaining)::zero() || !wait(remaining)) {
          errno = EAGAIN;
          return -1;
        }
        retrying = true;
      }
    }

  private:
    std::optional<std::chrono::steady_clock::time_point> deadline;
  };
}  // namespace platf::udp_batch_retry
