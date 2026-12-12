/**
 * @file src/sptp_server.cpp
 * @brief UDP responder for Simple Precision Time Protocol (SPTP) requests.
 * @details This is the server half of SPTP (Simple Unicast PTP). Every DelayReq received on the event port is answered
 *          on its own, with no subscription state. The local clock is served as a grandmaster:
 *          - T4 = RX timestamp of the request
 *          - Sync to the request's source address and port, originTimestamp = T4, T1 = its TX timestamp
 *          - Announce to the same address on the general port, originTimestamp = T1, correctionField = the request's
 *            correctionField
 *
 *          The AlternateResponsePort TLV in the request selects which of the send sockets, and therefore which source
 *          port, the replies leave from.
 *
 *          A request with the Moonlight extension flag (see delay_req_t::moonlight) differs in two ways: the Announce
 *          also goes to the request's source port, from the event port, and the timestamps are the host's monotonic
 *          clock rather than the PTP timescale.
 *
 *          Each timestamp stays on the clock it was taken on: the system clock for kernel timestamps on Linux and
 *          macOS, otherwise the monotonic clock (see mono_now_ns()). It is converted only when a client asks for the
 *          other clock.
 */
// standard includes
#include <array>
#include <atomic>
#include <chrono>
#include <cstring>
#include <random>
#include <span>
#include <thread>
#include <utility>

// platform includes
#ifdef _WIN32
  #include <winsock2.h>
  #include <ws2tcpip.h>
// clang-format off
  #include <mswsock.h>
  #include <mstcpip.h>
// clang-format on
#endif
#ifdef __linux__
  #include <linux/errqueue.h>
  #include <linux/net_tstamp.h>
  #include <poll.h>
#endif
#if defined(__linux__) || defined(__APPLE__)
  #include <netinet/in.h>
  #include <sys/socket.h>
  #include <sys/time.h>

  // The kernel attaches an RX timestamp to datagrams as a control message.
  #define SPTP_KERNEL_RX_TIMESTAMPS
#endif

// lib includes
#include <boost/asio.hpp>

// local includes
#include "sptp_protocol.h"
#include "sptp_server.h"

using namespace std::literals;
using boost::asio::ip::udp;

namespace sptp {

  namespace {
    constexpr ns_t NS_PER_SEC = 1'000'000'000;
#if defined(_WIN32)
    constexpr std::uint32_t TX_TIMESTAMPS_BUFFERED = 8;  ///< Windows: TX timestamps the kernel keeps per socket until they are read.
#endif

    /**
     * @brief Forward a message to the log hook, if there is one.
     */
    void log(const hooks_t &hooks, log_level_e level, const std::string &message) {
      if (hooks.log) {
        hooks.log(level, message);
      }
    }

#ifdef SPTP_KERNEL_RX_TIMESTAMPS
    /**
     * @brief Find the kernel timestamp in the control messages of a received message.
     * @details Linux provides a nanosecond software timestamp (`SCM_TIMESTAMPING`). macOS provides a microsecond
     *          wall-clock timestamp (`SCM_TIMESTAMP`).
     */
    std::optional<ns_t> cmsg_timestamp(msghdr *msg) {
      for (cmsghdr *c = CMSG_FIRSTHDR(msg); c; c = CMSG_NXTHDR(msg, c)) {
  #ifdef __linux__
        if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_TIMESTAMPING) {
          scm_timestamping tss;
          std::memcpy(&tss, CMSG_DATA(c), sizeof(tss));
          if (tss.ts[0].tv_sec || tss.ts[0].tv_nsec) {
            return ns_t(tss.ts[0].tv_sec) * NS_PER_SEC + tss.ts[0].tv_nsec;
          }
        }
  #else
        if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_TIMESTAMP) {
          timeval tv;
          std::memcpy(&tv, CMSG_DATA(c), sizeof(tv));
          return ns_t(tv.tv_sec) * NS_PER_SEC + ns_t(tv.tv_usec) * 1000;
        }
  #endif
      }
      return std::nullopt;
    }
