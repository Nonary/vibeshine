<template>
  <section
    class="rounded-2xl border border-dark/10 dark:border-light/10 bg-light/60 dark:bg-surface/40 p-4 space-y-4"
  >
    <div class="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
      <div class="space-y-1">
        <h3 class="text-base font-semibold text-dark dark:text-light">
          {{ $t(linux ? 'config.rtx_hdr' : 'config.hdr_conversion') }}
        </h3>
        <p class="text-[12px] leading-relaxed opacity-70">
          {{ $t(linux ? 'config.rtx_hdr_intro' : 'config.hdr_conversion_intro') }}
        </p>
        <a
          v-if="linux"
          href="/v2/integrations#integration-rtx-hdr"
          target="_blank"
          rel="noopener noreferrer"
        >
          {{ $t('config.rtx_hdr_setup') }} →
        </a>
      </div>
      <div
        v-if="(linux && rtxHdrEnabled) || liveStatus !== 'idle'"
        class="flex flex-wrap items-center gap-2"
      >
        <n-tag v-if="linux && rtxHdrEnabled" size="small" type="primary">{{
          $t('_common.enabled')
        }}</n-tag>
        <n-tag v-if="liveStatus !== 'idle'" size="small" :type="liveStatusTagType">
          {{ liveStatusLabel }}
        </n-tag>
      </div>
    </div>

    <n-alert v-if="liveStatus === 'error'" type="error" size="small" :bordered="false">
      {{ liveError || $t('config.hdr_conversion_failed') }}
    </n-alert>

    <fieldset v-if="!linux" class="min-w-0 space-y-2">
      <legend class="sr-only">{{ t('config.hdr_conversion') }}</legend>
      <div
        class="grid grid-cols-1 gap-2"
        :class="choices.length === 3 ? 'sm:grid-cols-3' : 'sm:grid-cols-2'"
      >
        <label
          v-for="choice in choices"
          :key="choice.mode"
          :class="cardClass(selected === choice.mode)"
        >
          <input
            v-model="selected"
            class="mt-1 shrink-0 accent-primary"
            type="radio"
            name="app-hdr-mode"
            :aria-label="choice.label"
            :value="choice.mode"
          />
          <span class="min-w-0 space-y-1">
            <strong class="block text-sm font-semibold">{{ choice.label }}</strong>
            <span class="block text-xs opacity-75">{{ choice.description }}</span>
          </span>
        </label>
      </div>
      <p v-if="!autoHdrSupported" class="text-xs">{{ t('config.hdr_conversion_unavailable') }}</p>
    </fieldset>
    <label v-else :class="cardClass(rtxHdrEnabled)">
      <n-switch v-model:value="rtxHdrEnabled" />
      <div class="min-w-0 space-y-1">
        <div class="text-sm font-semibold leading-snug">{{ $t('config.rtx_hdr') }}</div>
        <p class="text-[12px] leading-relaxed opacity-70">
          {{ $t('config.rtx_hdr_desc') }}
        </p>
      </div>
    </label>

    <div v-if="rtxHdrEnabled && (!usingAutoHdr || autoHdrSupported)" class="space-y-4">
      <fieldset v-if="desktop && !usingAutoHdr" class="min-w-0 space-y-2">
        <legend class="text-sm font-semibold">{{ t('config.rtx_hdr_desktop_scope') }}</legend>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label v-for="choice in desktopHdrChoices" :key="choice.label"
            :class="cardClass(form.rtxHdrDesktopAlways === choice.always)">
            <input v-model="form.rtxHdrDesktopAlways" type="radio" name="app-hdr-scope"
              class="mt-1 shrink-0 accent-primary" :aria-label="choice.label" :value="choice.always" />
            <span class="min-w-0 space-y-1">
              <strong class="block text-sm font-semibold">{{ choice.label }}</strong>
              <span class="block text-xs opacity-75">{{ choice.description }}</span>
            </span>
          </label>
        </div>
      </fieldset>
      <label :class="cardClass(form.rtxHdrValuesOverride)">
        <n-switch v-model:value="form.rtxHdrValuesOverride" />
        <div class="min-w-0 space-y-1">
          <div class="text-sm font-semibold leading-snug">
            {{
              $t(
                linux
                  ? 'apps.overrides.title'
                  : usingAutoHdr
                    ? 'config.hdr_conversion_override'
                    : 'config.hdr_conversion_rtx_override',
              )
            }}
          </div>
          <p class="text-[12px] leading-relaxed opacity-70">
            {{
              $t(
                linux
                  ? 'config.rtx_hdr_intro'
                  : usingAutoHdr
                    ? 'config.hdr_conversion_inherit'
                    : 'config.hdr_conversion_rtx_inherit',
              )
            }}
          </p>
        </div>
      </label>

      <div v-if="form.rtxHdrValuesOverride" class="grid gap-3 md:grid-cols-2">
        <ConfigFieldRenderer
          setting-key="rtx_hdr_peak_brightness"
          v-model="form.rtxHdrPeakBrightness"
          size="small"
          :desc="
            t(linux ? 'config.rtx_hdr_peak_brightness_desc' : 'config.hdr_conversion_peak_desc')
          "
        />
        <ConfigFieldRenderer
          v-if="!linux"
          setting-key="rtx_hdr_sdr_brightness"
          v-model="form.rtxHdrSdrBrightness"
          size="small"
          :desc="t('config.hdr_conversion_sdr_desc')"
        />
        <ConfigFieldRenderer
          v-if="!usingAutoHdr"
          setting-key="rtx_hdr_middle_gray"
          v-model="form.rtxHdrMiddleGray"
          size="small"
          :desc="t('config.rtx_hdr_middle_gray_desc')"
        />
        <ConfigFieldRenderer
          v-if="!usingAutoHdr"
          setting-key="rtx_hdr_contrast"
          v-model="form.rtxHdrContrast"
          size="small"
          :desc="t('config.rtx_hdr_contrast_desc')"
        />
        <ConfigFieldRenderer
          v-if="!usingAutoHdr"
          setting-key="rtx_hdr_saturation"
          v-model="form.rtxHdrSaturation"
          size="small"
          :desc="t('config.rtx_hdr_saturation_desc')"
        />
      </div>
    </div>
    <p v-if="!linux" class="text-xs opacity-75">{{ t('config.hdr_conversion_live') }}</p>
  </section>
