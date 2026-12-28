#pragma once

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>
#include <windows.h>
#include <dxgi1_6.h>

#include "src/input_geometry_snapshot.h"

namespace platf::dxgi {
  // Owns output enumeration, event subscriptions, and versioned input geometry.
  // The monitor never modifies a capture D3D/DXGI object.
  class display_output_monitor_t {
  public:
    display_output_monitor_t(LUID adapter, DXGI_OUTPUT_DESC output, bool hdr_valid, bool hdr,
                             int offset_x, int offset_y, int env_width, int env_height,
                             bool preserve_capture_for_input_geometry, bool confirm_wgc_target_changes = false);
    ~display_output_monitor_t();
    bool reinit_requested() const {
      return notifications_->reinit.load(std::memory_order_acquire);
    }
    bool target_mismatch_pending() const {
      return target_mismatch_state() & 1;
    }
    std::uint64_t target_mismatch_state() const {
      return notifications_->target_mismatch_state.load(std::memory_order_acquire);
    }
    bool target_mismatch_during_snapshot(std::uint64_t state_at_snapshot) const {
      const auto current = target_mismatch_state();
      return (state_at_snapshot & 3) || (current & 3) || current != state_at_snapshot;
    }
    std::uint64_t diagnostic_id() const { return diagnostic_id_; }
    std::optional<input_geometry_snapshot_t> input_geometry_snapshot() const;
    void invalidate_input_geometry();
    void terminate_input_geometry();

  private:
    void run(std::stop_token stop);
    const LUID adapter_;
    const DXGI_OUTPUT_DESC output_;
    const bool hdr_valid_, hdr_;
    const int offset_x_, offset_y_, env_width_, env_height_;
    const bool preserve_capture_for_input_geometry_;
    const bool confirm_wgc_target_changes_;
    const std::uint64_t diagnostic_id_;
    input_geometry_snapshot_store_t geometry_snapshot_;
    struct notifications_t {
      std::atomic_bool dirty {true};
      std::atomic_bool reinit {false};
      // Bit 0 tracks a pending DXGI mismatch; bit 1 tracks an unverified
      // readable WinRT conflict. Higher bits preserve intervening transitions.
      std::atomic_uint64_t target_mismatch_state {0};
      std::mutex mutex;
      std::condition_variable_any cv;
    };
    std::shared_ptr<notifications_t> notifications_ = std::make_shared<notifications_t>();
    std::jthread worker_;

    bool publish_input_geometry(const int offset_x, const int offset_y, const int desktop_width, const int desktop_height);
  };
}