#endif

#if defined(SPTP_KERNEL_RX_TIMESTAMPS) || defined(_WIN32)
    udp::endpoint to_endpoint(const sockaddr_storage &ss) {
      if (ss.ss_family == AF_INET6) {
        const auto &a = reinterpret_cast<const sockaddr_in6 &>(ss);
        boost::asio::ip::address_v6::bytes_type bytes;
        std::memcpy(bytes.data(), &a.sin6_addr, bytes.size());
        return {boost::asio::ip::address_v6(bytes, a.sin6_scope_id), ntohs(a.sin6_port)};
      }

      const auto &a = reinterpret_cast<const sockaddr_in &>(ss);
      return {boost::asio::ip::address_v4(ntohl(a.sin_addr.s_addr)), ntohs(a.sin_port)};
    }
#endif

    /**
     * @brief A timestamp on the clock it was taken on.
     */
    struct stamp_t {
      ns_t ns;  ///< Nanoseconds on the clock that `wall` names.
      bool wall;  ///< `ns` is on the system clock (kernel timestamps on Linux and macOS), otherwise the monotonic clock.

      /**
       * @brief Get the timestamp on the monotonic clock.
       */
      ns_t mono() const {
        return wall ? ns - wall_minus_mono_ns() : ns;
      }

      /**
       * @brief Get the timestamp on the system clock.
       */
      ns_t system() const {
        return wall ? ns : ns + wall_minus_mono_ns();
      }
    };

    /**
     * @brief Take a userspace timestamp, for when the kernel provides none.
     */
    stamp_t mono_stamp() {
      return {mono_now_ns(), false};
    }

#ifdef _WIN32
    /**
     * @brief Convert a QueryPerformanceCounter timestamp from the kernel to the monotonic clock.
     * @param timestamp Counter value from a control message or `SIO_GET_TX_TIMESTAMP`. Zero means there is none.
     * @return Monotonic time, or `std::nullopt` if the timestamp is not usable.
     */
    std::optional<ns_t> kernel_timestamp_to_mono(std::uint64_t timestamp) {
      static const auto ticks_per_sec = [] {
        LARGE_INTEGER frequency;
        QueryPerformanceFrequency(&frequency);
        return static_cast<std::uint64_t>(frequency.QuadPart);
      }();

      LARGE_INTEGER now_ticks;
      QueryPerformanceCounter(&now_ticks);
      return qpc_to_mono_ns(timestamp, static_cast<std::uint64_t>(now_ticks.QuadPart), ticks_per_sec);
    }

    /**
     * @brief Look up the `WSARecvMsg` extension function, which `ws2_32` does not export.
     * @param sock Any UDP socket.
     * @return The function, or `nullptr` if it is not available.
     */
    LPFN_WSARECVMSG load_wsarecvmsg(SOCKET sock) {
      GUID id = WSAID_WSARECVMSG;
      LPFN_WSARECVMSG function = nullptr;
      DWORD bytes = 0;
      if (WSAIoctl(sock, SIO_GET_EXTENSION_FUNCTION_POINTER, &id, sizeof(id), &function, sizeof(function), &bytes, nullptr, nullptr) == SOCKET_ERROR) {
        return nullptr;
      }
      return function;
    }
