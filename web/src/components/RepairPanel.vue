<script setup lang="ts">
import { useRepair } from '../composables/useRepair'
import { useDiagnosticsStore } from '../stores/diagnostics'
import { fmtTime } from '../utils/format'
import { recoveryActionLabel } from '../utils/labels'

const { busy, repair, canRun, hint, run } = useRepair()
const diag = useDiagnosticsStore()
const recoveries = () => diag.data?.recoveries || []
const repairLabels: Record<string, string> = {
  idle: '空闲', running: '执行中', success: '成功', failed: '失败',
  deferred: '已推迟', interrupted: '已中断'
}
const repairTone = (s: string) => (({ success: 'success', running: 'warning', failed: 'danger', deferred: 'warning', interrupted: 'warning' } as Record<string, string>)[s] || 'info') as any
</script>

<template>
  <div>
    <p v-if="hint" class="text-xs text-amber-600 dark:text-amber-400 mb-3">{{ hint }}</p>
    <div class="flex flex-wrap gap-2 mb-3">
      <el-button type="primary" :disabled="!canRun" :loading="busy" @click="run(false)">检查并修复</el-button>
      <el-button type="warning" plain :disabled="!canRun" :loading="busy" @click="run(true)">重启 EC20 模块</el-button>
    </div>
    <div class="text-sm mb-2">
      <el-tag :type="repairTone(repair.state || '')" size="small">{{ repairLabels[repair.state || ''] || repair.state }}</el-tag>
      <span class="ml-2 text-gray-600 dark:text-gray-300">{{ repair.message || '尚未执行手动修复' }}</span>
    </div>
    <div class="text-xs text-gray-400 mb-3">{{ fmtTime(repair.updated_at) }}</div>
    <div v-if="recoveries().length" class="text-xs text-gray-500 dark:text-gray-400 space-y-1">
      <div class="font-semibold mb-1">最近恢复记录</div>
      <div v-for="(r, i) in recoveries()" :key="i">{{ fmtTime(r.at) }} · {{ recoveryActionLabel(r.action) }}</div>
    </div>
    <div v-else class="text-xs text-gray-400">暂无恢复记录</div>
  </div>
</template>
