<script setup lang="ts">
defineProps<{ title: string; subtitle?: string }>()
</script>
<template>
  <div class="flex items-start justify-between gap-4 mb-5 flex-wrap">
    <div class="min-w-0">
      <h1 class="text-xl sm:text-2xl font-bold text-gray-900 dark:text-white">{{ title }}</h1>
      <p v-if="subtitle" class="text-sm text-gray-500 dark:text-gray-400 mt-1">{{ subtitle }}</p>
    </div>
    <div class="flex items-center gap-2 flex-wrap"><slot name="actions" /></div>
  </div>
</template>
