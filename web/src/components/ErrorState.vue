<script setup lang="ts">
defineProps<{ title?: string; message: string }>()
const emit = defineEmits<{ (e: 'retry'): void }>()
</script>
<template>
  <div class="p-6 bg-red-50/70 dark:bg-red-500/10 rounded-2xl border border-red-100 dark:border-red-500/20">
    <div class="flex items-start justify-between gap-4">
      <div class="min-w-0">
        <div class="text-sm font-extrabold text-red-700 dark:text-red-300">{{ title || '加载失败' }}</div>
        <div class="mt-1 text-xs text-red-700/80 dark:text-red-200/80 break-words">{{ message }}</div>
      </div>
      <el-button type="primary" @click="emit('retry')">重试</el-button>
    </div>
  </div>
</template>
