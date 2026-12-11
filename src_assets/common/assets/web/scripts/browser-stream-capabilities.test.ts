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
  sourceSection(component, 'const hostReady =', 'const hdrForcedOn ='),
  sourceSection(component, 'function stopSessionStatusPolling()', 'async function refresh()'),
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
const ready = {
  enabled: true,
  availability: { state: 'ready' },
  codecs: { h264: { supported: true, hdr: false } },
};
const failed = { enabled: true, availability: { state: 'unverified' } };
type Capabilities = typeof pending | typeof ready | typeof failed;

async function fixture(nextCapabilities: () => Promise<Capabilities>) {
  const hostCapabilities = { value: failed as Capabilities };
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
    loading: { value: false },
    isConnected: { value: false },
    connectionPending: { value: false },
    sessionActionPending: { value: false },
    sessionStatus: { value: null },
    defaultLimits: {},
    apiGet: async (path: string) => {
      if (path === '/api/webrtc/capabilities') {
        capabilityRequests += 1;
        return capabilityRequests === 1 ? pending : nextCapabilities();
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
    poll: () => tick?.(),
    stop: () => context.stopSessionStatusPolling(),
    capabilityRequests: () => capabilityRequests,
    statusRequests: () => statusRequests,
  };
}

test('an open Browser Stream retries a pending probe and becomes ready', async () => {
  let reply: Capabilities = pending;
  const view = await fixture(async () => reply);
  assert.equal(view.isReady(), false);
  await view.poll();
  assert.equal(view.isReady(), false);

  reply = ready;
  await view.poll();
  assert.equal(view.isReady(), true);

  await view.poll();
  assert.equal(view.capabilityRequests(), 3);
  assert.equal(view.statusRequests(), 4);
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
