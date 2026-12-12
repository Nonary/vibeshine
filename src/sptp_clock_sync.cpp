/**
 * @file src/sptp_clock_sync.cpp
 * @brief Simple Precision Time Protocol is responsible for client<->host clock sync, RTT and E2E latency stats.
 */
// standard includes
#include <atomic>
#include <utility>

// lib includes
#include <boost/asio/ip/address.hpp>

// local includes
#include "config.h"
#include "logging.h"
#include "network.h"
#include "sptp_server.h"
#include "sptp_clock_sync.h"

using namespace std::literals;

namespace sptp {
  namespace {
    std::atomic<std::uint16_t> serving_event_port {0};  ///< Event port while serving, 0 otherwise.

    /**
     * @brief Shutdown guard that stops the responder and withdraws the advertised port.
     */
    class deinit_t: public platf::deinit_t {
    public:
      deinit_t(std::unique_ptr<server_t> server, std::uint16_t event_port):
          server {std::move(server)} {
        serving_event_port = event_port;
      }

      ~deinit_t() override {
        serving_event_port = 0;
        server.reset();
      }

    private:
      std::unique_ptr<server_t> server;  ///< Running responder.
    };

    void log(log_level_e level, const std::string &message) {
      switch (level) {
        case log_level_e::debug:
          BOOST_LOG(debug) << message;
          break;
        case log_level_e::info:
          BOOST_LOG(info) << message;
          break;
        case log_level_e::warning:
          BOOST_LOG(warning) << message;
          break;
        case log_level_e::error:
          BOOST_LOG(error) << message;
          break;
      }
    }
  }  // namespace

  std::unique_ptr<platf::deinit_t> start() {
    const auto ports = ports_for_base(config::sunshine.port);
    if (!ports) {
      BOOST_LOG(warning) << "SPTP: base port "sv << config::sunshine.port << " puts the clock sync ports outside 1024-65535, clock sync will be disabled"sv;
      return nullptr;
    }

    const auto address_family = net::af_from_enum_string(config::sunshine.address_family);
    const auto bind_addr_str = net::get_bind_address(address_family);
    boost::system::error_code ec;
    const auto bind_addr = boost::asio::ip::make_address(bind_addr_str, ec);
    if (ec) {
      BOOST_LOG(error) << "SPTP: invalid bind address: "sv << bind_addr_str << " - "sv << ec.message() << ", clock sync will be disabled"sv;
      return nullptr;
    }

    hooks_t hooks;
    hooks.on_thread_start = [] {
      platf::set_thread_name("SPTP");
    };
    hooks.log = log;

    auto server = start_server(bind_addr, ports->event, ports->general, std::move(hooks));
    if (!server) {
      return nullptr;
    }
    return std::make_unique<deinit_t>(std::move(server), ports->event);
  }

  std::optional<std::uint16_t> advertised_event_port() {
    const auto port = serving_event_port.load();
    if (port == 0) {
      return std::nullopt;
    }
    return port;
  }
}  // namespace sptp
