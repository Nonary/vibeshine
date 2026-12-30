/**
 * @file src/platform/linux/input/inputtino_xbox_series.cpp
 * @brief Xbox Series X|S virtual controller implemented over Linux UHID.
 */

#include "inputtino_xbox_series.h"
#include "uhid_device.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cerrno>
#include <cstring>
#include <endian.h>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <optional>
#include <utility>

namespace platf::gamepad {
  namespace {

    /**
     * HID report descriptor of an Xbox Series X|S controller (045E:0B13) on
     * firmware 0x0515, read from a real controller connected over Bluetooth LE.
     * Report 1 is the 16-byte input state, report 3 the 8-byte rumble output.
     */
    constexpr std::array<unsigned char, 283> xbox_series_bt_report_descriptor {
      0x05, 0x01, 0x09, 0x05, 0xa1, 0x01, 0x85, 0x01, 0x09, 0x01, 0xa1, 0x00,
      0x09, 0x30, 0x09, 0x31, 0x15, 0x00, 0x27, 0xff, 0xff, 0x00, 0x00, 0x95,
      0x02, 0x75, 0x10, 0x81, 0x02, 0xc0, 0x09, 0x01, 0xa1, 0x00, 0x09, 0x32,
      0x09, 0x35, 0x15, 0x00, 0x27, 0xff, 0xff, 0x00, 0x00, 0x95, 0x02, 0x75,
      0x10, 0x81, 0x02, 0xc0, 0x05, 0x02, 0x09, 0xc5, 0x15, 0x00, 0x26, 0xff,
      0x03, 0x95, 0x01, 0x75, 0x0a, 0x81, 0x02, 0x15, 0x00, 0x25, 0x00, 0x75,
      0x06, 0x95, 0x01, 0x81, 0x03, 0x05, 0x02, 0x09, 0xc4, 0x15, 0x00, 0x26,
      0xff, 0x03, 0x95, 0x01, 0x75, 0x0a, 0x81, 0x02, 0x15, 0x00, 0x25, 0x00,
      0x75, 0x06, 0x95, 0x01, 0x81, 0x03, 0x05, 0x01, 0x09, 0x39, 0x15, 0x01,
      0x25, 0x08, 0x35, 0x00, 0x46, 0x3b, 0x01, 0x66, 0x14, 0x00, 0x75, 0x04,
      0x95, 0x01, 0x81, 0x42, 0x75, 0x04, 0x95, 0x01, 0x15, 0x00, 0x25, 0x00,
      0x35, 0x00, 0x45, 0x00, 0x65, 0x00, 0x81, 0x03, 0x05, 0x09, 0x19, 0x01,
      0x29, 0x0f, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x0f, 0x81, 0x02,
      0x15, 0x00, 0x25, 0x00, 0x75, 0x01, 0x95, 0x01, 0x81, 0x03, 0x05, 0x0c,
      0x0a, 0xb2, 0x00, 0x15, 0x00, 0x25, 0x01, 0x95, 0x01, 0x75, 0x01, 0x81,
      0x02, 0x15, 0x00, 0x25, 0x00, 0x75, 0x07, 0x95, 0x01, 0x81, 0x03, 0x05,
      0x0f, 0x09, 0x21, 0x85, 0x03, 0xa1, 0x02, 0x09, 0x97, 0x15, 0x00, 0x25,
      0x01, 0x75, 0x04, 0x95, 0x01, 0x91, 0x02, 0x15, 0x00, 0x25, 0x00, 0x75,
      0x04, 0x95, 0x01, 0x91, 0x03, 0x09, 0x70, 0x15, 0x00, 0x25, 0x64, 0x75,
      0x08, 0x95, 0x04, 0x91, 0x02, 0x09, 0x50, 0x66, 0x01, 0x10, 0x55, 0x0e,
      0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08, 0x95, 0x01, 0x91, 0x02, 0x09,
      0xa7, 0x15, 0x00, 0x26, 0xff, 0x00, 0x75, 0x08, 0x95, 0x01, 0x91, 0x02,
      0x65, 0x00, 0x55, 0x00, 0x09, 0x7c, 0x15, 0x00, 0x26, 0xff, 0x00, 0x75,
      0x08, 0x95, 0x01, 0x91, 0x02, 0xc0, 0xc0,
    };

    constexpr std::uint8_t report_input = 0x01;
    constexpr std::uint8_t report_rumble = 0x03;