#endif

    /**
     * @brief Open a non-blocking UDP socket bound to a port.
     * @param sock Socket to open.
     * @param endpoint Local address and port to bind. Port 0 selects an ephemeral port.
     * @param timestamps Request kernel RX timestamps (Linux, macOS and Windows) and TX timestamps (Linux and Windows).
     * @param kernel_timestamps Optionally receives whether the kernel timestamps are active. On Linux and macOS a
     *                          failure to enable them fails the socket. On Windows it is not fatal because the
     *                          network adapter may not provide them, and the userspace clock is used instead.
     * @return An empty string on success, otherwise the reason it failed.
     */
    std::string open_socket(udp::socket &sock, const udp::endpoint &endpoint, bool timestamps, bool *kernel_timestamps = nullptr) {
      boost::system::error_code ec;
      bool timestamps_active = false;
      sock.open(endpoint.protocol(), ec);
#ifndef _WIN32
      // On Windows SO_REUSEADDR would let us bind a port that another process already holds.
      if (!ec) {
        sock.set_option(boost::asio::socket_base::reuse_address(true), ec);
      }
#endif
      if (!ec && endpoint.protocol() == udp::v6()) {
        sock.set_option(boost::asio::ip::v6_only(false), ec);  // serve IPv4 too
      }
#ifdef __linux__
      if (!ec && timestamps) {
        int flags = SOF_TIMESTAMPING_TX_SOFTWARE | SOF_TIMESTAMPING_RX_SOFTWARE | SOF_TIMESTAMPING_SOFTWARE;
        if (setsockopt(sock.native_handle(), SOL_SOCKET, SO_TIMESTAMPING, &flags, sizeof(flags)) < 0) {
          ec = boost::system::error_code {errno, boost::system::system_category()};
        }
        timestamps_active = !ec;
      }
#elif defined(__APPLE__)
      if (!ec && timestamps) {
        int on = 1;
        if (setsockopt(sock.native_handle(), SOL_SOCKET, SO_TIMESTAMP, &on, sizeof(on)) < 0) {
          ec = boost::system::error_code {errno, boost::system::system_category()};
        }
        timestamps_active = !ec;
      }
#elif defined(_WIN32)
      if (!ec && timestamps) {
        TIMESTAMPING_CONFIG config {};
        config.Flags = TIMESTAMPING_FLAG_RX | TIMESTAMPING_FLAG_TX;
        config.TxTimestampsBuffered = TX_TIMESTAMPS_BUFFERED;
        DWORD bytes = 0;
        timestamps_active = WSAIoctl(sock.native_handle(), SIO_TIMESTAMPING, &config, sizeof(config), nullptr, 0, &bytes, nullptr, nullptr) == 0;
      }
#else
      (void) timestamps;
#endif
      if (!ec) {
        sock.bind(endpoint, ec);
      }
      if (!ec) {
        sock.non_blocking(true, ec);
      }
      if (ec) {
        return "unable to bind to UDP port " + std::to_string(endpoint.port()) + ": " + ec.message();
      }
      if (kernel_timestamps) {
        *kernel_timestamps = timestamps_active;
      }
      return {};
    }

    /**
     * @brief Receive one datagram without blocking.
     * @param sock Socket to read from.
     * @param buf Buffer for the datagram.
     * @param from Receives the sender.
     * @param rx Receives the RX timestamp, from the kernel when available.
     * @return Size of the datagram, or 0 if there is none.
     */
    std::size_t receive(udp::socket &sock, std::span<std::uint8_t> buf, udp::endpoint &from, stamp_t &rx) {
#ifdef SPTP_KERNEL_RX_TIMESTAMPS
      std::array<char, 256> ctrl;
      sockaddr_storage ss {};
      iovec iov {buf.data(), buf.size()};
      msghdr msg {};
      msg.msg_name = &ss;
      msg.msg_namelen = sizeof(ss);
      msg.msg_iov = &iov;
      msg.msg_iovlen = 1;
      msg.msg_control = ctrl.data();
      msg.msg_controllen = ctrl.size();

      auto n = recvmsg(sock.native_handle(), &msg, MSG_DONTWAIT);
      if (n <= 0) {
        return 0;
      }

      const auto kernel_rx = cmsg_timestamp(&msg);
      rx = kernel_rx ? stamp_t {*kernel_rx, true} : mono_stamp();
      from = to_endpoint(ss);
      return static_cast<std::size_t>(n);
#elif defined(_WIN32)
      static const auto wsarecvmsg = load_wsarecvmsg(sock.native_handle());
      if (wsarecvmsg) {
        sockaddr_storage ss {};
        WSABUF data {static_cast<ULONG>(buf.size()), reinterpret_cast<CHAR *>(buf.data())};
        alignas(WSACMSGHDR) std::array<char, WSA_CMSG_SPACE(sizeof(UINT64))> ctrl;
        WSAMSG msg {};
        msg.name = reinterpret_cast<LPSOCKADDR>(&ss);
        msg.namelen = sizeof(ss);
        msg.lpBuffers = &data;
        msg.dwBufferCount = 1;
        msg.Control.buf = ctrl.data();
        msg.Control.len = static_cast<ULONG>(ctrl.size());

        DWORD n = 0;
        if (wsarecvmsg(sock.native_handle(), &msg, &n, nullptr, nullptr) == SOCKET_ERROR || n == 0) {
          return 0;
        }

        // The control message is present even when the path provides no timestamp, in which case it is zero.
        std::optional<ns_t> kernel_rx;
        for (auto *c = WSA_CMSG_FIRSTHDR(&msg); c; c = WSA_CMSG_NXTHDR(&msg, c)) {
          if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SO_TIMESTAMP) {
            UINT64 timestamp;
            std::memcpy(&timestamp, WSA_CMSG_DATA(c), sizeof(timestamp));
            kernel_rx = kernel_timestamp_to_mono(timestamp);
            break;
          }
        }
        rx = kernel_rx ? stamp_t {*kernel_rx, false} : mono_stamp();
        from = to_endpoint(ss);
        return n;
      }

      boost::system::error_code ec;
      auto n = sock.receive_from(boost::asio::buffer(buf.data(), buf.size()), from, 0, ec);
      rx = mono_stamp();
      return ec ? 0 : n;
