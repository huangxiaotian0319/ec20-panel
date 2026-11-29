<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { usePolling } from '../composables/usePolling'
import { apiGet, apiPost } from '../services/api'
import { fmtDateTime, fmtTime, formatDuration, fmtRelative } from '../utils/format'
import { callStatusLabel, callTone } from '../utils/labels'
import { copyText } from '../utils/clipboard'
import { validateSmsNumber } from '../utils/validate'
import { useModemsStore } from '../stores/modems'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import ModemTag from '../components/ModemTag.vue'
import ModemFilter from '../components/ModemFilter.vue'
import { CallInbound24Regular, CallOutbound24Regular, CallMissed24Regular, CallProhibited24Regular, Delete24Regular, Mail24Regular, Prohibited24Regular, Copy24Regular } from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const router = useRouter()
const modems = useModemsStore()
const kind = ref('all')
const device = ref('')   // '' = every modem
const scope = () => (device.value ? `&device=${device.value}` : '')
const kinds = [{ value: 'all', label: '全部通话' }, { value: 'missed', label: '未接来电' }, { value: 'in', label: '呼入' }, { value: 'out', label: '呼出' }]
const data = ref<any>(null)
const items = ref<any[]>([])
const err = ref('')
const loading = ref(true)
const more = ref(false)
const busy = ref(false)
const blocked = ref<{ number: string; added: number }[]>([])
const blockErr = ref('')
const newNumber = ref('')

async function load(silent = false) {
  if (!silent) loading.value = true
  try {
    // keep everything already paged in: refresh as many rows as are on screen
    const r = await apiGet(`/calls?kind=${kind.value}&limit=${Math.min(200, Math.max(30, items.value.length))}` + scope())
    data.value = r; items.value = r.items; more.value = r.has_more; err.value = ''
  } catch (e: any) { err.value = e.message } finally { loading.value = false }
}
async function loadMore() {
  const last = items.value[items.value.length - 1]
  if (!last) return
  busy.value = true
  try {
    const r = await apiGet(`/calls?kind=${kind.value}&limit=30&before=${last.cursor}` + scope())
    items.value = [...items.value, ...r.items]; more.value = r.has_more
  } catch (e: any) { ElMessage.error(e.message) } finally { busy.value = false }
}
async function loadBlocked() {
  try { blocked.value = (await apiGet('/blacklist')).numbers; blockErr.value = '' } catch (e: any) { blockErr.value = e.message }
}
usePolling(async () => { await Promise.all([load(true), loadBlocked()]) }, 15000)
function onFilter() { items.value = []; void load() }

const blockedSet = computed(() => new Set(blocked.value.map(b => b.number)))
const isBlocked = (n: string) => blockedSet.value.has(n) || blockedSet.value.has(n.replace(/^(\+86|0086)/, ''))
function icon(c: any) {
  if (c.status === 'blocked') return CallProhibited24Regular
  if (c.status === 'missed') return CallMissed24Regular
  return c.direction === 'in' ? CallInbound24Regular : CallOutbound24Regular
}
function detail(c: any) {
  if (c.status === 'answered') return '通话 ' + formatDuration(c.duration)
  if (c.status === 'blocked') return '黑名单拦截'
  if (c.status === 'failed') return '模组未接受呼叫'
  return c.ring ? '响铃 ' + formatDuration(c.ring) : '未响铃'
}
async function saveSetting(key: string, value: boolean) {
  try { data.value.settings = await apiPost('/calls/settings', { [key]: value }); ElMessage.success('已保存') }
  catch (e: any) { ElMessage.error(e.message); void load(true) }
}
async function block(number: string) {
  const bad = validateSmsNumber(number)
  if (bad) { ElMessage.error('号码格式不正确：3–20 位数字，可带 + 号'); return }
  const ok = await ElMessageBox.confirm(`把 ${number} 加入黑名单？之后这个号码打来时会被直接挂断，分机不响铃。`, '拦截来电', { confirmButtonText: '加入黑名单', cancelButtonText: '取消', type: 'warning' }).then(() => true).catch(() => false)
  if (!ok) return
  busy.value = true
  try { blocked.value = (await apiPost('/blacklist/add', { number })).numbers; newNumber.value = ''; ElMessage.success('已加入黑名单') }
  catch (e: any) { ElMessage.error(e.message) } finally { busy.value = false }
}
async function unblock(number: string) {
  busy.value = true
  try { blocked.value = (await apiPost('/blacklist/delete', { number })).numbers; ElMessage.success('已移出黑名单') }
  catch (e: any) { ElMessage.error(e.message) } finally { busy.value = false }
}
async function remove(c: any) {
  const ok = await ElMessageBox.confirm('删除这条通话记录？删除后无法恢复。', '删除记录', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }).then(() => true).catch(() => false)
  if (!ok) return
  busy.value = true
  try { await apiPost('/calls/delete', { ids: [c.id] }); items.value = items.value.filter(x => x.id !== c.id); ElMessage.success('已删除'); await load(true) }
  catch (e: any) { ElMessage.error(e.message) } finally { busy.value = false }
}
</script>

