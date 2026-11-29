<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { usePolling } from '../composables/usePolling'
import { apiGet } from '../services/api'
import { fmtDateTime, fmtTime, formatDuration } from '../utils/format'
import { incidentStatusLabel, providerLabel, registrationLabel, modemStateLabel } from '../utils/labels'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import ModemTag from '../components/ModemTag.vue'
import ModemFilter from '../components/ModemFilter.vue'
import { ArrowDownload24Regular, ChevronDown24Regular, ChevronRight24Regular } from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const PAGE = 20
const data = ref<any>(null)
const err = ref('')
const loading = ref(true)
const status = ref('all')
const source = ref('all')
const device = ref('')   // '' = every modem
const offset = ref(0)
const expanded = ref<Set<string>>(new Set())

const statusOptions = [
  { value: 'all', label: '全部状态' }, { value: 'open', label: '进行中' },
  { value: 'recovered', label: '已恢复' }, { value: 'failed', label: '需检查' },
  { value: 'historical', label: '历史补录' }
]
const sourceOptions = [
  { value: 'all', label: '全部来源' }, { value: 'automatic', label: '自动巡检' },
  { value: 'manual', label: '手动操作' }, { value: 'historical', label: '历史补录' }
]

async function load(keepOffset = false) {
  if (!keepOffset) offset.value = 0
  loading.value = true
  try {
    const r = await apiGet(`/incidents?limit=${PAGE}&offset=${offset.value}&status=${status.value}&source=${source.value}` + (device.value ? `&device=${device.value}` : ''))
    data.value = r; err.value = ''
  } catch (e: any) { err.value = e.message }
  finally { loading.value = false }
}
function onFilter() { void load() }
function page(delta: number) { offset.value = Math.max(0, offset.value + delta * PAGE); void load(true) }
usePolling(() => load(true), 30000)

const items = computed(() => data.value?.items || [])
const total = computed(() => data.value?.total || 0)
const counts = computed(() => data.value?.counts || {})
const csvHref = computed(() => `/api/incidents.csv?status=${status.value}&source=${source.value}` + (device.value ? `&device=${device.value}` : ''))
const countChips = computed(() => [
  { key: 'observing', label: '待确认' }, { key: 'confirmed', label: '异常已确认' },
  { key: 'repairing', label: '等待修复' }, { key: 'waiting', label: '暂缓修复' },
  { key: 'failed', label: '需要检查' }, { key: 'recovered', label: '已恢复' },
  { key: 'transient', label: '短暂恢复' }, { key: 'historical_unknown', label: '历史未知' }
].filter(c => (counts.value[c.key] ?? 0) > 0 || ['recovered', 'failed'].includes(c.key)))
function toggle(id: string) {
  const s = new Set(expanded.value)
  if (s.has(id)) s.delete(id); else s.add(id)
  expanded.value = s
}
function evidenceRows(ev: any) {
  if (!ev || typeof ev !== 'object') return []
  const labels: Record<string, string> = {
    state: '模块状态', registration: '驻网状态', signal: '信号', provider: '运营商',
    voice: '语音', sms: '短信', active_channels: '通话通道', modem_calls: '模块通话',
    tasks: '任务', commands: '命令', usb_audio: '音频 USB', usb_control: '控制 USB'
  }
  return Object.entries(ev).filter(([, v]) => v !== null && v !== '').map(([k, v]): [string, string] => [labels[k] || k, evLabel(k, v)])
}
function actionResult(r: string) {
  return ({ observed: '已记录', requested: '已请求', waiting: '等待中', verified: '已确认', failed: '失败', deferred: '已暂缓', interrupted: '已中断', historical: '历史记录' } as Record<string, string>)[r] || r
}
function evVal(v: any): string {
  if (v === null || v === undefined || v === '') return '未知'
  if (typeof v === 'boolean') return v ? '是' : '否'
  if (typeof v === 'number') return String(v)
  return String(v)
}
function evLabel(k: string, v: any): string {
  if (['state'].includes(k)) return modemStateLabel(String(v))
  if (['registration'].includes(k)) return registrationLabel(String(v))
  if (['provider'].includes(k)) return providerLabel(String(v))
  return evVal(v)
}
const sourceLabel = (s: string) => ({ automatic: '自动巡检', manual: '手动操作', historical: '历史补录' } as Record<string, string>)[s] || s
function fmtShort(ts?: number | null) {
  if (!ts) return '—'
  const d = new Date(ts * 1000), p2 = (n: number) => String(n).padStart(2, '0')
  return `${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}:${p2(d.getSeconds())}`
}
const expandedKeys = computed(() => [...expanded.value])
function onRowClick(row: any, _col: any, ev: MouseEvent) {
  if ((ev.target as HTMLElement).closest('.el-table__expand-icon, .el-table__expanded-cell')) return
  toggle(row.id)
}
onMounted(() => load())
</script>