</template>

<script setup lang="ts">
import ConfigFieldRenderer from '@/ConfigFieldRenderer.vue';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { NAlert, NSwitch, NTag } from 'naive-ui';
import type { AppForm, RtxHdrMode } from './types';

const form = defineModel<AppForm>('form', { required: true });
const props = withDefaults(
  defineProps<{
    liveStatus?: 'idle' | 'queued' | 'applying' | 'applied' | 'error';
    liveError?: string;
    linux?: boolean;
    desktop: boolean;
    nvidia: boolean;
    autoHdrSupported: boolean;
  }>(),
  {
    liveStatus: 'idle',
    liveError: '',
    linux: false,
  },
);
const { t } = useI18n();

const selected = computed<RtxHdrMode>({
  get: () =>
    !props.linux && !props.nvidia && form.value.rtxHdrMode === 'enabled'
      ? 'auto_hdr'
      : form.value.rtxHdrMode,
  set: (value) => {
    form.value.rtxHdrMode = value;
  },
});
const desktopHdrChoices = computed(() => [
  { always: false, label: t('config.rtx_hdr_desktop_games'), description: t(props.linux ? 'config.rtx_hdr_desktop_games_desc' : 'config.rtx_hdr_desktop_games_windows_desc') },
  { always: true, label: t('config.rtx_hdr_desktop_always'), description: t('config.rtx_hdr_desktop_always_desc') },
]);
const usingAutoHdr = computed(() => selected.value === 'auto_hdr');
const choices = computed(() => {
  const options: { mode: RtxHdrMode; label: string; description: string }[] = [
    {
      mode: 'inherit',
      label: t('config.hdr_conversion_default'),
      description: t('config.hdr_conversion_default_desc'),
    },
    {
      mode: 'disabled',
      label: t('config.hdr_conversion_off'),
      description: t('config.hdr_conversion_off_desc'),
    },
  ];
  if (props.autoHdrSupported) {
    options.push({
      mode: 'auto_hdr',
      label: t('config.hdr_conversion_auto'),
      description: t('config.hdr_conversion_auto_desc'),
    });
  }
  if (props.nvidia) {
    options.push({
      mode: 'enabled',
      label: t('config.rtx_hdr'),
      description: t('config.hdr_conversion_rtx_desc'),
    });
  }
  return options;
});

const rtxHdrEnabled = computed({
  get: () => usingAutoHdr.value || selected.value === 'enabled',
  set: (enabled: boolean) => {
    form.value.rtxHdrMode = enabled ? 'enabled' : 'disabled';
    if (!enabled) {
      form.value.rtxHdrValuesOverride = false;
    }
  },
});

const liveStatusLabel = computed(() => {
  switch (props.liveStatus) {
    case 'queued':
      return t('_common.loading');
    case 'applying':
      return t('_common.loading');
    case 'applied':
      return t('config.hdr_conversion_applied');
    case 'error':
      return t('_common.error');
    default:
      return '';
  }
});

const liveStatusTagType = computed(() => {
  switch (props.liveStatus) {
    case 'error':
      return 'error';
    case 'applied':
      return 'success';
    case 'queued':
    case 'applying':
      return 'info';
    default:
      return 'default';
  }
});

function cardClass(active: boolean): string[] {
  return [
    'flex cursor-pointer items-start gap-3 rounded-xl border px-3 py-3 transition-colors',
    active
      ? 'border-primary/60 bg-primary/10 text-dark dark:text-light'
      : 'border-dark/10 bg-white/50 hover:border-primary/25 dark:border-light/10 dark:bg-white/5',
  ];
}
</script>
