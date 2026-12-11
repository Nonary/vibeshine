import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

function sourceSection(path: string, start: string, end: string): string {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8');
  const first = source.indexOf(start);
  const last = source.indexOf(end, first);
  assert.ok(first >= 0 && last > first, `Missing source section in ${path}`);
  return source.slice(first, last);
}

const component = '../views/BrowserStreamView.vue';
const source = [
  sourceSection(component, 'let sessionStatusTimer:', 'let videoBufferOverloadedSince:'),
  sourceSection(component, 'const hostReady =', 'const inputReady ='),
  sourceSection(component, 'function codecLabel(', 'const pacingOptions ='),
  sourceSection(component, 'function baseCodecAvailable(', 'async function refresh()'),
  sourceSection(component, 'async function connect(', 'function requestTerminate()'),
  sourceSection(
    '../services/webrtc.ts',
    'export async function fetchWebRtcHostCapabilities()',
    'function describeApiError(',
  ).replace('export ', ''),
].join('\n');
const code = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022 },
}).outputText;

const pending = { enabled: true, availability: { state: 'unverified', probe_pending: true } };
const deferred = {
  ...pending,
  availability: { ...pending.availability, probe_deferred: true },
  hdr_policy_allows: true,
};
const ready = {
  enabled: true,
  availability: { state: 'ready' },
  codecs: { h264: { supported: true, hdr: false } },
};
const failed = { enabled: true, availability: { state: 'unverified' } };
const disabled = { enabled: false, availability: { state: 'disabled' } };
type Capabilities = typeof deferred | typeof pending | typeof ready | typeof failed | typeof disabled;

async function fixture(
  nextCapabilities: () => Promise<Capabilities>,
  initialCapabilities: Capabilities = pending,
) {
  const hostCapabilities = { value: failed as Capabilities };
  const form = {
    encoding: 'h264',
    hdr: false,
    width: 1920,
    height: 1080,
    fps: 60,
    bitrateKbps: 20_000,
    muteHostAudio: true,
    videoPacingMode: 'balanced',
    videoPacingSlackMs: 2,
    videoMaxFrameAgeFrames: 1,
  };
  const selectedAppId = { value: undefined as number | undefined };
  const hasRunningSession = { value: false };
  const starts: { encoding: string; hdr: boolean }[] = [];
  let tick: (() => Promise<void>) | undefined;
  let capabilityRequests = 0;
  let statusRequests = 0;
  const context = vm.createContext({
    hostCapabilities,
    computed: (get: () => boolean) => ({
      get value() {
        return get();
      },
    }),
    t: (key: string) => key,
    form,
    selectedAppId,
    hasRunningSession,
    resumeAvailable: { value: false },
    loading: { value: false },
    connectionState: { value: 'idle' },
    isConnecting: { value: false },
    sessionActionPending: { value: false },
    sessionStatus: { value: null },
    sessionActionError: { value: '' },
    streamError: { value: '' },
    playbackBlocked: { value: false },
    browserStats: { value: {} },
    browserCapabilities: {
      value: {
        h264: { supported: true, hdr: false },
        hevc: { supported: true, hdr: true },
        av1: { supported: false, hdr: false },
      },
    },
    defaultLimits: {
      min_dimension: 64,
      max_dimension: 4096,
      min_fps: 1,
      max_fps: 240,
      min_bitrate_kbps: 0,
      max_bitrate_kbps: 500_000,
    },
    maxAllowedFramesForFps: () => 6,
    requestAutoFullscreen: () => {},
    applyGamepadFeedback: () => {},
    attachRemoteStream: () => {},
    handleVideoPlayoutDelay: () => {},
    browserSession: {
      connect: async (
        config: { encoding: string; hdr: boolean },
        callbacks: { onConnectionState: (state: string) => void },
      ) => {
        starts.push({ encoding: config.encoding, hdr: config.hdr });
        callbacks.onConnectionState('connected');
      },
    },
    apiGet: async (path: string) => {
      if (path === '/api/webrtc/capabilities') {
        capabilityRequests += 1;
        return capabilityRequests === 1 ? initialCapabilities : nextCapabilities();
      }
      assert.equal(path, '/api/session/status');
      statusRequests += 1;
      return { status: true };
    },
    window: {
      setInterval: (callback: () => Promise<void>, delay: number) => {
        assert.equal(delay, 5000);
        tick = callback;
        return 1;
      },
      clearInterval: (timer: number) => {
        assert.equal(timer, 1);
        tick = undefined;
      },
    },
  });
  vm.runInContext(code, context);
  hostCapabilities.value = await context.fetchWebRtcHostCapabilities();
  context.startSessionStatusPolling();
  return {
    isReady: () => vm.runInContext('hostReady.value', context),
    startDisabled: () => vm.runInContext('startDisabled.value', context),
    start: () => context.requestPrimaryAction(),
    selectReplacement: () => {
      selectedAppId.value = 1;
      hasRunningSession.value = true;
    },
    form,
    starts,
    poll: () => tick?.(),
    stop: () => context.stopSessionStatusPolling(),
    capabilityRequests: () => capabilityRequests,
    statusRequests: () => statusRequests,
  };
}

