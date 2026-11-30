<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { apiGet, apiPost } from '../services/api'
import { fmtTime } from '../utils/format'
import { operatorName, operatorStatusLabel, registrationText, restrictions, selectionText, RAT_OPTIONS, ROAMING_OPTIONS } from '../utils/network'
import { useModemsStore } from '../stores/modems'
import StatusLight from './StatusLight.vue'
import { Loading } from '@element-plus/icons-vue'

const emit = defineEmits<{ changed: [] }>()
const modems = useModemsStore()
const data = ref<any>(null)
const err = ref('')
const loading = ref(true)
const sending = ref(false)
let timer: number | null = null

const running = computed(() => data.value?.job?.state === 'running')
const locked = computed(() => running.value || sending.value)
const lte = computed(() => registrationText(data.value?.registration?.lte))
const cs = computed(() => registrationText(data.value?.registration?.cs))
const limits = computed(() => restrictions(data.value || {}))

function follow(wasRunning: boolean, soon = false) {
  if (timer != null) window.clearTimeout(timer)
  timer = null
  if (running.value) timer = window.setTimeout(() => load(), soon ? 800 : 3000)   // most settings are written within a second
  else if (wasRunning) {
    // the job is over: the modem needs a moment to find its network again
    emit('changed')
    timer = window.setTimeout(() => { load(true); emit('changed') }, 12000)
  }
}
async function load(fresh = false) {
  const was = running.value
  loading.value = true
  try { data.value = await apiGet(modems.scoped('/network' + (fresh ? '?fresh=1' : ''))); err.value = '' } catch (e: any) { err.value = e.message } finally { loading.value = false }
  follow(was)
}
async function post(path: string, body: Record<string, unknown>) {
  sending.value = true
  try { data.value = await apiPost(path, modems.body(body)); follow(false, true) }
  catch (e: any) { ElMessage.error(e.message) }
  finally { sending.value = false }
}
const ask = (text: string, title: string, ok: string) => ElMessageBox.confirm(text, title, { confirmButtonText: ok, cancelButtonText: '取消', type: 'warning' }).then(() => true).catch(() => false)
const KEPT = '这个设置写在模组里，重启后也不会变；模组会重新驻网，电话和短信短暂中断。'

async function scan() {
  if (await ask('扫描通常需要一到三分钟。扫描期间这块模组会离开网络，电话和短信不可用。', '扫描周围的网络', '开始扫描')) await post('/network/scan', {})
}
async function choose(o: any) {
  const name = `${operatorName(o.plmn, o.name)}${o.rat ? ' ' + o.rat : ''}`
  const warn = o.status === 'forbidden' ? '这个网络被标为“禁止”，多半注册不上。' : ''
  if (await ask(`把这块模组固定在「${name}」？${warn}${KEPT}如果注册不上，会自动改回自动选择。`, '手动选择运营商', '选择'))
    await post('/network/select', o.act == null ? { operator: o.plmn } : { operator: o.plmn, act: o.act })
}
async function reset() {
  if (await ask('把运营商、网络制式和漫游都改回自动？模组会重新驻网，电话和短信短暂中断。', '恢复自动', '恢复自动'))
    await post('/network/select', { operator: 'auto', rat: 'auto', roaming: 'auto' })
}
async function setRat(v: string) {
  const label = RAT_OPTIONS.find(o => o.value === v)?.label
  const note = v === '4g' ? '仅 4G 时通话依赖 VoLTE。' : v === '3g' || v === '2g' ? '当地没有这种网络时会一直没有服务。' : ''
  if (await ask(`把网络制式改为「${label}」？${note}${KEPT}`, '网络制式', '修改')) await post('/network/select', { rat: v })
}
async function setRoaming(v: string) {
  const label = ROAMING_OPTIONS.find(o => o.value === v)?.label
  if (await ask(`把漫游改为「${label}」？${v === 'off' ? '外地或境外的卡在禁止漫游后不能驻网。' : ''}${KEPT}`, '漫游', '修改')) await post('/network/select', { roaming: v })
}
const setData = (v: boolean) => post('/network/data', { enabled: v })

onMounted(() => load())
onUnmounted(() => { if (timer != null) window.clearTimeout(timer) })
defineExpose({ load })
</script>