    // Report 1, byte 14-15: button bits in the descriptor's Button page order.
    constexpr std::uint16_t btn_a = 1 << 0;
    constexpr std::uint16_t btn_b = 1 << 1;
    constexpr std::uint16_t btn_x = 1 << 3;
    constexpr std::uint16_t btn_y = 1 << 4;
    constexpr std::uint16_t btn_lb = 1 << 6;
    constexpr std::uint16_t btn_rb = 1 << 7;
    constexpr std::uint16_t btn_view = 1 << 10;
    constexpr std::uint16_t btn_menu = 1 << 11;
    constexpr std::uint16_t btn_xbox = 1 << 12;
    constexpr std::uint16_t btn_ls = 1 << 13;
    constexpr std::uint16_t btn_rs = 1 << 14;
    // Report 1, byte 16: Consumer page Record, the Share button.
    constexpr std::uint8_t btn_share = 1 << 0;

    // Report 3, byte 1: which actuators the magnitudes apply to.
    constexpr std::uint8_t rumble_enable_weak = 1 << 0;
    constexpr std::uint8_t rumble_enable_strong = 1 << 1;
    constexpr std::uint8_t rumble_enable_right_trigger = 1 << 2;
    constexpr std::uint8_t rumble_enable_left_trigger = 1 << 3;
    constexpr int rumble_magnitude_max = 100;

#pragma pack(push, 1)

    struct input_report_t {
      std::uint8_t report_id;
      std::uint16_t lx;
      std::uint16_t ly;
      std::uint16_t rx;
      std::uint16_t ry;
      std::uint16_t lt;
      std::uint16_t rt;
      std::uint8_t hat;
      std::uint16_t buttons;
      std::uint8_t consumer;
    };

    struct rumble_report_t {
      std::uint8_t report_id;
      std::uint8_t enable;
      std::uint8_t magnitude_left_trigger;
      std::uint8_t magnitude_right_trigger;
      std::uint8_t magnitude_strong;
      std::uint8_t magnitude_weak;
      std::uint8_t duration_10ms;
      std::uint8_t start_delay_10ms;
      std::uint8_t loop_count;
    };

#pragma pack(pop)

    static_assert(sizeof(input_report_t) == 17);
    static_assert(sizeof(rumble_report_t) == 9);

    // Client sticks are signed with Y up; the controller reports unsigned with Y down.
    std::uint16_t stick_x(int value) {
      return htole16(static_cast<std::uint16_t>(std::clamp(value, -32768, 32767) + 32768));
    }

    std::uint16_t stick_y(int value) {
      return htole16(static_cast<std::uint16_t>(32767 - std::clamp(value, -32768, 32767)));
    }

    // Client triggers are 0-255; the controller reports 10 bits.
    std::uint16_t trigger(int value) {
      return htole16(static_cast<std::uint16_t>(std::lround(std::clamp(value, 0, 255) * 1023.0 / 255.0)));
    }

    // Hat switch: 0 is centered, 1-8 run clockwise from up.
    std::uint8_t hat_from_buttons(unsigned int pressed) {
      using J = inputtino::Joypad;
      const bool up = pressed & J::DPAD_UP;
      const bool down = pressed & J::DPAD_DOWN;
      const bool left = pressed & J::DPAD_LEFT;
      const bool right = pressed & J::DPAD_RIGHT;
      if (up && !down) {
        return right && !left ? 2 : left && !right ? 8 : 1;
      }
      if (down && !up) {
        return right && !left ? 4 : left && !right ? 6 : 5;
      }
      if (right && !left) {
        return 3;
      }
      if (left && !right) {
        return 7;
      }
      return 0;
    }

    int scale_magnitude(std::uint8_t magnitude) {
      return static_cast<int>(std::lround(std::min<int>(magnitude, rumble_magnitude_max) * 65535.0 / rumble_magnitude_max));
    }

  }  // namespace

  struct xbox_series_joypad_t::state_t {
    std::unique_ptr<uhid_device_t> device;
    std::string uniq;
    input_report_t report {};
    input_report_t last_sent {};
    bool sent_once {false};
    std::mutex report_mutex;
    std::mutex feedback_mutex;
    std::optional<std::function<void(int, int)>> on_rumble;
    std::optional<std::function<void(int, int)>> on_trigger_rumble;
  };

  namespace {

    int send_report_locked(xbox_series_joypad_t::state_t &state) {
      if (!state.device) {
        return ENODEV;
      }
      if (state.sent_once && std::memcmp(&state.report, &state.last_sent, sizeof(state.report)) == 0) {
        return 0;
      }

      uhid_event event {};
      event.type = UHID_INPUT2;
      event.u.input2.size = sizeof(state.report);
      std::memcpy(event.u.input2.data, &state.report, sizeof(state.report));
      errno = 0;
      if (!state.device->send(event)) {
        return errno ? errno : EIO;
      }
      state.last_sent = state.report;
      state.sent_once = true;
      return 0;
    }

