# RTX HDR on Linux

Native Linux builds with CUDA on x86-64 support NVIDIA's pinned VFX TrueHDR
runtime. When RTX HDR is enabled, Vibeshine downloads only the required files
from NVIDIA (about 65 MiB), verifies their pinned hashes, and caches them for
future streams. The Web UI's Integrations page reports setup progress, errors,
and readiness. Python runs during setup, never in the live capture/encode loop.
The Web UI exposes app opt-in and global tuning in both interfaces on Linux NVIDIA hosts.

Enable HDR in the client, select an NVIDIA encoder, and enable RTX HDR for the
application. The capture output stays SDR while the stream advertises
BT.2020/PQ and the selected peak luminance. SDR-only clients, forced SDR and
10-bit SDR do not enable conversion. Linux PyroWave supports RTX HDR on NVIDIA
GPUs. Windows PyroWave uses the existing D3D11/NGX TrueHDR runtime.
Other Linux encoder/capture paths reject a requested RTX HDR session rather
than relabeling unconverted SDR as HDR.

For NVENC, capture must reach the CUDA/GL path (normally KMS on this host). Crop and
cursor composition occur before conversion. The scanout LUT is applied in SDR
before TrueHDR, then removed from the subsequent HDR-to-YUV pass so it cannot
be applied twice. Frame transfers between GL, the SDK and the encoder remain
on the GPU. CUDA contexts, streams and registered resources remain owned until
the effect has drained; live parameter updates reuse the existing effect.

PyroWave composes SDR capture, crop, cursor and the scanout LUT in Vulkan, then
passes GPU buffers to native CUDA TrueHDR and converts its packed BT.2020/PQ
output to the negotiated YUV planes. Explicit GPU ownership transfers and
timeline semaphores order Vulkan and CUDA work without intermediate CPU
waits (CPU fences remain the fallback when external semaphores are unavailable).
Unchanged cursor and LUT textures are reused. Frames outside the selected scope
stay in the HDR stream, using SDR Brightness. The capture/encode GPU must be NVIDIA;
failed conversion ends the stream.

App tuning overrides global values. Contrast and saturation use the UI's
-100..100 scale, mapped to the SDK's 0..200 scale; middle gray and peak use
their existing units. Live edits use the same authenticated, UUID-scoped API
as Windows. Peak changes update the HDR metadata and request an IDR after the
existing slider-settling interval.

The pinned Linux SDK accepts peak values through 2000 but its packed output
saturates around 1000 nits. Above 1000, the adapter runs NVIDIA's native effect
at 1000 with a compensated middle gray, then uses a cached 1024-entry PQ lookup
on the same CUDA stream to restore the selected linear-light peak. At the SDK's
minimum gray of 10, the correction anchors the requested gray and expands the
remaining highlight range instead of brightening the entire image. Settings at
or below 1000 and the SDR fallback bypass this pass. This covers both NVENC
paths and PyroWave; metadata alone cannot correct the pixel values. See the
[peak investigation](rtx-hdr-peak-investigation.md) for measurements and limits.

## Desktop and game detection

In either web interface, edit **Desktop**, enable **RTX HDR**, choose when to
apply it, and save before launching Desktop with HDR enabled on the client.

- **Detected games only** (default) uses KDE Plasma's KWin to check whether a
  game started during this Desktop session has focus on the streamed display.
  You can launch the game yourself, including through Steam, Proton or Lutris.
  Switching away from the game pauses conversion. Games already running when
  Desktop launched do not qualify.
- **Always** converts the entire streamed display, including the desktop,
  launchers and other apps. It does not require a foreground-window check.

Detection uses the focused process's launch time, game environment markers and
loaded libraries. It can miss games without recognizable markers. Fullscreen
alone is not enough. A match enables conversion for the whole captured frame,
not just the game window. Use **Always** for unrecognized games or desktops
without KWin.

Individually launched applications still match by Steam identity, Lutris
catalog ownership or the configured command's executable. Custom launchers
whose foreground executable differs from the configured command cannot be
identified by this matcher; prefer a Steam/Lutris catalog entry or the game's
executable. The bounded read-only observer never activates or unminimizes
windows and never runs on an encode thread.

When a required match is absent, unknown or stale, or conversion is disabled
live, Vibeshine uses neutral SDR-to-PQ with the SDR Brightness setting. The
HDR pipeline stays active so conversion can resume without restarting the
stream. Linux has no NVIDIA App profile source; Vibeshine's saved
app/client/global settings are authoritative.

## Runtime and validation

The downloaded runtime and its license files are stored in service-owned state,
under `/var/lib/vibeshine/truehdr-runtime` for the machine host. Missing libraries, failed SDK startup or
conversion errors terminate the affected initialization/stream with an error.
Installing the updated host and helper is necessary before testing the new
foreground operation. Restarting the host interrupts active streams.

`linux_truehdr_gpu` and `linux_truehdr_private_context_gpu` exercise actual
GL/CUDA conversion against the direct native SDK with identical input and
settings (with an independent CPU peak correction above 1000), measured highlight
and gray luminance, live tuning, fallback, invalid updates and teardown under both
primary and private CUDA contexts. `pyrowave_linux_truehdr_gpu` encodes and
decodes both chroma modes and ranges,
compares the converted color against an independent native SDK invocation,
and exercises LUT/cursor composition, live peak changes and SDR fallback.
Browser coverage checks Linux visibility,
non-NVIDIA exclusion, live updates and persistence in both interfaces. These
checks do not establish Windows pixel parity or client/display behavior; the
reference capture procedure remains in `tools/linux_truehdr/README.md`.

A manual `benchmark_pyrowave_linux` target measures the complete synchronous
encode call at 3840x2160 HDR 4:4:4 with a linear GBM DMA-BUF, including any
linear CPU-upload fallback, GPU waits, readback and packetization:

```sh
build/tests/benchmark_pyrowave_linux /dev/dri/renderD128 build/truehdr-runtime 240
```

Use `-` instead of the runtime path for neutral SDR-to-PQ. Record concurrent
GPU load and interleave baseline/candidate runs. These are wall timings for a
synthetic frame, not native inference latency or proof of gameplay/client
120 Hz cadence. The final packet payload checksum helps detect output changes.