test('an open Browser Stream retries a pending probe and becomes ready', async () => {
  let reply: Capabilities = deferred;
  const view = await fixture(async () => reply, deferred);
  assert.equal(view.isReady(), false);
  await view.poll();
  assert.equal(view.isReady(), false);

  reply = ready;
  await view.poll();
  assert.equal(view.isReady(), true);
  assert.equal(view.startDisabled(), false);

  await view.poll();
  assert.equal(view.capabilityRequests(), 3);
  assert.equal(view.statusRequests(), 4);
});

test('an explicit Start forwards HEVC HDR before the boot probe is retried', async () => {
  const view = await fixture(async () => deferred, deferred);
  view.form.encoding = 'hevc';
  view.form.hdr = true;

  assert.equal(view.isReady(), false);
  assert.deepEqual(view.starts, []);
  assert.equal(view.startDisabled(), false);
  await view.start();
  assert.deepEqual(view.starts, [{ encoding: 'hevc', hdr: true }]);
  assert.equal(view.capabilityRequests(), 1);
});

test('busy, failed and disabled hosts still block Start', async () => {
  for (const availability of [pending, failed, disabled]) {
    const view = await fixture(async () => availability, availability);
    assert.equal(view.startDisabled(), true);
    await view.start();
    assert.deepEqual(view.starts, []);
  }
});

test('boot deferral still checks browser codecs, HDR policy and input limits', async () => {
  const view = await fixture(async () => deferred, deferred);

  view.form.encoding = 'av1';
  assert.equal(view.startDisabled(), true);
  view.form.encoding = 'h264';
  view.form.hdr = true;
  assert.equal(view.startDisabled(), true);
  view.form.hdr = false;
  view.form.width = 1919;
  assert.equal(view.startDisabled(), true);
  view.form.width = 1920;
  assert.equal(view.startDisabled(), false);

  const forcedHdr = { ...deferred, hdr_policy: 'force_on' };
  const forcedView = await fixture(async () => forcedHdr, forcedHdr);
  assert.equal(forcedView.startDisabled(), true);
  forcedView.form.encoding = 'hevc';
  assert.equal(forcedView.startDisabled(), false);
});

test('a deferred probe blocks termination of a running app to start another', async () => {
  const view = await fixture(async () => deferred, deferred);
  view.selectReplacement();
  assert.equal(view.startDisabled(), true);
  await view.start();
  assert.deepEqual(view.starts, []);
});

test('an unsuccessful completed probe ends capability retries', async () => {
  const view = await fixture(async () => failed);
  await view.poll();
  await view.poll();
  assert.equal(view.isReady(), false);
  assert.equal(view.capabilityRequests(), 2);
});

test('a slow capability request cannot overlap a retry or update a stopped poll', async () => {
  let complete!: (value: Capabilities) => void;
  const reply = new Promise<Capabilities>((resolve) => {
    complete = resolve;
  });
  const view = await fixture(() => reply);
  const inFlight = view.poll();
  await view.poll();
  assert.equal(view.capabilityRequests(), 2);

  view.stop();
  complete(ready);
  await inFlight;
  assert.equal(view.isReady(), false);
});
