/**
 * @file src/platform/windows/hdr_converter.cpp
 * @brief Stream-side Auto HDR. Uses the local Windows color transform without
 *        requiring the game's swap chain to qualify for Auto HDR on an indirect display.
 */
#include "hdr_converter.h"

#include "src/logging.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <bcrypt.h>
#include <cstdint>
#include <cstring>
#include <d3d11_3.h>
#include <memory>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <wrl/client.h>

namespace platf::dxgi {
  namespace {
    using Microsoft::WRL::ComPtr;
    using Bytes = std::span<const BYTE>;

    void require(bool ok, const char *why) {
      if (!ok) {
        throw std::runtime_error(why);
      }
    }

    void check(HRESULT hr, const char *why) {
      require(SUCCEEDED(hr), why);
    }

    std::vector<BYTE> read_image() {
      wchar_t system[MAX_PATH];
      const auto n = GetSystemDirectoryW(system, MAX_PATH);
      require(n && n < MAX_PATH, "system directory unavailable");
      std::wstring path = std::wstring(system, n) + L"\\dxgi.dll";
      HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
      require(h != INVALID_HANDLE_VALUE, "cannot read DXGI");

      struct Cleanup {
        HANDLE file;

        ~Cleanup() {
          CloseHandle(file);
        }
      } closer {h};

      LARGE_INTEGER len {};
      require(GetFileSizeEx(h, &len) && len.QuadPart > 0 && len.QuadPart <= 32 * 1024 * 1024, "bad file size");
      std::vector<BYTE> bytes(static_cast<size_t>(len.QuadPart));
      DWORD count = 0;
      require(ReadFile(h, bytes.data(), static_cast<DWORD>(bytes.size()), &count, nullptr) && count == bytes.size(), "incomplete read");
      return bytes;
    }

    struct asset_reader_t {
      BCRYPT_ALG_HANDLE sha {};
      Bytes file;

      explicit asset_reader_t(Bytes data):
          file(data) {
        require(BCryptOpenAlgorithmProvider(&sha, BCRYPT_SHA256_ALGORITHM, nullptr, 0) >= 0, "SHA256 unavailable");
      }

      ~asset_reader_t() {
        BCryptCloseAlgorithmProvider(sha, 0);
      }

      asset_reader_t(const asset_reader_t &) = delete;

      // Private Windows data, identical across the x64 22621, 26100 and 28000 samples.
      // Never execute code from this file or submit unrecognized bytecode to D3D.
      // Match the exact shader or parameter block, independent of PE layout or Windows version.
      std::vector<BYTE> find(size_t len, const char (&digest)[65], bool params = false) const {
        constexpr BYTE dxbc[] = {'D', 'X', 'B', 'C'};
        // Two coefficients in register 6 identify candidate parameter blocks before hashing.
        constexpr BYTE anchor[] = {0xf3, 0xcb, 0xf0, 0x3e, 0xef, 0x73, 0xec, 0x3e};
        const Bytes marker = params ? Bytes(anchor) : Bytes(dxbc);
        const size_t skip = params ? 96 : 0;
        if (file.size() >= len) {
          for (size_t i = 0; i <= file.size() - len; ++i) {
            if (std::memcmp(file.data() + i + skip, marker.data(), marker.size())) {
              continue;
            }
            if (!params) {
              uint32_t size;
              std::memcpy(&size, file.data() + i + 24, 4);
              if (size != len) {
                continue;
              }
            }
            BYTE hash[32];
            require(BCryptHash(sha, nullptr, 0, const_cast<BYTE *>(file.data() + i), static_cast<ULONG>(len), hash, 32) >= 0, "SHA256 failed");
            constexpr char digits[] = "0123456789abcdef";
            size_t j = 0;
            while (j < 32 && digits[hash[j] >> 4] == digest[2 * j] && digits[hash[j] & 15] == digest[2 * j + 1]) {
              ++j;
            }
            if (j == 32) {
              return {file.data() + i, file.data() + i + len};
            }
          }
        }
        throw std::runtime_error("unrecognized Auto HDR data in DXGI");
      }
    };