    void process_rumble_report(const std::shared_ptr<xbox_series_joypad_t::state_t> &state, const std::uint8_t *data, std::size_t size) {
      if (size < sizeof(rumble_report_t) || data[0] != report_rumble) {
        return;
      }

      rumble_report_t rumble {};
      std::memcpy(&rumble, data, sizeof(rumble));

      std::optional<std::function<void(int, int)>> on_rumble;
      std::optional<std::function<void(int, int)>> on_trigger_rumble;
      {
        std::lock_guard lock(state->feedback_mutex);
        on_rumble = state->on_rumble;
        on_trigger_rumble = state->on_trigger_rumble;
      }

      // An actuator whose enable bit is clear is off, whatever its magnitude says.
      // Duration and loop count are not modeled: senders on Linux (hid-microsoft,
      // SDL, Steam) end an effect with an explicit report that turns it off.
      if (on_rumble) {
        const auto strong = rumble.enable & rumble_enable_strong ? scale_magnitude(rumble.magnitude_strong) : 0;
        const auto weak = rumble.enable & rumble_enable_weak ? scale_magnitude(rumble.magnitude_weak) : 0;
        (*on_rumble)(strong, weak);
      }
      if (on_trigger_rumble) {
        const auto left = rumble.enable & rumble_enable_left_trigger ? scale_magnitude(rumble.magnitude_left_trigger) : 0;
        const auto right = rumble.enable & rumble_enable_right_trigger ? scale_magnitude(rumble.magnitude_right_trigger) : 0;
        (*on_trigger_rumble)(left, right);
      }
    }

    void handle_uhid_event(const std::shared_ptr<xbox_series_joypad_t::state_t> &state, const uhid_event &event, int fd) {
      switch (event.type) {
        case UHID_OUTPUT:
          process_rumble_report(state, event.u.output.data, event.u.output.size);
          break;
        case UHID_GET_REPORT:
          {
            // The descriptor declares no feature reports.
            uhid_event reply {};
            reply.type = UHID_GET_REPORT_REPLY;
            reply.u.get_report_reply.id = event.u.get_report.id;
            reply.u.get_report_reply.err = EINVAL;
            write_uhid_event(fd, reply);
          }
          break;
        case UHID_SET_REPORT:
          {
            uhid_event reply {};
            reply.type = UHID_SET_REPORT_REPLY;
            reply.u.set_report_reply.id = event.u.set_report.id;
            if (event.u.set_report.rtype == UHID_OUTPUT_REPORT && event.u.set_report.rnum == report_rumble) {
              process_rumble_report(state, event.u.set_report.data, event.u.set_report.size);
            } else {
              reply.u.set_report_reply.err = EINVAL;
            }
            write_uhid_event(fd, reply);
          }
          break;
        default:
          break;
      }
    }

  }  // namespace

  inputtino::Result<xbox_series_joypad_t> xbox_series_joypad_t::create(const inputtino::DeviceDefinition &definition) {
    auto state = std::make_shared<state_t>();
    state->uniq = definition.device_uniq;

    state->report.report_id = report_input;
    state->report.lx = stick_x(0);
    state->report.ly = stick_y(0);
    state->report.rx = stick_x(0);
    state->report.ry = stick_y(0);

    inputtino::DeviceDefinition uhid_definition {
      .name = definition.name,
      .vendor_id = definition.vendor_id,
      .product_id = definition.product_id,
      .version = definition.version,
      .device_phys = definition.device_phys.empty() ? "VIBESHINE_UHID_XBOX_SERIES" : definition.device_phys,
      .device_uniq = state->uniq,
    };
    const std::vector<unsigned char> report_descriptor {
      xbox_series_bt_report_descriptor.begin(),
      xbox_series_bt_report_descriptor.end(),
    };

    // BUS_BLUETOOTH: drivers, SDL and Steam know this report layout only on the
    // Bluetooth transport; over USB the controller speaks GIP, not HID.
    auto device = uhid_device_t::create(
      uhid_definition,
      report_descriptor,
      [state](const uhid_event &event, int fd) {
        handle_uhid_event(state, event, fd);
      },
      BUS_BLUETOOTH
    );
    if (!device) {
      return inputtino::Error(device.getErrorMessage());
    }

    state->device = std::move(*device);
    {
      std::lock_guard lock(state->report_mutex);
      send_report_locked(*state);
    }

    return xbox_series_joypad_t {std::move(state)};
  }

