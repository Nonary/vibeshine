/**
 * @file src/platform/linux/input/inputtino_xbox_series.h
 * @brief Xbox Series X|S virtual controller implemented over Linux UHID.
 *
 * The device presents itself the way a real Xbox Series controller does over
 * Bluetooth (045E:0B13, firmware 5.x HID descriptor), so the kernel, SDL and
 * Steam handle it as that controller, including its Share button.
 */
#pragma once

#include <cstdint>
#include <functional>
#include <inputtino/input.hpp>
#include <inputtino/result.hpp>
#include <memory>
#include <string>
#include <vector>

namespace platf::gamepad {

  class xbox_series_joypad_t final: public inputtino::Joypad {
  public:
    struct state_t;

    static inputtino::Result<xbox_series_joypad_t> create(
      const inputtino::DeviceDefinition &device = {
        .name = "Xbox Wireless Controller",
        .vendor_id = 0x045E,
        .product_id = 0x0B13,
        .version = 0x0515,
      }
    );

    xbox_series_joypad_t(xbox_series_joypad_t &&other) noexcept;
    xbox_series_joypad_t &operator=(xbox_series_joypad_t &&other) noexcept;
    xbox_series_joypad_t(const xbox_series_joypad_t &) = delete;
    xbox_series_joypad_t &operator=(const xbox_series_joypad_t &) = delete;
    ~xbox_series_joypad_t() override;

    std::vector<std::string> get_nodes() const override;

    void set_pressed_buttons(unsigned int pressed) override;
    void set_triggers(std::int16_t left, std::int16_t right) override;
    void set_stick(STICK_POSITION stick_type, short x, short y) override;

    /**
     * @brief Send the current state to the kernel if it changed since the last report.
     * @details The setters only update the report, so one client update produces one
     *          HID report instead of one per setter.
     * @return 0 when sent or unchanged, otherwise the errno of the failed write.
     */
    int flush();

    /**
     * @brief Called with the main motors, each 0-65535: low frequency (left, strong) and high frequency (right, weak).
     */
    void set_on_rumble(const std::function<void(int low_frequency, int high_frequency)> &callback);

    /**
     * @brief Called with the impulse trigger motors, each 0-65535.
     */
    void set_on_trigger_rumble(const std::function<void(int left, int right)> &callback);

  private:
    explicit xbox_series_joypad_t(std::shared_ptr<state_t> state);

    std::shared_ptr<state_t> state_;
  };

}  // namespace platf::gamepad
