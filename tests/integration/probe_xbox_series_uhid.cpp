// Manual live-device test. Creates only its own temporary UHID Xbox Series controller.
//
// Checks that the kernel sees a Bluetooth 045E:0B13 HID device, that one flush
// produces one input report with the expected bytes for A, Share, Xbox, the
// d-pad, both triggers and the left stick, and that a rumble output report
// written to the hidraw node reaches the rumble and trigger rumble callbacks.
#include "src/platform/linux/input/inputtino_xbox_series.h"

#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <linux/hidraw.h>
#include <linux/input.h>
#include <poll.h>
#include <stdexcept>
#include <string>
#include <sys/ioctl.h>
#include <thread>
#include <unistd.h>

using namespace std::chrono_literals;
namespace fs = std::filesystem;

static void require(bool ok, const std::string &message) {
  if (!ok) {
    throw std::runtime_error(message);
  }
}

struct fd_t {
  int value = -1;

  ~fd_t() {
    if (value >= 0) {
      close(value);
    }
  }
};

static int find_device(const std::string &identity) {
  for (int attempt = 0; attempt < 100; ++attempt) {
    for (const auto &entry : fs::directory_iterator("/sys/class/hidraw")) {
      std::ifstream file(entry.path() / "device/uevent");
      std::string line;
      while (std::getline(file, line)) {
        if (line == "HID_UNIQ=" + identity) {
          int fd = open((fs::path("/dev") / entry.path().filename()).c_str(), O_RDWR | O_NONBLOCK | O_CLOEXEC);
          if (fd >= 0) {
            return fd;
          }
        }
      }
    }
    std::this_thread::sleep_for(50ms);
  }
  throw std::runtime_error("temporary controller hidraw node unavailable");
}

static std::string bound_driver(const std::string &identity) {
  for (const auto &entry : fs::directory_iterator("/sys/class/hidraw")) {
    std::ifstream file(entry.path() / "device/uevent");
    std::string line;
    std::string driver = "(none)";
    bool match = false;
    while (std::getline(file, line)) {
      if (line == "HID_UNIQ=" + identity) {
        match = true;
      } else if (line.rfind("DRIVER=", 0) == 0) {
        driver = line.substr(7);
      }
    }
    if (match) {
      return driver;
    }
  }
  return "(unknown)";
}

static std::array<unsigned char, 64> read_report(int fd, int &size) {
  std::array<unsigned char, 64> report {};
  const auto deadline = std::chrono::steady_clock::now() + 2s;
  while (std::chrono::steady_clock::now() < deadline) {
    pollfd event {fd, POLLIN, 0};
    if (poll(&event, 1, 100) <= 0) {
      continue;
    }
    size = static_cast<int>(read(fd, report.data(), report.size()));
    if (size > 0 && report[0] == 0x01) {
      return report;
    }
  }
  throw std::runtime_error("no input report");
}

