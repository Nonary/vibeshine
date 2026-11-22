<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { apiGet } from './api/client';
defineProps<{ selected: boolean }>();
const emit = defineEmits<{ availability: [boolean] }>();
const { t } = useI18n();
const status = ref({ available: false, ready: false, message: '' });
let mounted = false;
let request: AbortController | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;
async function refresh() {
  request = new AbortController();
  timer = setTimeout(() => request?.abort(), 5000);
  let next: typeof status.value;
  try {
    next = await apiGet<typeof status.value>('/api/vibe-speakers/status', { signal: request.signal });
  } catch {
    next = { available: false, ready: false, message: t('config.vibe_status_failed') };
  }
  clearTimeout(timer);
  request = undefined;
  if (mounted) {
    status.value = next;
    emit('availability', next.available);
    timer = setTimeout(refresh, 3000);
  }
}
onMounted(() => { mounted = true; void refresh(); });
onBeforeUnmount(() => { mounted = false; clearTimeout(timer); request?.abort(); });
</script>
<template>
 <div v-if="selected || !status.available" class="vibe-speakers-status" role="status">
  <span :title="status.message">{{ status.ready ? t('config.vibe_ready') : status.message }}</span>
 </div>
</template>
