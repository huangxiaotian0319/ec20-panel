<script setup lang="ts">
import SwitchDark from '../components/SwitchDark.vue'

defineProps<{ isDark: boolean }>()
const emit = defineEmits(['toggle-theme'])
</script>

<template>
  <div class="h-screen flex items-center justify-center bg-gray-100 dark:bg-gray-950 transition-colors duration-300">
    <div class="absolute top-4 right-4 z-50">
      <SwitchDark :is-dark="isDark" @toggle="(e) => emit('toggle-theme', e)" />
    </div>
    <router-view />
  </div>
</template>