#else
      boost::system::error_code ec;
      auto n = sock.receive_from(boost::asio::buffer(buf.data(), buf.size()), from, 0, ec);
      rx = mono_stamp();
      return ec ? 0 : n;
#endif
    }

#ifdef __linux__
    /**
     * @brief Discard the TX timestamps queued on a socket's error queue.
     */
    void drain_error_queue(int fd) {
      for (;;) {
        std::array<char, 256> payload, ctrl;
        iovec iov {payload.data(), payload.size()};
        msghdr m {};
        m.msg_iov = &iov;
        m.msg_iovlen = 1;
        m.msg_control = ctrl.data();
        m.msg_controllen = ctrl.size();
        if (recvmsg(fd, &m, MSG_ERRQUEUE | MSG_DONTWAIT) < 0) {
          break;
        }
      }
    }
#endif

    /**
     * @brief Send a datagram whose TX timestamp is not needed.
     * @details On Linux a socket with TX timestamping queues a timestamp for every send. Left on the error queue, it
     *          would make the socket report an error event and wake the wait for requests over and over, so it is
     *          waited for and discarded.
     * @param sock Socket to send from.
     * @param data Datagram to send.
     * @param dst Destination.
     * @param timestamping Whether the socket has kernel TX timestamps enabled.
     * @param ec Receives the result of the send.
     */
    void send_without_tx_timestamp(udp::socket &sock, std::span<const std::uint8_t> data, const udp::endpoint &dst, [[maybe_unused]] bool timestamping, boost::system::error_code &ec) {
      sock.send_to(boost::asio::buffer(data.data(), data.size()), dst, 0, ec);
#ifdef __linux__
      if (!ec && timestamping) {
        pollfd p {sock.native_handle(), 0, 0};  // errqueue data is reported as POLLERR
        poll(&p, 1, 100);
        drain_error_queue(sock.native_handle());
      }
#endif
    }

    /**
     * @brief Send a datagram and return its TX timestamp (T1).
     * @param sock Socket to send from.
     * @param data Datagram to send.
     * @param dst Destination.
     * @param kernel_tx Whether the socket has kernel TX timestamps enabled (only used on Windows).
     * @param hooks Receives warnings.
     * @return TX timestamp, or `std::nullopt` if the send failed or, on Linux, the timestamping failed.
     */
    std::optional<stamp_t> send_with_tx_timestamp(udp::socket &sock, std::span<const std::uint8_t> data, const udp::endpoint &dst, [[maybe_unused]] bool kernel_tx, const hooks_t &hooks) {
      boost::system::error_code ec;
#ifdef __linux__
      auto fd = sock.native_handle();

      // Drop stale timestamps from sends we gave up on.
      drain_error_queue(fd);

      sock.send_to(boost::asio::buffer(data.data(), data.size()), dst, 0, ec);
      if (ec) {
        log(hooks, log_level_e::warning, "SPTP: sendto failed: " + ec.message());
        return std::nullopt;
      }

      pollfd p {fd, 0, 0};  // errqueue data is reported as POLLERR
      if (poll(&p, 1, 100) <= 0 || !(p.revents & POLLERR)) {
        log(hooks, log_level_e::warning, "SPTP: no TX timestamp");
        return std::nullopt;
      }

      std::array<char, 256> payload, ctrl;
      iovec iov {payload.data(), payload.size()};
      msghdr m {};
      m.msg_iov = &iov;
      m.msg_iovlen = 1;
      m.msg_control = ctrl.data();
      m.msg_controllen = ctrl.size();
      if (recvmsg(fd, &m, MSG_ERRQUEUE) < 0) {
        log(hooks, log_level_e::warning, "SPTP: unable to read TX timestamp: "s + std::strerror(errno));
        return std::nullopt;
      }
      const auto kernel_tx = cmsg_timestamp(&m);
      if (!kernel_tx) {
        return std::nullopt;
      }
      return stamp_t {*kernel_tx, true};
#elif defined(_WIN32)
      static std::atomic<UINT32> next_id {1};

      // The userspace time is the T1 if the kernel does not provide one.
      const auto fallback = mono_stamp();
      if (!kernel_tx) {
        sock.send_to(boost::asio::buffer(data.data(), data.size()), dst, 0, ec);
        if (ec) {
          log(hooks, log_level_e::warning, "SPTP: sendto failed: " + ec.message());
          return std::nullopt;
        }
        return fallback;
      }

      const UINT32 id = next_id++;
      WSABUF payload {static_cast<ULONG>(data.size()), const_cast<CHAR *>(reinterpret_cast<const CHAR *>(data.data()))};
      alignas(WSACMSGHDR) std::array<char, WSA_CMSG_SPACE(sizeof(UINT32))> ctrl {};
      WSAMSG msg {};
      msg.name = const_cast<LPSOCKADDR>(dst.data());
      msg.namelen = static_cast<INT>(dst.size());
      msg.lpBuffers = &payload;
      msg.dwBufferCount = 1;
      msg.Control.buf = ctrl.data();
      msg.Control.len = static_cast<ULONG>(ctrl.size());

      auto *c = WSA_CMSG_FIRSTHDR(&msg);
      c->cmsg_len = WSA_CMSG_LEN(sizeof(UINT32));
      c->cmsg_level = SOL_SOCKET;
      c->cmsg_type = SO_TIMESTAMP_ID;
      std::memcpy(WSA_CMSG_DATA(c), &id, sizeof(id));

      DWORD sent = 0;
      if (WSASendMsg(sock.native_handle(), &msg, 0, &sent, nullptr, nullptr) == SOCKET_ERROR) {
        log(hooks, log_level_e::warning, "SPTP: sendto failed: " + std::to_string(WSAGetLastError()));
        return std::nullopt;
      }

      // The timestamp is usually ready within microseconds of the send, but the ioctl never blocks. Spin briefly
      // because a sleep takes much longer than that on Windows, then back off in case the adapter is slow.
      const auto spin_until = std::chrono::steady_clock::now() + 2ms;
      auto delay = 1ms;
      for (;;) {
        UINT64 timestamp = 0;
        DWORD bytes = 0;
        if (WSAIoctl(sock.native_handle(), SIO_GET_TX_TIMESTAMP, const_cast<UINT32 *>(&id), sizeof(id), &timestamp, sizeof(timestamp), &bytes, nullptr, nullptr) == 0) {
          const auto mono = kernel_timestamp_to_mono(timestamp);
          return mono ? stamp_t {*mono, false} : fallback;
        }
        if (WSAGetLastError() != WSAEWOULDBLOCK) {
          break;
        }
        if (std::chrono::steady_clock::now() < spin_until) {
          std::this_thread::yield();
        } else if (delay <= 32ms) {
          std::this_thread::sleep_for(delay);
          delay *= 2;
        } else {
          break;
        }
      }

      log(hooks, log_level_e::debug, "SPTP: no TX timestamp, using the system clock");
      return fallback;
#else
      auto t1 = mono_stamp();
      sock.send_to(boost::asio::buffer(data.data(), data.size()), dst, 0, ec);
      if (ec) {
        log(hooks, log_level_e::warning, "SPTP: sendto failed: " + ec.message());
        return std::nullopt;
      }
      return t1;
#endif
    }

    /**
     * @brief Sockets and worker thread of a running server.
     */
    class udp_server_t: public server_t {
    public:
      udp_server_t(std::uint16_t general_port, hooks_t hooks):
          general_port {general_port},
          hooks {std::move(hooks)} {
        std::random_device rd;
        clock_id = static_cast<std::uint64_t>(rd()) << 32 | rd();
      }

      ~udp_server_t() override {
        io.stop();
        if (worker.joinable()) {
          worker.join();
        }
      }

      udp_server_t(const udp_server_t &) = delete;
      udp_server_t &operator=(const udp_server_t &) = delete;

      /**
       * @brief Bind the sockets.
       * @param bind_address Local address to bind.
       * @param event_port Port that receives requests.
       * @return `true` if every socket was bound.
       */
      bool bind(const boost::asio::ip::address &bind_address, std::uint16_t event_port) {
        // Socket 0 of each set owns the well-known port. The event one also receives requests. The others use
        // ephemeral ports so replies can leave from a different source port when a client asks for it.
        for (std::size_t i = 0; i < SENDER_COUNT; i++) {
          auto failure = open_socket(event_socks[i], udp::endpoint {bind_address, i == 0 ? event_port : std::uint16_t {0}}, true, &kernel_timestamps[i]);
          if (failure.empty()) {
            failure = open_socket(general_socks[i], udp::endpoint {bind_address, i == 0 ? general_port : std::uint16_t {0}}, false);
          }
          if (!failure.empty()) {
            log(hooks, log_level_e::error, "SPTP: " + failure + ", clock sync will be disabled");
            return false;
          }
        }

        log(hooks, log_level_e::debug, "SPTP: serving on event port " + std::to_string(event_port) + ", general port " + std::to_string(general_port));
#ifdef _WIN32
        if (!kernel_timestamps[0]) {
          log(hooks, log_level_e::info, "SPTP: kernel timestamps are not available, using the system clock");
        }
#endif
        return true;
      }

      /**
       * @brief Start answering requests on the worker thread.
       */
      void run() {
        arm();
        worker = std::jthread {[this] {
          if (hooks.on_thread_start) {
            hooks.on_thread_start();
          }
          io.run();
        }};
      }

    private:
      /**
       * @brief Wait for the next request on the event socket.
       */
      void arm() {
        event_socks[0].async_wait(udp::socket::wait_read, [this](const boost::system::error_code &ec) {
          on_readable(ec);
        });
      }

      /**
       * @brief Answer all pending requests and wait for more.
       * @param ec Result of the wait.
       */
      void on_readable(const boost::system::error_code &ec) {
        if (ec == boost::asio::error::operation_aborted) {
          return;
        }
        if (ec) {
          log(hooks, log_level_e::error, "SPTP: unable to wait for requests: " + ec.message() + ", clock sync will be disabled");
          return;
        }

        std::array<std::uint8_t, 512> buf;
        udp::endpoint from;
        stamp_t rx;
        while (auto n = receive(event_socks[0], buf, from, rx)) {
          respond(std::span<const std::uint8_t> {buf.data(), n}, from, rx);
        }

        arm();
      }

      /**
       * @brief Answer a received datagram with a Sync and an Announce if it is a valid request.
       * @param packet Received datagram.
       * @param from Sender of the datagram.
       * @param rx RX timestamp of the datagram.
       */
      void respond(std::span<const std::uint8_t> packet, const udp::endpoint &from, const stamp_t &rx) {
        auto req = parse_delay_req(packet);
        if (!req) {
          return;
        }

        // Moonlight clients get the monotonic clock as it is. Standard clients get the PTP timescale: the system clock
        // plus the UTC offset.
        constexpr ns_t utc_offset_ns = UTC_OFFSET_S * NS_PER_SEC;
        const auto timescale = req->moonlight ? timescale_e::monotonic : timescale_e::ptp;
        const auto serve = [&](const stamp_t &stamp) {
          return req->moonlight ? stamp.mono() : stamp.system() + utc_offset_ns;
        };

        // Sync to the address and port the request came from.
        auto sync = build_sync(clock_id, req->sequence, serve(rx));
        auto t1 = send_with_tx_timestamp(event_socks[req->sender], sync, from, kernel_timestamps[req->sender], hooks);
        if (!t1) {
          return;
        }

        // Announce, carrying T1 and CF2: to a Moonlight client on the same path as the Sync, otherwise to the same host
        // on the general port.
        auto announce = build_announce(clock_id, req->sequence, serve(*t1), req->correction, timescale);
        boost::system::error_code ec;
        if (req->moonlight) {
          send_without_tx_timestamp(event_socks[req->sender], announce, from, kernel_timestamps[req->sender], ec);
        } else {
          general_socks[req->sender].send_to(boost::asio::buffer(announce), udp::endpoint {from.address(), general_port}, 0, ec);
        }
        if (ec) {
          log(hooks, log_level_e::warning, "SPTP: sendto announce failed: " + ec.message());
        }
      }

      std::uint16_t general_port;  ///< Port that Announce messages are sent to, for standard clients.
      hooks_t hooks;  ///< Logging and thread setup callbacks.
      std::uint64_t clock_id;  ///< Clock identity of this host, random per run.
      boost::asio::io_context io;  ///< Asio context used by the UDP sockets.
      std::array<udp::socket, SENDER_COUNT> event_socks {udp::socket {io}, udp::socket {io}, udp::socket {io}, udp::socket {io}};  ///< Sockets for DelayReq and Sync.
      std::array<bool, SENDER_COUNT> kernel_timestamps {};  ///< Whether each event socket has kernel timestamps enabled.
      std::array<udp::socket, SENDER_COUNT> general_socks {udp::socket {io}, udp::socket {io}, udp::socket {io}, udp::socket {io}};  ///< Sockets for Announce.
      std::jthread worker;  ///< Worker thread that handles the UDP listener.
    };
  }  // namespace

  std::unique_ptr<server_t> start_server(const boost::asio::ip::address &bind_address, std::uint16_t event_port, std::uint16_t general_port, hooks_t hooks) {
    auto server = std::make_unique<udp_server_t>(general_port, std::move(hooks));
    if (!server->bind(bind_address, event_port)) {
      return nullptr;
    }
    server->run();
    return server;
  }
}  // namespace sptp