<template>
  <div data-testid="network-card">
    <div class="flex items-center justify-between mb-2">
      <div class="font-semibold text-gray-700 dark:text-gray-200">网络选择</div>
      <div class="flex items-center gap-1">
        <el-button size="small" :disabled="locked || !data?.available" data-testid="network-scan" @click="scan">扫描网络</el-button>
        <el-button size="small" :disabled="locked || !data?.available" data-testid="network-reset" @click="reset">恢复自动</el-button>
        <el-button text size="small" :loading="loading" :disabled="running" @click="load(true)">刷新</el-button>
      </div>
    </div>
    <div v-if="err" class="text-sm text-red-600 dark:text-red-300 mb-3">{{ err }} <el-button text size="small" @click="load(true)">重试</el-button></div>
    <el-skeleton v-if="loading && !data" :rows="3" animated />
    <div v-else-if="data && !data.available" class="ui-panel-muted p-4 text-sm text-gray-500 dark:text-gray-400">{{ data.reason }}</div>
    <template v-else-if="data">
      <div v-if="data.job" class="ui-panel-muted p-3 mb-3 text-sm flex items-center gap-2 flex-wrap" data-testid="network-job">
        <el-icon v-if="running" class="is-loading text-indigo-500"><Loading /></el-icon>
        <el-tag v-else size="small" :type="data.job.state === 'done' ? 'success' : 'danger'">{{ data.job.state === 'done' ? '完成' : '没有成功' }}</el-tag>
        <span class="text-gray-700 dark:text-gray-200">{{ data.job.message }}</span>
        <span class="text-xs text-gray-400 ml-auto">{{ fmtTime(data.job.finished_at || data.job.started_at) }}</span>
      </div>
      <div v-if="limits.length" class="text-xs text-amber-600 dark:text-amber-400 mb-3" data-testid="network-limits">{{ limits.join('、') }}。这些设置保留在模组里，驻不上网时可点“恢复自动”。</div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-1.5 text-sm">
        <div class="flex justify-between items-center gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">4G 注册</span>
          <span class="flex items-center gap-1.5 text-gray-800 dark:text-gray-200"><StatusLight :tone="lte.tone" size="sm" />{{ lte.text }}</span>
        </div>
        <div class="flex justify-between items-center gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">2G/3G 注册</span>
          <span class="flex items-center gap-1.5 text-gray-800 dark:text-gray-200"><StatusLight :tone="cs.tone" size="sm" />{{ cs.text }}</span>
        </div>
        <div class="flex justify-between items-center gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">运营商</span>
          <span class="text-gray-800 dark:text-gray-200 text-right" data-testid="network-selection">{{ selectionText(data) }}</span>
        </div>
        <div class="flex justify-between items-center gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">网络制式</span>
          <el-select :model-value="data.rat" size="small" class="!w-32" placeholder="读取不到" :disabled="locked" aria-label="网络制式" data-testid="network-rat" @change="setRat">
            <el-option v-for="o in RAT_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
          </el-select>
        </div>
        <div class="flex justify-between items-center gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">漫游</span>
          <el-select :model-value="data.roaming" size="small" class="!w-32" placeholder="读取不到" :disabled="locked" aria-label="漫游" data-testid="network-roaming" @change="setRoaming">
            <el-option v-for="o in ROAMING_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
          </el-select>
        </div>
        <div class="flex justify-between items-center gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">蜂窝数据</span>
          <span class="flex items-center gap-2">
            <span class="text-xs text-gray-400">{{ data.data ? (data.data.active ? '已连接' : '未连接') + (data.data.apn ? ' · ' + data.data.apn : '') : '读取不到' }}</span>
            <el-switch :model-value="!!data.data?.active" :disabled="locked || !data.data" aria-label="蜂窝数据" data-testid="network-data" @change="(v: any) => setData(!!v)" />
          </span>
        </div>
      </div>
      <p class="text-xs text-gray-400 mt-2 leading-relaxed">蜂窝数据开关只让模组和运营商建立或断开数据连接。路由器上的蜂窝接口始终关闭并被防火墙拦截，路由器和局域网里的设备不会通过这张卡上网。这个开关不保存：模组重启或重新驻网后，由模组和网络重新决定是否连接。</p>

      <div v-if="data.scan" class="mt-4" data-testid="network-scan-result">
        <div class="text-xs text-gray-500 dark:text-gray-400 mb-1.5">扫描结果 · {{ fmtTime(data.scan.scanned_at) }}</div>
        <div v-if="!data.scan.operators.length" class="ui-panel-muted p-3 text-sm text-gray-500 dark:text-gray-400">没有找到任何网络。检查天线，或确认这张卡在当地有可用的运营商。</div>
        <ul v-else class="divide-y divide-gray-100 dark:divide-white/5 ui-panel-muted px-3">
          <li v-for="(o, i) in data.scan.operators" :key="i" class="py-2 flex items-center gap-3 network-operator">
            <div class="min-w-0 flex-1">
              <span class="text-gray-800 dark:text-gray-200">{{ operatorName(o.plmn, o.name) }}</span>
              <span class="text-xs text-gray-400 font-mono ml-2">{{ o.plmn }}<template v-if="o.rat"> · {{ o.rat }}</template></span>
            </div>
            <el-tag size="small" effect="plain" :type="operatorStatusLabel(o.status).type">{{ operatorStatusLabel(o.status).text }}</el-tag>
            <el-button size="small" :disabled="locked" @click="choose(o)">选择</el-button>
          </li>
        </ul>
      </div>
    </template>
  </div>
</template>