  xbox_series_joypad_t::xbox_series_joypad_t(std::shared_ptr<state_t> state):
      state_(std::move(state)) {
  }

  xbox_series_joypad_t::xbox_series_joypad_t(xbox_series_joypad_t &&other) noexcept:
      state_(std::exchange(other.state_, nullptr)) {
  }

  xbox_series_joypad_t &xbox_series_joypad_t::operator=(xbox_series_joypad_t &&other) noexcept {
    if (this != &other) {
      xbox_series_joypad_t previous {std::move(*this)};
      state_ = std::exchange(other.state_, nullptr);
    }
    return *this;
  }

  xbox_series_joypad_t::~xbox_series_joypad_t() {
    if (!state_) {
      return;
    }
    if (state_->device) {
      state_->device->stop();
      state_->device.reset();
    }
  }

  std::vector<std::string> xbox_series_joypad_t::get_nodes() const {
    std::vector<std::string> nodes;
    if (!state_ || state_->uniq.empty()) {
      return nodes;
    }

    const std::filesystem::path base_path {"/sys/devices/virtual/misc/uhid"};
    std::error_code error;
    if (!std::filesystem::exists(base_path, error)) {
      return nodes;
    }

    for (const auto &uhid_entry : std::filesystem::directory_iterator(base_path, error)) {
      if (error || !uhid_entry.is_directory()) {
        continue;
      }
      const auto input_path = uhid_entry.path() / "input";
      if (!std::filesystem::exists(input_path, error)) {
        continue;
      }
      for (const auto &input_entry : std::filesystem::directory_iterator(input_path, error)) {
        if (error || !input_entry.is_directory()) {
          continue;
        }
        std::ifstream uniq_file(input_entry.path() / "uniq");
        std::string uniq;
        std::getline(uniq_file, uniq);
        if (uniq != state_->uniq) {
          continue;
        }
        for (const auto &node : std::filesystem::directory_iterator(input_entry.path(), error)) {
          const auto filename = node.path().filename().string();
          if (filename.starts_with("event") || filename.starts_with("js")) {
            nodes.emplace_back((std::filesystem::path {"/dev/input"} / filename).string());
          }
        }
      }
    }
    return nodes;
  }

  void xbox_series_joypad_t::set_pressed_buttons(unsigned int pressed) {
    std::uint16_t buttons = 0;
    if (pressed & A) {
      buttons |= btn_a;
    }
    if (pressed & B) {
      buttons |= btn_b;
    }
    if (pressed & X) {
      buttons |= btn_x;
    }
    if (pressed & Y) {
      buttons |= btn_y;
    }
    if (pressed & LEFT_BUTTON) {
      buttons |= btn_lb;
    }
    if (pressed & RIGHT_BUTTON) {
      buttons |= btn_rb;
    }
    if (pressed & BACK) {
      buttons |= btn_view;
    }
    if (pressed & START) {
      buttons |= btn_menu;
    }
    if (pressed & HOME) {
      buttons |= btn_xbox;
    }
    if (pressed & LEFT_STICK) {
      buttons |= btn_ls;
    }
    if (pressed & RIGHT_STICK) {
      buttons |= btn_rs;
    }

    std::lock_guard lock(state_->report_mutex);
    state_->report.buttons = htole16(buttons);
    state_->report.hat = hat_from_buttons(pressed);
    state_->report.consumer = pressed & MISC_FLAG ? btn_share : 0;
  }

  void xbox_series_joypad_t::set_triggers(std::int16_t left, std::int16_t right) {
    std::lock_guard lock(state_->report_mutex);
    state_->report.lt = trigger(left);
    state_->report.rt = trigger(right);
  }

  void xbox_series_joypad_t::set_stick(STICK_POSITION stick_type, short x, short y) {
    std::lock_guard lock(state_->report_mutex);
    if (stick_type == LS) {
      state_->report.lx = stick_x(x);
      state_->report.ly = stick_y(y);
    } else {
      state_->report.rx = stick_x(x);
      state_->report.ry = stick_y(y);
    }
  }

  int xbox_series_joypad_t::flush() {
    std::lock_guard lock(state_->report_mutex);
    return send_report_locked(*state_);
  }

  void xbox_series_joypad_t::set_on_rumble(const std::function<void(int, int)> &callback) {
    std::lock_guard lock(state_->feedback_mutex);
    state_->on_rumble = callback;
  }

  void xbox_series_joypad_t::set_on_trigger_rumble(const std::function<void(int, int)> &callback) {
    std::lock_guard lock(state_->feedback_mutex);
    state_->on_trigger_rumble = callback;
  }

}  // namespace platf::gamepad