<template>
  <div>
    <PageHeader title="通话记录" subtitle="经 SIM 卡呼入和呼出的电话">
      <template #actions>
        <ModemFilter v-model="device" @change="onFilter" />
        <el-select v-model="kind" class="w-32" aria-label="筛选" @change="onFilter"><el-option v-for="k in kinds" :key="k.value" :label="k.label" :value="k.value" /></el-select>
        <el-button @click="load()" :loading="loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>
    <div v-if="err" class="mb-4"><ErrorState :message="err" @retry="load" /></div>
    <ListSkeleton v-if="loading && !data" />
    <div v-else-if="data" class="grid grid-cols-1 xl:grid-cols-3 gap-4 items-start">
      <div class="xl:col-span-2 min-w-0">
        <div class="flex flex-wrap gap-2 mb-3">
          <span class="ui-panel px-3 py-1.5 text-xs rounded-full"><span class="text-gray-500 dark:text-gray-400">全部</span> <b class="text-gray-800 dark:text-gray-200">{{ data.total }}</b></span>
          <span class="ui-panel px-3 py-1.5 text-xs rounded-full"><span class="text-gray-500 dark:text-gray-400">近 7 天未接</span> <b :class="data.missed_week ? 'text-red-600 dark:text-red-300' : 'text-gray-800 dark:text-gray-200'">{{ data.missed_week }}</b></span>
        </div>
        <div class="ui-card overflow-hidden">
          <EmptyState v-if="!data.enabled" title="还没有通话记录" subtitle="电话服务启动后，第一通电话结束时开始记录" />
          <EmptyState v-else-if="!items.length" title="暂无记录" :subtitle="kind === 'all' ? '还没有经 SIM 卡的通话' : '当前筛选条件下没有记录'" />
          <ul v-else class="divide-y divide-gray-100 dark:divide-white/5">
            <li v-for="c in items" :key="c.id" class="call-row px-4 py-3 flex items-center gap-3">
              <div class="w-9 h-9 rounded-xl flex items-center justify-center shrink-0" :class="c.status === 'missed' ? 'bg-red-500/10 text-red-600 dark:text-red-300' : c.status === 'answered' ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-300' : 'bg-gray-500/10 text-gray-500 dark:text-gray-400'">
                <el-icon :size="18"><component :is="icon(c)" /></el-icon>
              </div>
              <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2 flex-wrap">
                  <span class="font-semibold font-mono text-gray-900 dark:text-white">{{ c.number || '未知号码' }}</span>
                  <el-tag size="small" :type="callTone(c.direction, c.status)" effect="plain">{{ callStatusLabel(c.direction, c.status) }}</el-tag>
                  <el-tag v-if="c.number && c.status !== 'blocked' && isBlocked(c.number)" size="small" type="info" effect="plain">已在黑名单</el-tag>
                  <ModemTag :device="c.device" :label="c.device_label" />
                </div>
                <div class="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
                  <span :title="fmtDateTime(c.started)">{{ fmtTime(c.started) }}</span> · {{ detail(c) }}<template v-if="c.extension"> · 分机 {{ c.extension }}</template>
                </div>
              </div>
              <div class="call-actions flex items-center shrink-0">
                <template v-if="c.number">
                  <el-tooltip content="复制号码" placement="top"><el-button text size="small" aria-label="复制号码" @click="copyText(c.number)"><el-icon><Copy24Regular /></el-icon></el-button></el-tooltip>
                  <el-tooltip content="发短信" placement="top"><el-button text size="small" aria-label="发短信" @click="router.push('/sms?number=' + encodeURIComponent(c.number) + (c.device ? '&device=' + c.device : ''))"><el-icon><Mail24Regular /></el-icon></el-button></el-tooltip>
                  <el-tooltip v-if="c.direction === 'in' && !isBlocked(c.number)" content="加入黑名单" placement="top"><el-button text size="small" aria-label="加入黑名单" :disabled="busy" @click="block(c.number)"><el-icon><Prohibited24Regular /></el-icon></el-button></el-tooltip>
                </template>
                <el-tooltip content="删除记录" placement="top"><el-button text size="small" type="danger" aria-label="删除记录" :disabled="busy" @click="remove(c)"><el-icon><Delete24Regular /></el-icon></el-button></el-tooltip>
              </div>
            </li>
          </ul>
          <div v-if="more" class="p-3 text-center border-t border-gray-100 dark:border-white/5"><el-button text :loading="busy" @click="loadMore">加载更多</el-button></div>
        </div>
      </div>

      <div class="space-y-4 min-w-0">
        <div class="ui-card p-5">
          <h3 class="font-bold text-gray-900 dark:text-white mb-1">来电通知</h3>
          <p class="text-xs text-gray-500 dark:text-gray-400 mb-3">推送到“设置”里已启用的 Bark 地址。</p>
          <div class="flex items-center justify-between gap-3 py-2">
            <div><div class="text-sm text-gray-800 dark:text-gray-200">未接来电提醒</div><div class="text-xs text-gray-400">电话没人接听挂断后推送一条</div></div>
            <el-switch :model-value="data.settings.notify_missed" aria-label="未接来电提醒" @change="(v: any) => saveSetting('notify_missed', !!v)" />
          </div>
          <div class="flex items-center justify-between gap-3 py-2 border-t border-gray-100 dark:border-white/5">
            <div><div class="text-sm text-gray-800 dark:text-gray-200">来电振铃提醒</div><div class="text-xs text-gray-400">电话一打进来就推送，接听与否都会有</div></div>
            <el-switch :model-value="data.settings.notify_incoming" aria-label="来电振铃提醒" @change="(v: any) => saveSetting('notify_incoming', !!v)" />
          </div>
        </div>
        <div class="ui-card p-5">
          <h3 class="font-bold text-gray-900 dark:text-white mb-1">来电黑名单</h3>
          <p class="text-xs text-gray-500 dark:text-gray-400 mb-3">名单里的号码打来时直接挂断，分机不响铃，也不推送。大陆手机号带不带 +86 都算同一个。<template v-if="modems.list.length > 1">黑名单对所有模组生效。</template></p>
          <div class="flex gap-2 mb-3">
            <el-input v-model="newNumber" placeholder="输入要拦截的号码" clearable @keyup.enter="block(newNumber.trim())" />
            <el-button type="primary" :disabled="!newNumber.trim() || busy" @click="block(newNumber.trim())">拦截</el-button>
          </div>
          <div v-if="blockErr" class="text-xs text-red-600 dark:text-red-300">{{ blockErr }}</div>
          <div v-else-if="!blocked.length" class="text-sm text-gray-400 py-3 text-center">黑名单是空的</div>
          <ul v-else class="divide-y divide-gray-100 dark:divide-white/5">
            <li v-for="b in blocked" :key="b.number" class="flex items-center justify-between gap-2 py-2">
              <div class="min-w-0"><div class="font-mono text-sm text-gray-800 dark:text-gray-200">{{ b.number }}</div><div class="text-[11px] text-gray-400">{{ b.added ? fmtRelative(b.added) + '加入' : '' }}</div></div>
              <el-button text size="small" :disabled="busy" @click="unblock(b.number)">移除</el-button>
            </li>
          </ul>
        </div>
      </div>
    </div>
  </div>
</template>