    struct shader_data_t {
      std::vector<BYTE> defaults;
      std::vector<BYTE> volume_vs;
      std::vector<BYTE> volume_ps;
      std::vector<BYTE> quad_vs;
      std::vector<BYTE> lookup_ps;
    };

    const std::optional<shader_data_t> &windows_transform() {
      // Share the validated data across clients, without retaining the full image.
      static const auto data = []() -> std::optional<shader_data_t> {
        try {
          const auto image = read_image();
          asset_reader_t assets(image);
          // CHDRConverterDx11 generates the LUT with an instanced draw, then
          // CHDRConverter applies it with the full-frame shader pair.
          return shader_data_t {
            assets.find(416, "8d2db11f65d6e40bad2b9491f4261802d5bc482056f77cab792a9222a7bbed23", true),
            assets.find(848, "8bde23bf4053bec916b8b4bec851a4d12013ba2ad8f374f749ee7a3694146739"),
            assets.find(6396, "a3949b23cb4b32cb2dfebb7db306317b17aef63721bf936a6182afdb35b56b13"),
            assets.find(688, "9b308968c6040bf34c446d1462010b8d76c8af39305b762519aa26e314cc7ee0"),
            assets.find(848, "1b41795f890abbf3ea47aaf6721f09b4479178547136b4a277ae206e00a5a4d9"),
          };
        } catch (const std::exception &e) {
          BOOST_LOG(debug) << "Auto HDR data unavailable: " << e.what();
          return std::nullopt;
        }
      }();
      return data;
    }

    struct auto_hdr_gpu_t {
      static constexpr auto fp16 = DXGI_FORMAT_R16G16B16A16_FLOAT;
      static constexpr UINT binds = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
      ComPtr<ID3D11Device> dev;
      ComPtr<ID3D11DeviceContext> recorder;
      ComPtr<ID3D11VertexShader> volume_vs, quad_vs;
      ComPtr<ID3D11PixelShader> volume_ps, lookup_ps;
      ComPtr<ID3D11RenderTargetView> volume_rt, target;
      ComPtr<ID3D11ShaderResourceView> volume_view;
      ComPtr<ID3D11SamplerState> point, linear;
      ComPtr<ID3D11RasterizerState> raster;
      ComPtr<ID3D11Buffer> constants;
      ComPtr<ID3D11Texture2D> output;
      std::array<float, 26 * 4> params {};
      UINT width = 0, height = 0;
      int last_peak = 0;

