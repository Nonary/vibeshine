"""Compile production pacing/admission call sites with deterministic sessions.

No sockets, encoder, mail bus or platform backend is started. --source-ref
rebuilds the same behavioral tests from a pinned Git base as a negative control.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('root', type=Path)
parser.add_argument('compiler')
parser.add_argument('--source-ref')
parser.add_argument('--output-dir', type=Path)
parser.add_argument('--generate-only', action='store_true')
args = parser.parse_args()
root = args.root.resolve()


def read(name):
    if args.source_ref:
        return subprocess.check_output(['git', '-C', str(root), 'show', f'{args.source_ref}:{name}'], text=True)
    return (root / name).read_text()


source = read('src/stream.cpp')


def section(begin, end, offset=0):
    first = source.index(begin, offset)
    return source[first:source.index(end, first)]


updated = 'static bool pacing_admits_locked(' in source
fractional = 'video_pacing_delay_ns(' in read('src/stream_protocol.h')
session_limits = '  bitrate_update_t set_bitrate_for_sessions(' in source
abr_start = '  bitrate_update_t set_bitrate_for_sessions(' if session_limits else '  int set_bitrate_for_sessions('
helpers = section('  static video_pacing_reservation_t pacing_reservation_for_config(', abr_start) if updated else ''
abr = section(abr_start, '\n  static const char *state_name')
start_at = source.index('    int start(session_t &session,')
monitor_snapshot = ('      auto monitor = session.config.monitor;' if '      auto monitor = session.config.monitor;' in source
                    else '      const auto &monitor = session.config.monitor;')
bitrate_init = section(monitor_snapshot, '      // PyroWave keeps its own pacing;', start_at)
publish = section('      // Insert this session into the session list', '\n      auto addr =', start_at)
if updated:
    assert 'constexpr int START_PACING_REJECTED = -2;' in read('src/stream.h')
    pacer = section('        const auto pacing_ceiling =', '        if (pyrowave_session) {')
    clamp = '' if fractional else section('          // An adaptive pace may be slower', '          const std::pair pacing_source')
else:
    pacer = section('        size_t pacing_bps;', '        if (pyrowave_session) {')
    clamp = ''
batch_end = ('        const auto frame_pacing_delay =' if fractional
             else '        // Don\'t ignore the last ratecontrol group')
batches = section('        size_t max_batch_size_bytes =', batch_end)
frame_delay = section(batch_end, '        // Don\'t ignore the last ratecontrol group') if fractional else '''
    const auto frame_pacing_delay = [&](std::uint64_t packets_sent) {
      return std::chrono::nanoseconds(1'000'000 * packets_sent / ratecontrol_packets_in_1ms);
    };'''
if fractional:
    assert source.count('frame_pacing_delay(ratecontrol_frame_packets_sent)') >= 3
    assert 'if (!wait_for_video_pacing(due,' in source
    assert 'throw video_send_failed_t {true, unsigned(blockIndex), 0};' in source
pacing_at = source.index('              // Do pacing within the frame.')
condition = section('              if (', ') {', pacing_at).strip()[len('if ('):]
pacing_fixtures = {}
if fractional:
    for key, begin, end in (
        ('FRAME_CLOCK', '        auto ratecontrol_frame_start =', '        // RTP uses'),
        ('PACE_WAIT', '              // Do pacing within the frame.', '              size_t current_batch_size ='),
        ('PACE_SEND', '              const auto send_start =', '              burst_fallback_batches +='),
        ('PACE_ACCOUNT', '              ratecontrol_group_packets_sent +=', '              if (!send_result.sent)'),
    ):
        pacing_fixtures[key] = (section(begin, end, pacing_at if key != 'FRAME_CLOCK' else 0)
                                .replace('[] { return std::chrono::steady_clock::now(); }', '[&] { return fake_timer.poll(due); }')
                                .replace('std::chrono::steady_clock::now()', 'fake_now'))
    # Keep the sender's callbacks and accounting, replacing only socket I/O
    # and the descriptor construction that requires a live session.
    pacing_fixtures['PACE_SEND'] = re.sub(
        r'auto send_info = platf::send_info_t \{.*?\n +\};',
        'auto send_info = DatagramInfo {};', pacing_fixtures['PACE_SEND'], flags=re.S,
    ).replace('platf::send_batch(batch_info)', 'send_batch(batch_info)').replace(
        'platf::send(send_info)', 'send_datagram(send_info, y)')
    retry = read('src/platform/windows/udp_send_retry.h')
    pacing_fixtures['UDP_SEND_RETRY'] = retry[retry.index('namespace platf::udp_send_retry {'):]
    pacing_fixtures['RETRY_TIME'] = ('result.successful_retry_start'
                                     if 'successful_retry_start' in retry else 'std::nullopt')
fec_count = section('      auto payload_size = payload.size();', '\n      // If we need to store a zero-padded data shard', source.index('static fec_t encode('))
splitter = section('        // The max number of data shards per block', '\n      }\n\n      // Pace standard video')
http = read('src/nvhttp.cpp')
http_start = ('    const int requested_kbps = host_max_kbps > 0'
              if '    const int requested_kbps = host_max_kbps > 0' in http
              else '    constexpr int absolute_max_bitrate_kbps = ')
http_at = http.index(http_start)
http_handler = http[http_at:http.index('\n  }', http_at)]
http_handler = http_handler.replace('config::video.max_bitrate', 'host_max_kbps')
video = read('src/video.cpp')
if '    const int initial_wire_kbps =' in video:
    pyro_limits_at = video.index('    const int initial_wire_kbps =')
    pyro_limits_end = video.index(';', video.index('    const int maximum_wire_kbps =', pyro_limits_at)) + 1
else:
    pyro_limits_at = video.index('    const int maximum_wire_kbps =')
    pyro_limits_end = video.index(';', video.index('    const int audio_control_reserve_kbps =', pyro_limits_at)) + 1
pyro_update_at = video.index('      if (latest_bitrate) {', video.index('  bool encode_run_pyrowave('))
pyro_update_end = video.index('      if (idr_events->peek())', pyro_update_at)
rtsp = read('src/rtsp.cpp')
rtsp_at = rtsp.index('          stream_session = stream::session::alloc(config, *launch_session);')
rtsp_mapping = rtsp[rtsp.index('\n', rtsp_at) + 1:rtsp.index('        } catch (const std::exception &e)', rtsp_at)]
if updated:
    assert 'startup_failed, startup_status, startup_error' in rtsp
    assert 'startup_status, startup_status == 400 ? "BAD REQUEST"' in rtsp
    cleanup_at = rtsp.index('        if (failed_before_control_registration) server->retire_failed_monitor_start_locked')
    config_unlock_at = rtsp.index('        _hot_apply_gate.unlock();', cleanup_at)
    lifecycle_unlock_at = rtsp.index('        lifecycle_lock.unlock();', config_unlock_at)
    assert lifecycle_unlock_at < rtsp.index('        server->post(', cleanup_at)
runtime_header = read('src/stream_broadcast_runtime.h')
runtime_types = runtime_header[runtime_header.index('  struct session_control_t'):]
runtime_impl = read('src/stream_broadcast_runtime.cpp')
runtime_impl_start = '  bitrate_update_t set_bitrate(' if session_limits else '  int set_bitrate('
runtime_impl = runtime_impl[runtime_impl.index(runtime_impl_start):]
controls = section('  static broadcast_runtime::controls_t<broadcast_ctx_t> broadcast_controls {', '\n  void request_idr_for_all_sessions(')
controls = 'namespace stream::broadcast_runtime {\n' + runtime_types + '\nnamespace stream::broadcast_runtime {\n' + runtime_impl + '\n' + controls
if session_limits:
    runtime_result = runtime_header[runtime_header.index('namespace stream {'):runtime_header.index('namespace stream::broadcast_runtime {')]
    default_limit = re.search(r'constexpr int DEFAULT_BITRATE_LIMIT_KBPS = \d+;', runtime_header)
    if default_limit:
        controls = controls.replace('namespace stream::broadcast_runtime {',
                                    'namespace stream::broadcast_runtime {\n  ' + default_limit.group(), 1)
    controls = runtime_result + 'using stream::bitrate_update_t;\n' + controls
controls = controls.replace('safe::', 'fixture_safe::')
ratecontrol = section('        const auto ratecontrol_pace =', '\n\n        // Send less')
template = (Path(__file__).with_suffix('.cpp.in')).read_text()
program = template
for key, text in {'CONTROLS': controls, 'RATECONTROL': ratecontrol, 'HELPERS': helpers, 'ABR': abr, 'BITRATE_INIT': bitrate_init, 'PUBLISH': publish,
                  'UPDATE_COUNT': '.sessions_updated' if session_limits else '', 'PACER': pacer, 'CLAMP': clamp,
                  'BATCHES': batches, 'FRAME_DELAY': frame_delay, 'CONDITION': condition, 'FEC_COUNT': fec_count, 'SPLITTER': splitter,
                  'UPDATED': '1' if updated else '0',
                  'FRACTIONAL': '1' if fractional else '0', **pacing_fixtures,
                  'RATE_HELPERS': ('using stream::video_pacing_batch_packets; using stream::video_pacing_delay_ns;' if fractional else 'using stream::video_pacing_packets_per_ms;'),
                  'HTTP_HANDLER': http_handler, 'RTSP_MAPPING': rtsp_mapping,
                  'PYRO_LIMITS': video[pyro_limits_at:pyro_limits_end], 'PYRO_UPDATE': video[pyro_update_at:pyro_update_end]}.items():
    program = program.replace('@' + key + '@', text)

# Real layout contracts used by the sender; the fixture's plain byte structs
# provide only these sizes, while arithmetic/call sites come from production.
assert re.search(r'sizeof\(video_short_frame_header_t\)\s*==\s*8', source)
assert 'sizeof(video_packet_raw_t) - MAX_RTP_HEADER_SIZE == pyrowave::protocol::SHARD_OVERHEAD_BYTES' in source
assert 'std::uint8_t iv[12];' in source and 'std::uint8_t tag[16];' in source

with tempfile.TemporaryDirectory(prefix='video-pacing-') as temporary:
    output = args.output_dir or Path(temporary)
    output.mkdir(parents=True, exist_ok=True)
    cpp = output / 'video_pacing_integration.cpp'
    cpp.write_text(program)
    (output / 'stream_protocol.h').write_text(read('src/stream_protocol.h'))
    protocol = output / 'stream_protocol.cpp'
    protocol.write_text(read('src/stream_protocol.cpp'))
    if args.generate_only:
        if not args.output_dir:
            parser.error('--generate-only requires --output-dir')
        raise SystemExit(0)
    exe = output / 'video_pacing_integration'
    # CXXFLAGS allows a permitted cached compiler's include locations without
    # embedding host-specific toolchain paths in the test itself.
    import shlex
    common = shlex.split(os.environ.get('CXXFLAGS', ''))
    compile_command = [args.compiler, '-std=c++23', '-O0', '-g0', '-pthread'] + common + [
        '-I', str(output), '-I', str(root / 'src'), str(cpp), str(protocol),
        str(root / 'src/pyrowave_policy.cpp'), '-lgtest_main', '-lgtest', '-o', str(exe)]
    # Preserve nice 15 when the test runner already has that priority.
    priority = max(0, 15 - os.getpriority(os.PRIO_PROCESS, 0)) if hasattr(os, 'getpriority') else 0
    prefix = ['nice', '-n', str(priority)] if os.name == 'posix' else []
    subprocess.run(prefix + compile_command, check=True)
    result = subprocess.run(prefix + [str(exe), '--gtest_output=json:' + str(output / 'results.json')])
    (output / 'recipe.json').write_text(json.dumps({'source_ref': args.source_ref, 'updated': updated,
        'compile_command': prefix + compile_command, 'run_command': prefix + [str(exe)],
        'runner_nice': os.getpriority(os.PRIO_PROCESS, 0) if hasattr(os, 'getpriority') else None,
        'exit_code': result.returncode}, indent=2) + '\n')
    raise SystemExit(result.returncode)
