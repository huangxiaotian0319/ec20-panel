<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useDiagnosticsStore } from '../stores/diagnostics'
import { useModemsStore } from '../stores/modems'
import { usePolling } from '../composables/usePolling'
import { apiGet } from '../services/api'
import { deriveFeatures } from '../utils/features'
import { fmtTime, fmtRelative, formatDuration } from '../utils/format'
import { modemStateLabel, providerLabel, registrationLabel, incidentStatusLabel } from '../utils/labels'
import StatusLight from '../components/StatusLight.vue'
import SignalBars from '../components/SignalBars.vue'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import RepairPanel from '../components/RepairPanel.vue'
import SipCard from '../components/SipCard.vue'
import {
  Phone24Regular, Mail24Regular, Pulse24Regular, Wrench24Regular,
  DocumentText24Regular, Chat24Regular, ArrowRight24Regular
} from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const diag = useDiagnosticsStore()
const modems = useModemsStore()
const router = useRouter()
const d = computed(() => diag.data)

const ext = ref<any>(null)
const sms = ref<any>(null)
const avail = ref<any>(null)
const inc = ref<any>(null)
const sys = ref<any>(null)
const extErr = ref(''), smsErr = ref(''), availErr = ref(''), incErr = ref('')
const loading = ref(true)

async function loadExt() {
  try { ext.value = await apiGet('/extensions'); extErr.value = '' } catch (e: any) { extErr.value = e.message }
}
async function loadSms() {
  try { sms.value = await apiGet(modems.scoped('/sms/threads?limit=5')); smsErr.value = '' } catch (e: any) { smsErr.value = e.message }
}
async function loadAvail() {
  try { avail.value = await apiGet(modems.scoped('/availability?days=14')); availErr.value = '' } catch (e: any) { availErr.value = e.message }
}
async function loadInc() {
  try { inc.value = await apiGet(modems.scoped('/incidents?limit=5')); incErr.value = '' } catch (e: any) { incErr.value = e.message }
}
async function loadSys() {
  try { sys.value = await apiGet('/system') } catch { /* sip card shows dashes */ }
}
usePolling(async () => {
  await Promise.all([loadExt(), loadSms(), loadAvail(), loadInc()])
  loading.value = false
}, 15000)
loadSys()

const features = computed(() => deriveFeatures(d.value || {}, {
  now: Date.now() / 1000, protocol: location.protocol, host: location.host
}))
const stateText = computed(() => modemStateLabel(d.value?.state))
const signal = computed(() => {
  const m = /(-?\d+)\s*,\s*(-?\d+)\s*dBm/i.exec(d.value?.signal || '')
  if (!m) return { level: 0, dbm: null as number | null }
  const dbm = parseInt(m[2], 10)
  const rssi = parseInt(m[1], 10)
  const level = rssi >= 20 ? 4 : rssi >= 14 ? 3 : rssi >= 8 ? 2 : rssi >= 2 ? 1 : 0
  return { level, dbm: Number.isFinite(dbm) ? dbm : null }
})
const extOnline = computed(() => {
  const list = ext.value?.extensions || []
  return { online: list.filter((e: any) => e.online).length, total: list.length }
})
const calls = computed(() => ext.value?.calls?.length ?? null)
const recent = computed(() => sms.value?.recent || { in: 0, out: 0 })
const barkCount = computed(() => sms.value?.health?.bark_count ?? 0)
const days = computed(() => avail.value?.days || [])
const availSummary = computed(() => {
  let incCount = 0, down = 0
  for (const day of days.value) { incCount += day.incidents || 0; down += day.downtime_seconds || 0 }
  return { incCount, down }
})
function barClass(day: any) {
  if (day.ratio == null) return 'bg-gray-300 dark:bg-gray-600'
  if (day.ratio >= 0.999) return 'bg-emerald-500'
  if (day.ratio >= 0.99) return 'bg-amber-500'
  return 'bg-red-500'
}
function barTip(day: any) {
  const lines = [day.date]
  lines.push(day.ratio == null ? '无数据' : `可用率 ${(day.ratio * 100).toFixed(2)} %`)
  if (day.downtime_seconds) lines.push(`中断 ${formatDuration(day.downtime_seconds)}`)
  if (day.incidents) lines.push(`异常 ${day.incidents} 次`)
  return lines.join('\n')
}
const ratioPct = computed(() => {
  const r = avail.value?.ratio
  return r == null ? null : Math.round(r * 10000) / 100
})
const ratioClass = computed(() => ratioPct.value == null ? 'text-gray-400'
  : ratioPct.value >= 99.9 ? 'text-emerald-600 dark:text-emerald-400'
  : ratioPct.value >= 99 ? 'text-amber-600 dark:text-amber-400' : 'text-red-600 dark:text-red-400')