      explicit auto_hdr_gpu_t(ID3D11Device *d):
          dev(d) {
        require(d && !(d->GetCreationFlags() & D3D11_CREATE_DEVICE_SINGLETHREADED), "need multithread-capable D3D11 device");
        D3D11_FEATURE_DATA_D3D11_OPTIONS3 opts {};
        check(d->CheckFeatureSupport(D3D11_FEATURE_D3D11_OPTIONS3, &opts, sizeof opts), "D3D11 options3 unavailable");
        require(opts.VPAndRTArrayIndexFromAnyShaderFeedingRasterizer, "need vertex render target array index");
        const auto &assets = windows_transform();
        require(assets.has_value(), "no compatible Windows color transform");
        std::memcpy(params.data(), assets->defaults.data(), sizeof(params));
        check(d->CreateVertexShader(assets->volume_vs.data(), assets->volume_vs.size(), nullptr, &volume_vs), "volume VS");
        check(d->CreatePixelShader(assets->volume_ps.data(), assets->volume_ps.size(), nullptr, &volume_ps), "volume PS");
        check(d->CreateVertexShader(assets->quad_vs.data(), assets->quad_vs.size(), nullptr, &quad_vs), "quad VS");
        check(d->CreatePixelShader(assets->lookup_ps.data(), assets->lookup_ps.size(), nullptr, &lookup_ps), "lookup PS");
        check(d->CreateDeferredContext(0, &recorder), "deferred context");
        D3D11_TEXTURE3D_DESC td {32, 32, 32, 1, fp16, D3D11_USAGE_DEFAULT, binds, 0, 0};
        ComPtr<ID3D11Texture3D> volume;
        check(d->CreateTexture3D(&td, nullptr, &volume), "volume");
        check(d->CreateRenderTargetView(volume.Get(), nullptr, &volume_rt), "volume RTV");
        check(d->CreateShaderResourceView(volume.Get(), nullptr, &volume_view), "volume SRV");
        D3D11_SAMPLER_DESC sd {};
        sd.AddressU = sd.AddressV = sd.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        sd.MaxAnisotropy = 1;
        sd.ComparisonFunc = D3D11_COMPARISON_NEVER;
        sd.Filter = D3D11_FILTER_MIN_MAG_MIP_POINT;
        check(d->CreateSamplerState(&sd, &point), "input sampler");
        sd.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR;
        check(d->CreateSamplerState(&sd, &linear), "volume sampler");
        D3D11_RASTERIZER_DESC rd {};
        rd.FillMode = D3D11_FILL_SOLID;
        rd.CullMode = D3D11_CULL_NONE;
        rd.DepthClipEnable = TRUE;
        check(d->CreateRasterizerState(&rd, &raster), "rasterizer");
      }

      void pass(UINT w, UINT h, ID3D11RenderTargetView *rt, ID3D11VertexShader *vs, ID3D11PixelShader *ps) {
        const D3D11_VIEWPORT viewport {0, 0, float(w), float(h), 0, 1};
        recorder->RSSetViewports(1, &viewport);
        recorder->OMSetRenderTargets(1, &rt, nullptr);
        recorder->VSSetShader(vs, nullptr, 0);
        recorder->PSSetShader(ps, nullptr, 0);
      }

      ID3D11Texture2D *convert(ID3D11Texture2D *input, ID3D11ShaderResourceView *source, int peak) {
        if (!input || !source) {
          return nullptr;
        }
        D3D11_TEXTURE2D_DESC desc;
        input->GetDesc(&desc);
        if (desc.ArraySize != 1 || desc.SampleDesc.Count != 1 || desc.MipLevels != 1 || !(desc.BindFlags & D3D11_BIND_SHADER_RESOURCE) || (desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM && desc.Format != DXGI_FORMAT_R8G8B8A8_UNORM && desc.Format != DXGI_FORMAT_R10G10B10A2_UNORM)) {
          return nullptr;
        }
        ComPtr<ID3D11Device> owner;
        input->GetDevice(&owner);
        if (owner.Get() != dev.Get()) {
          return nullptr;
        }
        if (width != desc.Width || height != desc.Height) {
          D3D11_TEXTURE2D_DESC td {desc.Width, desc.Height, 1, 1, fp16, {1, 0}, D3D11_USAGE_DEFAULT, binds, 0, 0};
          ComPtr<ID3D11Texture2D> next;
          ComPtr<ID3D11RenderTargetView> rt;
          check(dev->CreateTexture2D(&td, nullptr, &next), "output");
          check(dev->CreateRenderTargetView(next.Get(), nullptr, &rt), "output view");
          target = std::move(rt);
          output = std::move(next);
          width = desc.Width;
          height = desc.Height;
        }
        peak = std::clamp(peak, 400, 1000);
        if (last_peak != peak) {
          // Default sRGB UNORM input, full strength, 200 nit paper white, linear scRGB output.
          params[24 * 4 + 2] = float(peak);
          D3D11_BUFFER_DESC bd {sizeof(params), D3D11_USAGE_IMMUTABLE, D3D11_BIND_CONSTANT_BUFFER, 0, 0, 0};
          D3D11_SUBRESOURCE_DATA init {params.data(), 0, 0};
          ComPtr<ID3D11Buffer> fresh;
          check(dev->CreateBuffer(&bd, &init, &fresh), "color parameters");
          constants = std::move(fresh);
        }
        recorder->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
        recorder->RSSetState(raster.Get());
        recorder->PSSetConstantBuffers(0, 1, constants.GetAddressOf());
        if (last_peak != peak) {
          pass(32, 32, volume_rt.Get(), volume_vs.Get(), volume_ps.Get());
          recorder->DrawInstanced(4, 32, 0, 0);
        }
        pass(width, height, target.Get(), quad_vs.Get(), lookup_ps.Get());
        ID3D11ShaderResourceView *views[] {source, volume_view.Get()};
        ID3D11SamplerState *samplers[] {point.Get(), linear.Get()};
        recorder->PSSetShaderResources(0, 2, views);
        recorder->PSSetSamplers(0, 2, samplers);
        recorder->Draw(4, 0);
        ComPtr<ID3D11CommandList> commands;
        if (FAILED(recorder->FinishCommandList(FALSE, &commands))) {
          last_peak = 0;
          return nullptr;
        }
        ComPtr<ID3D11DeviceContext> immediate;
        dev->GetImmediateContext(&immediate);
        // The encoder may have already bound its own shaders, views and viewports.
        immediate->ExecuteCommandList(commands.Get(), TRUE);
        last_peak = peak;
        return output.Get();  // Borrowed by the host until resize or teardown.
      }
    };
  }  // namespace

