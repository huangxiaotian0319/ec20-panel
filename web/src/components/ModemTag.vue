<script setup lang="ts">
import { computed } from 'vue'
import { useModemsStore } from '../stores/modems'
import { showsModem } from '../utils/modems'

// Says which modem a stored item (SMS, call, incident) belongs to. Nothing is shown on a gateway
// with one modem, unless the item is from a modem that is no longer configured.
const props = defineProps<{ device?: string | null; label?: string | null }>()
const modems = useModemsStore()
const visible = computed(() => modems.loaded && showsModem(modems.list, props.device))
const text = computed(() => props.label || (props.device && modems.labels[props.device]) || props.device || '')
const gone = computed(() => !!props.device && !modems.list.some(m => m.id === props.device))
</script>
<template>
  <span v-if="visible" class="modem-tag inline-flex items-center px-1.5 py-px rounded-md text-[11px] font-medium whitespace-nowrap border"
    :class="gone ? 'border-gray-200 text-gray-400 dark:border-white/10 dark:text-gray-500' : 'border-primary-500/20 bg-primary-500/5 text-primary-600 dark:text-primary-300'"
    :title="gone ? '这块模组已不在模组列表中' : '所属模组'">{{ text }}</span>
</template>