const incidents = computed(() => inc.value?.items || [])
const threads = computed(() => (sms.value?.threads || []).slice(0, 5))
</script>

<template>
  <div>
    <PageHeader title="仪表盘" :subtitle="modems.multiple ? `${modems.current?.label || ''} · 电话与短信网关实时状态` : 'EC20 电话与短信网关实时状态'">
      <template #actions>
        <el-button @click="diag.refresh()" :loading="diag.loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>

    <div v-if="diag.error && !d" class="mb-4"><ErrorState :message="diag.error" @retry="diag.refresh()" /></div>
    <ListSkeleton v-if="loading && !d" />

    <template v-else>
      <!-- 多模组：每块模组一张小卡，点一下切换下面显示的模组 -->
      <div v-if="modems.list.length > 1" class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 mb-4" data-testid="modem-strip">
        <button v-for="m in modems.list" :key="m.id" type="button" class="modem-chip ui-card p-3 text-left flex items-center gap-3 transition-shadow" :class="[m.id === modems.currentId ? 'ring-2 ring-primary-500/50' : '', m.enabled ? 'cursor-pointer hover:shadow-md' : 'opacity-60 cursor-default']" :disabled="!m.enabled" :aria-pressed="m.id === modems.currentId" @click="modems.select(m.id)">
          <StatusLight :tone="!m.enabled ? 'off' : m.live?.ready ? 'ok' : m.live?.registered ? 'warn' : 'bad'" />
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-1.5"><span class="text-sm font-semibold text-gray-900 dark:text-white truncate">{{ m.label }}</span><el-tag v-if="m.default" size="small" effect="plain">默认</el-tag></div>
            <div class="text-xs text-gray-500 dark:text-gray-400 truncate">{{ !m.enabled ? '已停用' : m.problem ? m.problem : m.live ? `${providerLabel(m.live.provider)} · ${modemStateLabel(m.live.state)}` : '状态读取中' }}</div>
          </div>
          <SignalBars v-if="m.enabled && m.live" :level="m.live.signal.level" />
        </button>
      </div>
      <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4 mb-4">
        <!-- EC20 hero -->
        <div class="ui-card p-5">
          <div class="flex items-center gap-2 mb-3">
            <StatusLight :tone="d?.ready ? 'ok' : (String(d?.registration||'').startsWith('Registered') ? 'warn' : 'bad')" />
            <span class="font-bold text-gray-900 dark:text-white">{{ stateText }}</span>
            <el-tag size="small" effect="plain" class="ml-auto">{{ d?.model || 'EC20' }}</el-tag>
          </div>
          <div class="text-sm text-gray-500 dark:text-gray-400 mb-2">{{ providerLabel(d?.provider) }} · {{ registrationLabel(d?.registration) }}</div>
          <div class="flex items-center gap-3 mb-3">
            <SignalBars :level="signal.level" :dbm="signal.dbm" />
            <span class="text-xs text-gray-400">信号等级 {{ signal.level }}/4</span>
          </div>
          <div class="flex flex-wrap gap-1.5 mb-3">
            <el-tag size="small" :type="d?.voice ? 'success' : 'info'" effect="plain">语音 {{ d?.voice ? '支持' : '不支持' }}</el-tag>
            <el-tag size="small" :type="d?.sms ? 'success' : 'info'" effect="plain">短信 {{ d?.sms ? '支持' : '不支持' }}</el-tag>
          </div>
          <div class="text-xs text-gray-400 space-y-0.5">
            <div>检查时间：{{ fmtTime(d?.checked_at) }}</div>
            <div v-for="(e, i) in d?.errors || []" :key="i" class="text-amber-600 dark:text-amber-400">{{ e }}</div>
          </div>
        </div>
        <!-- 电话 -->
        <div class="ui-card p-5">
          <div class="flex items-center gap-2 mb-3 text-gray-500 dark:text-gray-400 text-sm"><el-icon><Phone24Regular /></el-icon>电话</div>
          <div v-if="extErr" class="text-2xl font-bold text-red-500" :title="extErr">读取失败</div>
          <template v-else>
            <div class="text-2xl font-bold text-gray-900 dark:text-white mb-1">{{ d?.ready ? '通道就绪' : '待确认' }}</div>
            <div class="text-sm text-gray-500 dark:text-gray-400">分机在线 {{ extOnline.online }} / {{ extOnline.total }}</div>
            <div class="text-sm text-gray-500 dark:text-gray-400 mt-1">当前通话 {{ calls ?? '—' }}</div>
          </template>
          <el-button text type="primary" class="!px-0 mt-2" @click="router.push('/extensions')">查看分机<el-icon class="ml-1"><ArrowRight24Regular /></el-icon></el-button>
        </div>
        <!-- 短信 -->
        <div class="ui-card p-5">
          <div class="flex items-center gap-2 mb-3 text-gray-500 dark:text-gray-400 text-sm"><el-icon><Mail24Regular /></el-icon>短信</div>
          <div class="text-2xl font-bold text-gray-900 dark:text-white mb-1">{{ d?.sms_connected ? '通道就绪' : '连接中' }}</div>
          <div class="text-sm text-gray-500 dark:text-gray-400">近 24 小时 收 {{ recent.in }} / 发 {{ recent.out }}</div>
          <div class="text-sm text-gray-500 dark:text-gray-400 mt-1">Bark 地址 {{ barkCount }} 个</div>
          <el-button text type="primary" class="!px-0 mt-2" @click="router.push('/sms')">进入短信<el-icon class="ml-1"><ArrowRight24Regular /></el-icon></el-button>
        </div>
        <!-- 可用率 -->
        <div class="ui-card p-5">
          <div class="flex items-center gap-2 mb-2 text-gray-500 dark:text-gray-400 text-sm"><el-icon><Pulse24Regular /></el-icon>巡检可用率 · 14 天</div>
          <div class="flex items-baseline gap-2 mb-2">
            <span class="text-2xl font-bold" :class="ratioClass">{{ ratioPct == null ? '—' : ratioPct + '%' }}</span>
            <span v-if="ratioPct == null" class="text-xs text-gray-400">暂无数据</span>
          </div>
          <div class="flex items-end gap-[3px] h-10">
            <el-tooltip v-for="day in days" :key="day.date" :content="barTip(day)" placement="top">
              <div class="flex-1 rounded-sm min-w-[4px] cursor-default" :class="barClass(day)" :style="{ height: day.covered_seconds ? Math.max(15, (1 - (day.downtime_seconds / Math.max(day.covered_seconds,1))) * 100) + '%' : '8%' }" />
            </el-tooltip>
          </div>
          <div class="flex justify-between text-[10px] text-gray-400 mt-1"><span>14 天前</span><span>今天</span></div>
          <div class="text-xs text-gray-400 mt-2">异常 {{ availSummary.incCount }} 次 · 累计中断 {{ formatDuration(availSummary.down) }}</div>
        </div>
      </div>

      <!-- 功能状态 -->
      <div class="ui-card p-5 mb-4">
        <h3 class="font-bold text-gray-900 dark:text-white mb-4">功能状态</h3>
        <div class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
          <div v-for="f in features" :key="f.key" class="ui-panel-muted p-3">
            <div class="flex items-center gap-1.5 mb-1">
              <StatusLight :tone="f.tone === 'ok' ? 'ok' : f.tone === 'warn' ? 'warn' : 'bad'" size="sm" />
              <span class="text-xs text-gray-500 dark:text-gray-400">{{ f.title }}</span>
            </div>
            <div class="text-sm font-semibold text-gray-900 dark:text-white">{{ f.value }}</div>
            <div class="text-[11px] text-gray-400 mt-0.5 break-words">{{ f.detail }}</div>
          </div>
        </div>
      </div>

      <div class="grid grid-cols-1 xl:grid-cols-2 gap-4 mb-4">
        <div class="ui-card p-5">
          <div class="flex items-center gap-2 mb-3"><el-icon class="text-gray-400"><Wrench24Regular /></el-icon><h3 class="font-bold text-gray-900 dark:text-white">维护</h3></div>
          <RepairPanel />
        </div>
        <SipCard :sip="sys?.sip || null" />
      </div>

      <div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <div class="ui-card p-5">
          <div class="flex items-center justify-between mb-3">
            <div class="flex items-center gap-2"><el-icon class="text-gray-400"><DocumentText24Regular /></el-icon><h3 class="font-bold text-gray-900 dark:text-white">最近事件</h3></div>
            <el-button text type="primary" @click="router.push('/incidents')">全部<el-icon class="ml-1"><ArrowRight24Regular /></el-icon></el-button>
          </div>
          <div v-if="incErr" class="text-xs text-red-500 mb-2">{{ incErr }}</div>
          <EmptyState v-if="!incidents.length && !incErr" title="暂无事件" subtitle="异常与修复记录会显示在这里" />
          <div v-else class="divide-y divide-gray-100 dark:divide-white/5">
            <div v-for="it in incidents" :key="it.id" class="py-2.5 flex items-center gap-3">
              <StatusLight :tone="it.status === 'recovered' || it.status === 'transient' ? 'ok' : it.status === 'failed' ? 'bad' : 'warn'" size="sm" />
              <div class="flex-1 min-w-0">
                <div class="text-sm text-gray-800 dark:text-gray-200 break-words">{{ it.reason || it.reason_code || '异常' }}</div>
                <div class="text-xs text-gray-400">{{ fmtRelative(it.detected_at) }} · {{ incidentStatusLabel(it.status) }}</div>
              </div>
            </div>
          </div>
        </div>
        <div class="ui-card p-5">
          <div class="flex items-center justify-between mb-3">
            <div class="flex items-center gap-2"><el-icon class="text-gray-400"><Chat24Regular /></el-icon><h3 class="font-bold text-gray-900 dark:text-white">最近短信</h3></div>
            <el-button text type="primary" @click="router.push('/sms')">全部<el-icon class="ml-1"><ArrowRight24Regular /></el-icon></el-button>
          </div>
          <div v-if="smsErr" class="text-xs text-red-500 mb-2">{{ smsErr }}</div>
          <EmptyState v-if="!threads.length && !smsErr" title="暂无短信" subtitle="收到的短信会显示在这里" />
          <div v-else class="divide-y divide-gray-100 dark:divide-white/5">
            <div v-for="t in threads" :key="t.device + t.number" class="py-2.5 flex items-center gap-3 cursor-pointer hover:bg-gray-50 dark:hover:bg-white/5 -mx-2 px-2 rounded-lg" @click="router.push('/sms?number=' + encodeURIComponent(t.number) + (t.device ? '&device=' + t.device : ''))">
              <div class="w-9 h-9 rounded-xl bg-primary-500/10 flex items-center justify-center text-primary-600 dark:text-primary-300 text-xs font-bold shrink-0">{{ t.number.slice(-4) }}</div>
              <div class="flex-1 min-w-0">
                <div class="flex items-center gap-2">
                  <span class="text-sm font-semibold text-gray-800 dark:text-gray-200">{{ t.number }}</span>
                  <span class="text-xs text-gray-400">{{ t.count }} 条</span>
                </div>
                <div class="text-xs text-gray-500 dark:text-gray-400 truncate">{{ t.last?.body || '' }}</div>
              </div>
              <div class="text-xs text-gray-400 shrink-0">{{ fmtRelative(t.last?.created) }}</div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
