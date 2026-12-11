#pragma once

#include <cstddef>
#include <cstdint>
#include <sstream>
#include <string>

namespace stream {
  struct video_batch_attempt_t {
    bool sent = false;
    bool allow_fallback = true;
    std::size_t packets_accepted = 0;
    int socket_errno = 0;
  };

  struct video_batch_send_result_t {
    bool sent = false;
    bool cancelled = false;
    bool used_fallback = false;
    std::size_t packets_accepted = 0;
    int socket_errno = 0;
  };

  // A rejected batch may use individual sends only when the platform says
  // batching is unsupported. Stop at the first failed packet: continuing would
  // silently punch holes in a frame and falsely count it as delivered.
  template<class SendBatch, class SendPacket, class Cancelled>
  video_batch_send_result_t send_video_batch(std::size_t packet_count,
                                           SendBatch &&send_batch, SendPacket &&send_packet, Cancelled &&cancelled) {
    video_batch_send_result_t result;
    if (cancelled()) {
      result.cancelled = true;
      return result;
    }
    const auto attempt = send_batch();
    if (attempt.sent) {
      result.sent = true;
      result.packets_accepted = packet_count;
      return result;
    }
    result.packets_accepted = attempt.packets_accepted;
    if (cancelled()) {
      result.cancelled = true;
      return result;
    }
    if (!attempt.allow_fallback || result.packets_accepted != 0) {
      result.socket_errno = attempt.socket_errno;
      return result;
    }
    result.used_fallback = true;
    for (std::size_t i = 0; i < packet_count; ++i) {
      if (cancelled()) {
        result.cancelled = true;
        return result;
      }
      if (!send_packet(i)) {
        result.cancelled = cancelled();
        return result;
      }
      ++result.packets_accepted;
    }
    result.sent = true;
    return result;
  }

  inline std::string video_send_failure_message(std::int64_t frame, unsigned block, std::size_t packets_accepted,
                                                int socket_errno, std::uint64_t failed_frames) {
    std::ostringstream message;
    message << "Video frame send aborted: frame=" << frame
            << "; block=" << block
            << "; packets accepted in failed batch=" << packets_accepted;
    if (socket_errno != 0) {
      message << "; socket errno=" << socket_errno;
    }
    message << "; failed frames since previous report=" << failed_frames;
    return message.str();
  }
}  // namespace stream