<template>
  <div>
    <PageHeader title="事件日志" subtitle="异常检测、修复与恢复记录">
      <template #actions>
        <ModemFilter v-model="device" :extra="data?.devices" @change="onFilter" />
        <el-select v-model="status" class="w-32" size="default" @change="onFilter">
          <el-option v-for="o in statusOptions" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>
        <el-select v-model="source" class="w-32" size="default" @change="onFilter">
          <el-option v-for="o in sourceOptions" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>
        <a :href="csvHref" download class="inline-flex"><el-button><el-icon class="mr-1"><ArrowDownload24Regular /></el-icon>导出 CSV</el-button></a>
        <el-button @click="load()" :loading="loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>

    <!-- 全局计数 -->
    <div class="flex flex-wrap gap-2 mb-4">
      <span v-for="c in countChips" :key="c.key" class="ui-panel px-3 py-1.5 text-xs rounded-full flex items-center gap-1.5">
        <span class="text-gray-500 dark:text-gray-400">{{ c.label }}</span>
        <span class="font-bold text-gray-800 dark:text-gray-200">{{ counts[c.key] ?? 0 }}</span>
      </span>
    </div>

    <div v-if="err" class="mb-4"><ErrorState :message="err" @retry="load" /></div>
    <ListSkeleton v-if="loading && !data" />
    <div v-else class="ui-card overflow-hidden">
      <EmptyState v-if="!items.length && !err" title="暂无事件" subtitle="当前筛选条件下没有记录" />
      <template v-else>
        <!-- 桌面表格 -->
        <div class="hidden md:block px-4">
          <el-table class="ui-table" :data="items" row-key="id" :expand-row-keys="expandedKeys" @row-click="onRowClick">
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="pl-2 pr-4 pb-3 pt-1 space-y-3">
                  <div v-if="row.actions?.length" class="ui-panel-muted p-3">
                    <div class="text-xs font-semibold text-gray-500 dark:text-gray-400 mb-2">处理时间线</div>
                    <div class="space-y-1.5">
                      <div v-for="(a, i) in row.actions" :key="i" class="flex items-start gap-2 text-xs">
                        <span class="text-gray-400 font-mono shrink-0 whitespace-nowrap">{{ fmtShort(a.at) }}</span>
                        <el-tag size="small" effect="plain" class="shrink-0">{{ a.label || a.action }}</el-tag>
                        <span class="text-gray-600 dark:text-gray-300">{{ a.message }}</span>
                        <span class="text-gray-400 shrink-0">{{ actionResult(a.result) }}</span>
                      </div>
                    </div>
                  </div>
                  <div v-if="Object.keys(row.evidence || {}).length" class="ui-panel-muted p-3">
                    <div class="text-xs font-semibold text-gray-500 dark:text-gray-400 mb-2">证据快照</div>
                    <div class="grid grid-cols-2 sm:grid-cols-3 gap-x-6 gap-y-1 text-xs">
                      <div v-for="er in evidenceRows(row.evidence)" :key="er[0]" class="flex justify-between gap-2">
                        <span class="text-gray-500 dark:text-gray-400">{{ er[0] }}</span>
                        <span class="font-mono text-gray-700 dark:text-gray-300">{{ er[1] }}</span>
                      </div>
                    </div>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="发现时间 / 来源" width="160">
              <template #default="{ row }">
                <div class="font-mono text-xs whitespace-nowrap text-gray-800 dark:text-gray-200" :title="fmtDateTime(row.detected_at)">{{ fmtShort(row.detected_at) }}</div>
                <div class="text-[11px] text-gray-400 mt-0.5">{{ sourceLabel(row.source) }}<span v-if="row.quality && row.quality !== 'observed'" class="text-amber-500"> · 补录</span></div>
              </template>
            </el-table-column>
            <el-table-column label="异常症状与原因" min-width="240">
              <template #default="{ row }">
                <div class="text-sm text-gray-800 dark:text-gray-200 break-words line-clamp-2"><ModemTag :device="row.device" :label="row.device_label" class="mr-1.5" />{{ row.reason || row.reason_code || '异常' }}</div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="130">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'recovered' || row.status === 'transient' ? 'success' : row.status === 'failed' ? 'danger' : 'warning'" effect="plain" class="whitespace-nowrap">{{ row.status_label || incidentStatusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="首次修复时间" width="130">
              <template #default="{ row }"><span class="text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap">{{ row.repair_started_at ? fmtTime(row.repair_started_at) : '未记录' }}</span></template>
            </el-table-column>
            <el-table-column label="确认恢复时间" width="130">
              <template #default="{ row }"><span class="text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap">{{ row.resolved_at ? fmtTime(row.resolved_at) : '未记录' }}</span></template>
            </el-table-column>
            <el-table-column label="持续 / 修复耗时" width="160">
              <template #default="{ row }">
                <div class="text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap leading-5"><div>{{ row.duration_seconds != null ? '持续 ' + formatDuration(row.duration_seconds) : '—' }}</div><div v-if="row.repair_seconds != null">修复 {{ formatDuration(row.repair_seconds) }}</div></div>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <!-- 移动卡片 -->
        <div class="md:hidden divide-y divide-gray-100 dark:divide-white/5">
          <div v-for="it in items" :key="it.id">
            <div class="px-4 py-3 flex items-start gap-3 cursor-pointer hover:bg-gray-50 dark:hover:bg-white/5" @click="toggle(it.id)">
              <el-icon class="text-gray-400 shrink-0 mt-0.5"><component :is="expanded.has(it.id) ? ChevronDown24Regular : ChevronRight24Regular" /></el-icon>
              <div class="flex-1 min-w-0">
                <div class="text-sm font-medium text-gray-800 dark:text-gray-200 break-words"><ModemTag :device="it.device" :label="it.device_label" class="mr-1.5" />{{ it.reason || it.reason_code || '异常' }}</div>
                <div class="text-xs text-gray-400 mt-0.5">{{ fmtDateTime(it.detected_at) }} · {{ sourceLabel(it.source) }}</div>
                <div class="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-gray-500 dark:text-gray-400 mt-1.5">
                  <span>首次修复 {{ it.repair_started_at ? fmtTime(it.repair_started_at) : '未记录' }}</span>
                  <span>确认恢复 {{ it.resolved_at ? fmtTime(it.resolved_at) : '未记录' }}</span>
                  <span>持续 {{ it.duration_seconds != null ? formatDuration(it.duration_seconds) : '未知' }}<template v-if="it.repair_seconds != null"> · 修复 {{ formatDuration(it.repair_seconds) }}</template></span>
                </div>
                <div class="mt-1"><el-tag size="small" :type="it.status === 'recovered' || it.status === 'transient' ? 'success' : it.status === 'failed' ? 'danger' : 'warning'" effect="plain">{{ it.status_label || incidentStatusLabel(it.status) }}</el-tag></div>
              </div>
            </div>
            <div v-if="expanded.has(it.id)" class="px-4 pb-4 pt-1 ml-9 space-y-3">
              <div v-if="it.actions?.length" class="ui-panel-muted p-3">
                <div class="text-xs font-semibold text-gray-500 dark:text-gray-400 mb-2">处理时间线</div>
                <div class="space-y-1.5">
                  <div v-for="(a, i) in it.actions" :key="i" class="flex items-start gap-2 text-xs">
                    <span class="text-gray-400 font-mono shrink-0 whitespace-nowrap">{{ fmtShort(a.at) }}</span>
                    <el-tag size="small" effect="plain" class="shrink-0">{{ a.label || a.action }}</el-tag>
                    <span class="text-gray-600 dark:text-gray-300">{{ a.message }}</span>
                    <span class="text-gray-400 shrink-0">{{ actionResult(a.result) }}</span>
                  </div>
                </div>
              </div>
              <div v-if="Object.keys(it.evidence || {}).length" class="ui-panel-muted p-3">
                <div class="text-xs font-semibold text-gray-500 dark:text-gray-400 mb-2">证据快照</div>
                <div class="grid grid-cols-2 gap-x-6 gap-y-1 text-xs">
                  <div v-for="er in evidenceRows(it.evidence)" :key="er[0]" class="flex justify-between gap-2">
                    <span class="text-gray-500 dark:text-gray-400">{{ er[0] }}</span>
                    <span class="font-mono text-gray-700 dark:text-gray-300">{{ er[1] }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="px-4 py-3 flex items-center justify-between border-t border-gray-100 dark:border-white/5 text-sm">
          <span class="text-gray-500 dark:text-gray-400">共 {{ total }} 条 · 每页 {{ PAGE }} 条</span>
          <div class="flex gap-2">
            <el-button size="small" :disabled="offset <= 0" @click="page(-1)">上一页</el-button>
            <el-button size="small" :disabled="offset + PAGE >= total" @click="page(1)">下一页</el-button>
          </div>
        </div>
      </template>
    </div>
    <p class="text-xs text-gray-400 mt-4 leading-relaxed">原因按检测到的症状记录，未证实的硬件或运营商根因不会推断。恢复时间为检测确认时间；历史补录使用已有通知时间，缺失项显示未记录。正常通话忙碌不会记为异常。</p>
  </div>
</template>
