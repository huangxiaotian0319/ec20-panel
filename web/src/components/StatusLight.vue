<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ tone?: 'ok' | 'info' | 'warn' | 'bad' | 'off'; size?: 'sm' | 'md' }>()
const cls = computed(() => ({
  ok: 'bg-emerald-500', info: 'bg-sky-500', warn: 'bg-amber-500', bad: 'bg-red-500', off: 'bg-gray-400'
}[props.tone || 'off']))
const size = computed(() => props.size === 'sm' ? 'w-2 h-2' : 'w-2.5 h-2.5')
</script>
<template><span class="inline-block rounded-full flex-shrink-0" :class="[cls, size]" /></template>
