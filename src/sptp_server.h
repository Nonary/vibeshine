/**
 * @file src/sptp_server.h
 * @brief UDP responder for Simple Precision Time Protocol (SPTP) requests.
 * @details This server has no Sunshine runtime dependencies: the bind address, ports, logging and thread setup are
 *          passed in by the caller so the sockets can be tested on loopback.
 */
#pragma once

// standard includes
#include <cstdint>
#include <functional>
#include <memory>
#include <string>

// lib includes
#include <boost/asio/ip/address.hpp>

namespace sptp {
  /**
   * @brief Severity of a message reported by the server.
   */
  enum class log_level_e {
    debug,  ///< Diagnostic detail.
    info,  ///< Normal operation.
    warning,  ///< A single request could not be answered.
    error,  ///< The server could not start or stopped serving.
  };

  /**
   * @brief Callbacks the server uses to reach the host process.
   */
  struct hooks_t {
    std::function<void()> on_thread_start;  ///< Runs first on the worker thread, for example to name it.
    std::function<void(log_level_e, const std::string &)> log;  ///< Receives log messages.
  };

  /**
   * @brief Running SPTP server. Destroying it stops serving and joins the worker thread.
   */
  class server_t {
  public:
    virtual ~server_t() = default;
  };

  /**
   * @brief Bind the sockets and start answering requests.
   * @param bind_address Local address to bind. An IPv6 address also serves IPv4 clients.
   * @param event_port UDP port that receives DelayReq and sends Sync.
   * @param general_port UDP port that sends Announce.
   * @param hooks Callbacks for logging and thread setup.
   * @return The running server, or an empty pointer if the ports could not be bound.
   */
  [[nodiscard]] std::unique_ptr<server_t> start_server(const boost::asio::ip::address &bind_address, std::uint16_t event_port, std::uint16_t general_port, hooks_t hooks = {});
}  // namespace sptp
