import { test, expect, type Page } from '@playwright/test';

const uuid = '22222222-2222-4222-8222-222222222222';
const name = 'Linux HDR game';

async function mockHost(
  page: Page,
  platform = 'linux',
  nvidia = true,
  trueHdrSupported = platform === 'linux' && nvidia,
  autoHdrSupported = true,
  overrides: Record<string, unknown> = { rtx_hdr: true, rtx_hdr_peak_brightness: 1000 },
  cmd = '/usr/bin/game',
) {
  let app = {
    uuid,
    name,
    cmd,
    'config-overrides': overrides,
  };
  const live: Array<Record<string, any>> = [];
  const saved: Array<Record<string, any>> = [];
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (!path.startsWith('/api/')) {
      await route.continue();
      return;
    }
    let body: unknown = { status: true };
    if (path === '/api/auth/status')
      body = { authenticated: true, login_required: false, credentials_configured: true };
    else if (path === '/api/csrf-token') body = { csrf_token: 'test-token' };
    else if (path === '/api/configLocale') body = { locale: 'en' };
    else if (path === '/api/metadata')
      body = {
        platform,
        has_nvidia_gpu: nvidia,
        auto_hdr_supported: autoHdrSupported,
        rtx_hdr_supported: trueHdrSupported,
        version: '2.0.2',
      };
    else if (path === '/api/config')
      body = { capture: 'kms', encoder: 'nvenc', rtx_hdr_peak_brightness: 1000 };
    else if (path === '/api/apps/rtx_hdr/live') {
      live.push(route.request().postDataJSON());
      body = { status: true, applied: true };
    } else if (path === '/api/apps' && route.request().method() === 'POST') {
      app = route.request().postDataJSON();
      saved.push(app);
    } else if (path === '/api/apps') body = { apps: [app] };
    else if (path.endsWith('/games') || path === '/api/display-devices') body = [];
    else if (path === '/api/auth/sessions') body = { sessions: [] };
    else if (path === '/api/playnite/status' || path === '/api/steam/status')
      body = { installed: false, enabled: false, active: false };
    await route.fulfill({ json: body });
  });
  return { live, saved };
}

async function open(page: Page, ui: 'classic' | 'v2') {
  if (ui === 'v2') await page.goto(`/v2/library/${uuid}`);
  else {
    await page.goto('http://127.0.0.1:5174/applications');
    await page.getByRole('button', { name, exact: false }).click();
  }
}

