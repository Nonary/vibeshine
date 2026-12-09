#pragma once

#include <cerrno>
#include <chrono>
#include <optional>
#include <sys/types.h>

namespace platf::udp_batch_retry {
  constexpr auto retry_budget = std::chrono::milliseconds {2};

  inline bool offload_rejected(int error) {
    return error == EINVAL || error == EMSGSIZE || error == ENOPROTOOPT ||
           error == EOPNOTSUPP || error == EIO;
  }

  class retry_t {
  public:
    // Keep one pressure deadline across all syscalls for the batch, including
    // after a partial send. The first successful attempt needs no clock read.
    template<class Send, class Wait, class Cancelled, class Now>
    ssize_t send(Send &&attempt, Wait &&wait, Cancelled &&cancelled, Now &&now) {
      for (;;) {
        if (cancelled()) {
          errno = ECANCELED;
          return -1;
        }
        if (deadline && now() >= *deadline) {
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
      }
    }

  private:
    std::optional<std::chrono::steady_clock::time_point> deadline;
  };
}  // namespace platf::udp_batch_retry