int main() {
  try {
    char address[18];
    std::snprintf(address, sizeof(address), "02:78:0b:%02x:%02x:%02x", (getpid() >> 16) & 255, (getpid() >> 8) & 255, getpid() & 255);
    auto result = platf::gamepad::xbox_series_joypad_t::create({
      .name = "Vibeshine Xbox Series probe",
      .vendor_id = 0x045E,
      .product_id = 0x0B13,
      .version = 0x0515,
      .device_uniq = address,
    });
    require(bool(result), std::string("Xbox Series creation failed: ") + (result ? "" : result.getErrorMessage()));
    auto &pad = *result;

    std::atomic_int strong {-1}, weak {-1}, left_trigger {-1}, right_trigger {-1};
    pad.set_on_rumble([&](int low, int high) {
      strong = low;
      weak = high;
    });
    pad.set_on_trigger_rumble([&](int left, int right) {
      left_trigger = left;
      right_trigger = right;
    });

    // udev may load a specialised HID driver (hid-microsoft) for these ids and
    // the kernel then rebinds the device, replacing its hidraw node: let that
    // settle before opening the node the probe keeps.
    std::this_thread::sleep_for(1s);
    fd_t fd {find_device(address)};
    hidraw_devinfo info {};
    require(ioctl(fd.value, HIDIOCGRAWINFO, &info) == 0, "hidraw info read failed");
    require(info.bustype == BUS_BLUETOOTH, "controller is not Bluetooth");
    {
      char ids[160];
      std::snprintf(ids, sizeof(ids), "hidraw bus 0x%04x vendor 0x%04x product 0x%04x driver %s",
                    static_cast<unsigned>(info.bustype), static_cast<unsigned short>(info.vendor),
                    static_cast<unsigned short>(info.product), bound_driver(address).c_str());
      std::fprintf(stderr, "%s\n", ids);
      require(static_cast<unsigned short>(info.vendor) == 0x045E && static_cast<unsigned short>(info.product) == 0x0B13,
              std::string("controller ids differ: ") + ids);
    }

    // The neutral report sent at creation predates this hidraw open, so
    // hidraw never queues it: the first report read is the one below.
    int size = 0;

    using J = inputtino::Joypad;
    pad.set_pressed_buttons(J::A | J::MISC_FLAG | J::HOME | J::DPAD_UP | J::DPAD_RIGHT);
    pad.set_triggers(255, 0);
    pad.set_stick(J::LS, 32767, 32767);  // right and up
    {
      const int error = pad.flush();
      require(error == 0, std::string("input report write failed: ") + std::strerror(error));
    }

    std::array<unsigned char, 64> report {};
    try {
      report = read_report(fd.value, size);
    } catch (const std::runtime_error &) {
      // Diagnose: keep changing the right stick and count what hidraw sees.
      int written = 0, failed = 0, last_error = 0, seen = 0, other = 0;
      for (int step = 0; step < 20; ++step) {
        pad.set_stick(J::RS, static_cast<short>(step * 1000), 0);
        if (const int error = pad.flush(); error == 0) {
          ++written;
        } else {
          ++failed;
          last_error = error;
        }
        pollfd event {fd.value, POLLIN, 0};
        if (poll(&event, 1, 100) > 0) {
          std::array<unsigned char, 64> data {};
          const auto got = read(fd.value, data.data(), data.size());
          const int read_error = errno;
          if (got > 0 && data[0] == 0x01) {
            ++seen;
          } else {
            ++other;
            if (other <= 2) {
              std::fprintf(stderr, "hidraw revents 0x%x read %zd bytes (%s)\n", static_cast<unsigned>(event.revents), got,
                           got < 0 ? std::strerror(read_error) : "data");
            }
          }
        }
      }
      {
        char link[256] {};
        const auto opened = fs::path("/proc/self/fd") / std::to_string(fd.value);
        const auto length = readlink(opened.c_str(), link, sizeof(link) - 1);
        std::fprintf(stderr, "probe holds %s\n", length > 0 ? link : "(unknown)");
        for (const auto &entry : fs::directory_iterator("/sys/class/hidraw")) {
          std::ifstream file(entry.path() / "device/uevent");
          std::string line, driver = "(none)", id;
          bool match = false;
          while (std::getline(file, line)) {
            if (line == "HID_UNIQ=" + std::string(address)) match = true;
            if (line.rfind("DRIVER=", 0) == 0) driver = line.substr(7);
          }
          if (match) {
            std::fprintf(stderr, "now present: %s -> %s driver %s\n", entry.path().filename().c_str(),
                         fs::read_symlink(entry.path() / "device").filename().c_str(), driver.c_str());
          }
        }
      }
      std::fprintf(stderr, "diagnose: %d writes ok, %d failed (last: %s), %d reports seen, %d other reads\n",
                   written, failed, last_error ? std::strerror(last_error) : "-", seen, other);
      throw;
    }
    require(size == 17, "input report is not 17 bytes");
    const auto u16 = [&](int offset) {
      return report[offset] | (report[offset + 1] << 8);
    };
    require(u16(1) == 65535, "left stick X not at the right edge");
    require(u16(3) == 0, "left stick Y not at the top (Y must grow downward)");
    require(u16(9) == 1023 && u16(11) == 0, "triggers not scaled to 10 bits");
    require(report[13] == 2, "d-pad up+right is not hat 2");
    require(u16(14) == ((1 << 0) | (1 << 12)), "A and Xbox bits wrong");
    require(report[16] == 0x01, "Share bit not set");

    // Rumble: enable all four actuators with distinct magnitudes.
    const std::array<unsigned char, 9> rumble {0x03, 0x0f, 25, 50, 100, 75, 0xff, 0x00, 0xeb};
    require(write(fd.value, rumble.data(), rumble.size()) == static_cast<ssize_t>(rumble.size()), "rumble write failed");
    const auto deadline = std::chrono::steady_clock::now() + 2s;
    while (std::chrono::steady_clock::now() < deadline && right_trigger < 0) {
      std::this_thread::sleep_for(10ms);
    }
    require(strong == 65535 && weak == 49151, "main motors not forwarded");
    require(left_trigger == 16384 && right_trigger == 32768, "trigger motors not forwarded");

    pad.set_pressed_buttons(0);
    pad.flush();
    std::printf("Xbox Series live Bluetooth ids, input report (sticks, triggers, hat, A, Xbox, Share) and rumble: PASS\n");
  } catch (const std::exception &error) {
    std::fprintf(stderr, "%s\n", error.what());
    return 1;
  }
}