for (const ui of ['classic', 'v2'] as const) {
  for (const platform of ['linux', 'windows'] as const) {
    test(`${ui} ${platform} Desktop RTX HDR defaults to detected games, previews both scopes and saves`, async ({ page }) => {
      const { live, saved } = await mockHost(page, platform, true, true, true, {}, '');
      await open(page, ui);
      const games = page.getByRole('radio', { name: 'Detected games only' });
      const always = page.getByRole('radio', { name: 'Always', exact: true });
      await expect(games).toHaveCount(0);
      if (platform === 'windows') await page.getByRole('radio', { name: 'RTX HDR', exact: true }).check();
      else if (ui === 'v2') await page.getByText('Enable for this app', { exact: true }).click();
      else await page.getByRole('heading', { name: 'RTX HDR', exact: true })
        .locator('xpath=ancestor::section[1]').getByRole('switch').first().click();
      await expect(games).toBeChecked();
      const expected = (all: boolean) => ({
        rtx_hdr: true, rtx_hdr_desktop_always: all,
        ...(platform === 'windows' ? { hdr_provider: 'rtx_hdr' } : {}),
      });
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual(expected(false));
      await page.getByText('Always', { exact: true }).click();
      await expect(always).toBeChecked();
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual(expected(true));
      if (platform === 'windows') {
        await expect(page.getByText(/Requires KDE Plasma/)).toHaveCount(0);
        await page.getByRole('radio', { name: 'Auto HDR', exact: true }).check();
        await expect(always).toHaveCount(0);
        await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual({ rtx_hdr: true, hdr_provider: 'auto_hdr' });
        await page.getByRole('radio', { name: 'RTX HDR', exact: true }).check();
        await expect(always).toBeChecked();
        await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual(expected(true));
      }
      await page.getByRole('button', { name: ui === 'v2' ? 'Save application' : /Save$/, exact: true })
        .last().click();
      await expect.poll(() => saved.at(-1)?.['config-overrides']).toEqual(expected(true));
      await page.reload();
      await open(page, ui);
      await expect(always).toBeChecked();
      await page.getByText('Detected games only', { exact: true }).click();
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual(expected(false));
      page.on('dialog', (dialog) => dialog.accept());
      await page.getByRole('button', { name: 'Cancel', exact: true }).last().click();
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual(expected(true));
    });
  }

  test(`${ui} exposes Linux NVIDIA RTX HDR, sends live tuning and persists it`, async ({
    page,
  }) => {
    const { live, saved } = await mockHost(page);
    await open(page, ui);
    const section =
      ui === 'v2'
        ? page.locator('section[aria-labelledby="rtx-hdr-heading"]')
        : page
            .locator('section')
            .filter({ has: page.getByRole('heading', { name: 'RTX HDR', exact: true }) });
    await expect(section).toBeVisible();
    await expect(section.getByRole('radio', { name: 'Detected games only' })).toHaveCount(0);
    await expect(section.getByRole('link', { name: /Check RTX HDR setup/ })).toHaveAttribute(
      'href',
      '/v2/integrations#integration-rtx-hdr',
    );
    const peak =
      ui === 'v2'
        ? section
            .locator('article')
            .filter({ has: page.locator('#app-rtx-hdr-rtxHdrPeakBrightness') })
            .locator('input[type="number"]')
        : section.locator('#rtx_hdr_peak_brightness input');
    await peak.fill('1500');
    await peak.blur();
    await expect.poll(() => live.at(-1)?.['config-overrides']?.rtx_hdr_peak_brightness).toBe(1500);
    await page
      .getByRole('button', { name: ui === 'v2' ? 'Save application' : /Save$/, exact: true })
      .last()
      .click();
    await expect.poll(() => saved.at(-1)?.['config-overrides']?.rtx_hdr_peak_brightness).toBe(1500);
  });

  for (const [platform, nvidia] of [
    ['linux', false],
    ['macos', true],
  ] as const) {
    test(`${ui} hides RTX HDR on ${platform} with NVIDIA=${nvidia}`, async ({ page }) => {
      await mockHost(page, platform, nvidia);
      await open(page, ui);
      await expect(page.getByRole('heading', { name: /^RTX HDR/ })).toHaveCount(0);
    });
  }

  test(`${ui} hides Linux RTX HDR controls when TrueHDR is unavailable`, async ({ page }) => {
    await mockHost(page, 'linux', true, false);
    await open(page, ui);
    await expect(page.getByRole('heading', { name: /^RTX HDR/ })).toHaveCount(0);
    if (ui === 'v2') {
      await page.goto('/v2/settings?category=video');
      await expect(page.locator('#settings-group-video-video_rtx_hdr')).toHaveCount(0);
    } else {
      await page.goto('http://127.0.0.1:5174/settings?sec=capture');
      await expect(
        page.getByRole('heading', { name: 'RTX HDR (AI SDR → HDR)', exact: true }),
      ).toHaveCount(0);
    }
  });

  test(`${ui} exposes Linux global RTX HDR tuning`, async ({ page }) => {
    await mockHost(page);
    if (ui === 'v2') {
      await page.goto('/v2/settings?category=video');
      const section = page.locator('#settings-group-video-video_rtx_hdr');
      await expect(section).toBeVisible();
      await section.locator('summary').click();
      await expect(section.getByText('Peak Brightness (nits)', { exact: true })).toBeVisible();
    } else {
      await page.goto('http://127.0.0.1:5174/settings?sec=capture');
      await expect(
        page.getByRole('heading', { name: 'RTX HDR (AI SDR → HDR)', exact: true }),
      ).toBeVisible();
    }
  });
}

