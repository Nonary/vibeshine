/**
 * @file src/platform/windows/hdr_converter.h
 * @brief Per-device SDR to scRGB conversion for Windows capture and PyroWave.
 */
#pragma once

#include "nv_truehdr.h"
#include "rtx_hdr_policy.h"

namespace platf::dxgi {
  // The UI can test local Windows resources without creating a device. The chosen
  // adapter's D3D11 capabilities are checked on the conversion worker at first use.
  bool auto_hdr_supported();

  class hdr_converter_t {
  public:
    // The caller owns the device and serializes frame submission. Keep each provider
    // alive across live switches, including when the other provider is still starting.
    bool prepare(ID3D11Device *device, rtx_hdr::provider_e provider, bool allow_init);
    // Both inputs refer to the same private SDR snapshot. Borrow the existing
    // shader view only for this frame so no capture surface is retained.
    ID3D11Texture2D *convert(ID3D11Texture2D *input, ID3D11ShaderResourceView *view, const truehdr_params_t &params);

  private:
    struct auto_hdr_state_t;
    std::shared_ptr<auto_hdr_state_t> auto_hdr;
    nv_truehdr_t rtx;
    rtx_hdr::provider_e selected {rtx_hdr::provider_e::rtx};
  };
}  // namespace platf::dxgi
