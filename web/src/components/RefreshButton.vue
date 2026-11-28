<script setup lang="ts">
defineProps<{ loading?: boolean }>()
const emit = defineEmits<{ (e: 'click'): void }>()
</script>
<template>
  <el-button @click="emit('click')" :loading="loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
</template>
<script lang="ts">
import { Refresh } from '@element-plus/icons-vue'
export default {}
</script>