  bool auto_hdr_supported() {
    return windows_transform().has_value();
  }

  struct hdr_converter_t::auto_hdr_state_t {
    std::atomic<bool> completed {false};
    std::unique_ptr<auto_hdr_gpu_t> gpu;
  };

  bool hdr_converter_t::prepare(ID3D11Device *device, rtx_hdr::provider_e provider, bool allow_init) {
    selected = provider;
    if (selected == rtx_hdr::provider_e::rtx) {
      return rtx.available() || (allow_init && rtx.init(device));
    }
    if (auto_hdr) {
      return auto_hdr->completed.load(std::memory_order_acquire) && auto_hdr->gpu;
    }
    if (!allow_init || !device) {
      return false;
    }

    // No NGX lock or NVIDIA runtime dependency. Neither file I/O nor shader creation
    // can stall the capture thread. A late completion owns only the device and state.
    auto_hdr = std::make_shared<auto_hdr_state_t>();
    std::thread {[state = auto_hdr, owned = ComPtr<ID3D11Device>(device)]() {
      try {
        state->gpu = std::make_unique<auto_hdr_gpu_t>(owned.Get());
        BOOST_LOG(info) << "Auto HDR: Windows color transform ready.";
      } catch (const std::exception &e) {
        BOOST_LOG(warning) << "Auto HDR unavailable (" << e.what() << "). Using neutral SDR to PQ.";
      }
      state->completed.store(true, std::memory_order_release);
    }}.detach();
    return false;
  }

  ID3D11Texture2D *hdr_converter_t::convert(ID3D11Texture2D *input, ID3D11ShaderResourceView *view, const truehdr_params_t &params) {
    if (selected == rtx_hdr::provider_e::rtx) {
      return rtx.convert(input, params);
    }
    if (!auto_hdr || !auto_hdr->completed.load(std::memory_order_acquire) || !auto_hdr->gpu) {
      return nullptr;
    }
    try {
      return auto_hdr->gpu->convert(input, view, params.peak_brightness);
    } catch (const std::exception &e) {
      BOOST_LOG(warning) << "Auto HDR conversion failed (" << e.what() << "). Using neutral SDR to PQ.";
      auto_hdr->gpu.reset();
      return nullptr;
    }
  }
}  // namespace platf::dxgi