for (const ui of ['classic', 'v2'] as const) {
  for (const nvidia of [true, false]) {
    test(`${ui} Windows HDR choices, live preview and saved calibration (NVIDIA=${nvidia})`, async ({
      page,
    }) => {
      const { live, saved } = await mockHost(page, 'windows', nvidia);
      await open(page, ui);
      const heading = page.getByRole('heading', { name: 'HDR conversion', exact: true });
      const section = heading.locator('xpath=ancestor::section[1]');
      await expect(heading).toBeVisible();
      const radio = (name: string) => section.getByRole('radio', { name, exact: true });
      await expect(radio('RTX HDR')).toHaveCount(nvidia ? 1 : 0);
      await expect(radio('Detected games only')).toHaveCount(0);
      await expect(radio(nvidia ? 'RTX HDR' : 'Auto HDR')).toBeChecked();
      await expect(section.getByText('Middle Gray', { exact: true })).toHaveCount(nvidia ? 1 : 0);
      await section.getByText('Off', { exact: true }).click();
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual({ rtx_hdr: false });
      await section.getByText('Auto HDR', { exact: true }).click();
      await expect(radio('Auto HDR')).toBeChecked();
      await expect(section.getByText('Middle Gray', { exact: true })).toHaveCount(0);
      const peak =
        ui === 'v2'
          ? section
              .locator('article')
              .filter({ has: page.locator('#app-rtx-hdr-rtxHdrPeakBrightness') })
              .locator('input[type="number"]')
          : section.locator('#rtx_hdr_peak_brightness input');
      await peak.fill('800');
      await peak.blur();
      const expected = {
        rtx_hdr: true,
        hdr_provider: 'auto_hdr',
        rtx_hdr_peak_brightness: 800,
        rtx_hdr_sdr_brightness: 0,
      };
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual(expected);
      await page
        .getByRole('button', { name: ui === 'v2' ? 'Save application' : /Save$/, exact: true })
        .last()
        .click();
      await expect.poll(() => saved.at(-1)?.['config-overrides']).toEqual(expected);
      await page.reload();
      await open(page, ui);
      await expect(radio('Auto HDR')).toBeChecked();
      await expect(peak).toHaveValue('800');
      if (nvidia) {
        await section.getByText('RTX HDR', { exact: true }).click();
        await expect.poll(() => live.at(-1)?.['config-overrides']?.hdr_provider).toBe('rtx_hdr');
        await expect(section.getByText('Middle Gray', { exact: true })).toBeVisible();
      }
      await section.getByText('Default', { exact: true }).click();
      await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual({});
    });
  }

  test(`${ui} preserves RTX tuning on unrelated edits without an NVIDIA GPU`, async ({ page }) => {
    const original = { rtx_hdr: true, hdr_provider: 'rtx_hdr', rtx_hdr_contrast: 12 };
    const { saved, live } = await mockHost(page, 'windows', false, false, true, original);
    await open(page, ui);
    await expect(page.getByRole('radio', { name: 'Auto HDR' })).toBeChecked();
    if (ui === 'v2') await page.locator('#app-name').fill(`${name} edited`);
    else await page.locator('textarea:visible').first().fill('game.exe');
    await page
      .getByRole('button', { name: ui === 'v2' ? 'Save application' : /Save$/, exact: true })
      .last()
      .click();
    await expect.poll(() => saved.at(-1)?.['config-overrides']).toEqual(original);
    expect(live).toEqual([]);
  });

  test(`${ui} previews Auto HDR from Default without forcing tuning and restores on cancel`, async ({
    page,
  }) => {
    const { saved, live } = await mockHost(page, 'windows', true, false, true, {});
    await open(page, ui);
    await expect(page.getByRole('radio', { name: 'Default', exact: true })).toBeChecked();
    await page.getByText('Auto HDR', { exact: true }).click();
    await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual({
      rtx_hdr: true,
      hdr_provider: 'auto_hdr',
    });
    page.on('dialog', (dialog) => dialog.accept());
    await page.getByRole('button', { name: 'Cancel', exact: true }).last().click();
    await expect.poll(() => live.at(-1)?.['config-overrides']).toEqual({});
    expect(saved).toEqual([]);
  });

  test(`${ui} reports unavailable Windows data without substituting another provider`, async ({
    page,
  }) => {
    await mockHost(page, 'windows', false, false, false);
    await open(page, ui);
    await expect(page.getByText('Auto HDR is unavailable on this Windows build.')).toBeVisible();
    await expect(page.getByRole('radio', { name: /Auto HDR|RTX HDR/ })).toHaveCount(0);
    await expect(page.getByText('Customize brightness')).toHaveCount(0);
  });

  test(`${ui} shows only shared Windows HDR defaults without NVIDIA`, async ({ page }) => {
    await mockHost(page, 'windows', false);
    if (ui === 'v2') {
      await page.goto('/v2/settings?category=video');
      await page.locator('#settings-group-video-video_rtx_hdr summary').click();
    } else {
      await page.goto('http://127.0.0.1:5174/settings?sec=capture');
    }
    await expect(page.getByRole('heading', { name: 'HDR conversion', exact: true })).toBeVisible();
    await expect(page.getByText('Peak Brightness (nits)', { exact: true })).toBeVisible();
    await expect(page.getByText('Middle Gray', { exact: true })).toHaveCount(0);
    await expect(page.getByText('RTX HDR', { exact: true })).toHaveCount(0);
  });
}
