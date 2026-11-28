<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ level?: number | null; dbm?: number | null }>()
const lvl = computed(() => props.level ?? 0)
const bars = [0, 1, 2, 3]
const color = computed(() => lvl.value >= 3 ? 'bg-emerald-500' : lvl.value >= 2 ? 'bg-amber-500' : lvl.value >= 1 ? 'bg-orange-500' : 'bg-gray-300 dark:bg-gray-600')
</script>
<template>
  <span class="inline-flex items-end gap-[3px] h-4">
    <span v-for="i in bars" :key="i" class="w-[5px] rounded-sm" :class="[lvl > i ? color : 'bg-gray-200 dark:bg-gray-700']" :style="{ height: (5 + i * 3.5) + 'px' }" />
    <span v-if="dbm != null" class="ml-1.5 text-xs text-gray-500 dark:text-gray-400 font-mono">{{ dbm }} dBm</span>
  </span>
</template>
