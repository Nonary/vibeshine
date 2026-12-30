/**
 * @file src/platform/linux/input/uhid_device.h
 * @brief Minimal owner of a Linux UHID device shared by the UHID virtual controllers.
 */
#pragma once

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <functional>
#include <inputtino/input.hpp>
#include <inputtino/result.hpp>
#include <linux/input.h>
#include <linux/uhid.h>
#include <memory>
#include <poll.h>
#include <string>
#include <string_view>
#include <thread>
#include <unistd.h>
#include <utility>
#include <vector>

namespace platf::gamepad {

  /**
   * @brief Write one UHID event, retrying when interrupted by a signal.
   * @return True when the whole event was written.
   */
  inline bool write_uhid_event(int fd, const uhid_event &event) {
    ssize_t written;
    do {
      written = write(fd, &event, sizeof(event));
    } while (written < 0 && errno == EINTR);
    return written == static_cast<ssize_t>(sizeof(event));
  }

  /**
   * @brief A UHID device with a reader thread that hands kernel requests to a callback.
   */
  class uhid_device_t {
  public:
    using event_callback_t = std::function<void(const uhid_event &, int)>;

    /**
     * @brief Create the device.
     * @param definition Name, ids, phys and uniq of the device.
     * @param report_descriptor HID report descriptor bytes.
     * @param callback Called on the reader thread for each event the kernel sends.
     * @param bus Bus type the device reports, such as BUS_USB or BUS_BLUETOOTH.
     */
    static inputtino::Result<std::unique_ptr<uhid_device_t>> create(
      const inputtino::DeviceDefinition &definition,
      const std::vector<unsigned char> &report_descriptor,
      const event_callback_t &callback,
      std::uint16_t bus = BUS_USB
    ) {
      if (report_descriptor.size() > HID_MAX_DESCRIPTOR_SIZE) {
        return inputtino::Error("HID report descriptor is too large");
      }

      const auto fd = open("/dev/uhid", O_RDWR | O_CLOEXEC);
      if (fd < 0) {
        return inputtino::Error(std::strerror(errno));
      }

      uhid_event event {};
      event.type = UHID_CREATE2;
      event.u.create2.bus = bus;
      event.u.create2.vendor = definition.vendor_id;
      event.u.create2.product = definition.product_id;
      event.u.create2.version = definition.version;
      event.u.create2.country = 0;
      event.u.create2.rd_size = static_cast<std::uint16_t>(report_descriptor.size());
      std::ranges::copy(report_descriptor, event.u.create2.rd_data);

      const auto copy_text = [](std::string_view text, unsigned char *target, std::size_t capacity) {
        const auto length = std::min(text.size(), capacity - 1);
        std::memcpy(target, text.data(), length);
        target[length] = '\0';
      };
      copy_text(definition.name, event.u.create2.name, sizeof(event.u.create2.name));
      copy_text(definition.device_phys, event.u.create2.phys, sizeof(event.u.create2.phys));
      copy_text(definition.device_uniq, event.u.create2.uniq, sizeof(event.u.create2.uniq));

      if (!write_uhid_event(fd, event)) {
        const std::string error = std::strerror(errno);
        close(fd);
        return inputtino::Error(error);
      }

      auto device = std::unique_ptr<uhid_device_t>(new uhid_device_t(fd, callback));
      device->thread_ = std::thread([raw = device.get()] {
        raw->event_loop();
      });
      return device;
    }

    uhid_device_t(const uhid_device_t &) = delete;
    uhid_device_t &operator=(const uhid_device_t &) = delete;

    ~uhid_device_t() {
      stop();
      if (fd_ >= 0) {
        uhid_event event {};
        event.type = UHID_DESTROY;
        write_uhid_event(fd_, event);
        close(fd_);
      }
    }

    bool send(const uhid_event &event) const {
      return write_uhid_event(fd_, event);
    }

    void stop() {
      stop_ = true;
      if (thread_.joinable()) {
        thread_.join();
      }
    }

  private:
    uhid_device_t(int fd, event_callback_t callback):
        fd_(fd),
        callback_(std::move(callback)) {
    }

    void event_loop() {
      pollfd descriptor {.fd = fd_, .events = POLLIN, .revents = 0};
      while (!stop_.load(std::memory_order_relaxed)) {
        const auto result = poll(&descriptor, 1, 250);
        if (result < 0) {
          if (errno == EINTR) {
            continue;
          }
          break;
        }
        if (result == 0) {
          continue;
        }
        if (descriptor.revents & (POLLERR | POLLHUP | POLLNVAL)) {
          break;
        }
        if (descriptor.revents & POLLIN) {
          uhid_event event {};
          ssize_t bytes_read;
          do {
            bytes_read = read(fd_, &event, sizeof(event));
          } while (bytes_read < 0 && errno == EINTR);
          if (bytes_read != static_cast<ssize_t>(sizeof(event))) {
            break;
          }
          callback_(event, fd_);
        }
      }
    }

    int fd_ {-1};
    event_callback_t callback_;
    std::atomic_bool stop_ {false};
    std::thread thread_;
  };

}  // namespace platf::gamepad
