<script setup lang="ts">
import { computed, ref } from 'vue'
import { useDiagnosticsStore } from '../stores/diagnostics'
import { usePolling } from '../composables/usePolling'
import { apiGet } from '../services/api'
import { deriveFeatures } from '../utils/features'
import { fmtTime, maskMiddle, decodeUcs2Hex } from '../utils/format'
import { copyText } from '../utils/clipboard'
import { useSensitiveVisibility } from '../composables/useSensitiveVisibility'
import { useRepair } from '../composables/useRepair'
import { useRouter } from 'vue-router'
import { modemStateLabel, registrationLabel, providerLabel, signalLevelLabel } from '../utils/labels'
import { useModemsStore } from '../stores/modems'
import PageHeader from '../components/PageHeader.vue'
import StatusLight from '../components/StatusLight.vue'
import SignalBars from '../components/SignalBars.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import RepairPanel from '../components/RepairPanel.vue'
import CellularCard from '../components/CellularCard.vue'
import SignalChart from '../components/SignalChart.vue'
import NetworkCard from '../components/NetworkCard.vue'
import AtConsole from '../components/AtConsole.vue'
import { Eye24Regular, EyeOff24Regular, Copy24Regular } from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const diag = useDiagnosticsStore()
const modems = useModemsStore()
const d = computed(() => diag.data)
const device = ref<any>(null)
const devErr = ref('')
const loading = ref(true)
const sensitive = useSensitiveVisibility()
const router = useRouter()
const { busy: repairBusy, canRun: canRepair, hint: repairHint, run: runRepair } = useRepair()

async function loadDevice() {
  try { device.value = await apiGet(modems.scoped('/device')); devErr.value = '' } catch (e: any) { devErr.value = e.message }
  finally { loading.value = false }
}
usePolling(loadDevice, 10000)

const stateText = computed(() => modemStateLabel(device.value?.state))
const regText = computed(() => registrationLabel(device.value?.registration))
const provText = computed(() => providerLabel(device.value?.provider))
const sig = computed(() => {
  const v: any = device.value?.signal
  if (v && typeof v === 'object') return { level: v.level ?? 0, dbm: v.dbm ?? null, rssi: v.rssi ?? null }
  return { level: 0, dbm: null as number | null, rssi: null as number | null }
})
const features = computed(() => deriveFeatures(d.value || {}, { now: Date.now() / 1000, protocol: location.protocol, host: location.host }))
const tab = ref('overview')
const cellular = ref<InstanceType<typeof CellularCard> | null>(null)
const chart = ref<InstanceType<typeof SignalChart> | null>(null)
const network = ref<InstanceType<typeof NetworkCard> | null>(null)

const rawNames = [
  { value: 'device', label: '设备状态' }, { value: 'devices', label: '设备列表' },
  { value: 'endpoints', label: '分机端点' }, { value: 'contacts', label: '分机注册' }, { value: 'channels', label: '通话通道' }
]
const rawName = ref('device')
const rawData = ref<any>(null)
const rawLoading = ref(false)
async function loadRaw() {
  rawLoading.value = true
  try { rawData.value = await apiGet(modems.scoped(`/raw?name=${rawName.value}`)) } catch (e: any) { ElMessage.error(e.message) } finally { rawLoading.value = false }
}

const smscDecoded = computed(() => decodeUcs2Hex(device.value?.smsc))
const smsc = computed(() => smscDecoded.value ? smscDecoded.value.text + (smscDecoded.value.truncated ? '…' : '') : String(device.value?.smsc ?? ''))
function sens(v: any) {
  const s = v == null ? '' : String(v)
  if (!s) return '—'
  return sensitive.value ? s : maskMiddle(s)
}
function hasVal(v: any) { return v != null && String(v) !== '' }
</script>

<template>
  <div>
    <PageHeader title="设备" :subtitle="modems.multiple ? `${modems.current?.label || ''} · 4G 模组状态与维护（在顶部切换模组）` : 'Quectel EC20 4G 模组状态与维护'">
      <template #actions>
        <el-button @click="diag.refresh(); loadDevice(); cellular?.load(true); network?.load(true); chart?.load()" :loading="diag.loading || loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>

    <div class="ui-card p-5 mb-4">
      <div v-if="devErr" class="mb-3"><ErrorState :message="devErr" @retry="loadDevice" /></div>
      <div v-else class="flex flex-wrap items-center gap-4">
        <div class="w-14 h-14 rounded-2xl flex items-center justify-center text-white font-extrabold shrink-0" style="background: linear-gradient(135deg,#5b5bd6,#4a4ac2)">EC</div>
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-2 flex-wrap">
            <h2 class="text-lg font-bold text-gray-900 dark:text-white">Quectel {{ device?.model || 'EC20F' }}</h2>
            <el-tag v-if="modems.multiple" size="small" effect="plain" data-testid="device-modem">{{ modems.current?.label }}</el-tag>
            <StatusLight :tone="device?.ready ?? d?.ready ? 'ok' : 'warn'" />
            <span class="text-sm text-gray-600 dark:text-gray-300">{{ stateText }}</span>
          </div>
          <div class="text-xs text-gray-400 mt-1">固件 {{ device?.firmware || '—' }} · {{ fmtTime(device?.checked_at) }}</div>
        </div>
        <div class="flex flex-wrap items-center gap-2 shrink-0">
          <el-tooltip v-if="repairHint" :content="repairHint" placement="bottom">
            <span>
              <el-button size="default" type="primary" :disabled="!canRepair" :loading="repairBusy" @click="runRepair(false)">检查并修复</el-button>
            </span>
          </el-tooltip>
          <el-button v-else size="default" type="primary" :disabled="!canRepair" :loading="repairBusy" @click="runRepair(false)">检查并修复</el-button>
          <el-button size="default" type="warning" plain :disabled="!canRepair" :loading="repairBusy" @click="runRepair(true)">重启模组</el-button>
          <el-button size="default" @click="router.push('/sms')">短信</el-button>
        </div>
      </div>
      <div v-if="repairHint" class="text-xs text-amber-600 dark:text-amber-400 mt-2">{{ repairHint }}</div>
    </div>

    <ListSkeleton v-if="loading && !device" />
    <template v-else>
      <el-tabs v-model="tab" class="ui-card !p-5">
        <el-tab-pane label="概览" name="overview">
          <div class="space-y-6">
            <div>
              <div class="font-semibold text-gray-700 dark:text-gray-200 mb-2">网络</div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-1.5 text-sm">
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">运营商</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ provText }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">驻网状态</span><span class="text-gray-800 dark:text-gray-200">{{ regText }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">信号</span><span class="flex items-center gap-2"><SignalBars :level="sig.level" /><span class="text-xs text-gray-600 dark:text-gray-300 font-mono">{{ sig.dbm != null ? sig.dbm + ' dBm' : '—' }}<template v-if="sig.rssi != null"> · RSSI {{ sig.rssi }}</template> · {{ signalLevelLabel(sig.level) }}</span></span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">LAC</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ device?.lac ?? '—' }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">Cell ID</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ device?.cell_id ?? '—' }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5">
                  <span class="text-gray-500 dark:text-gray-400">短信中心</span>
                  <span class="flex items-center gap-1.5">
                    <span class="font-mono text-gray-800 dark:text-gray-200">{{ sens(smsc) }}</span>
                    <template v-if="hasVal(device?.smsc)">
                      <el-button text size="small" @click="sensitive = !sensitive"><el-icon><component :is="sensitive ? EyeOff24Regular : Eye24Regular" /></el-icon></el-button>
                      <el-button text size="small" @click="copyText(smsc)"><el-icon><Copy24Regular /></el-icon></el-button>
                    </template>
                  </span>
                </div>
              </div>
            </div>
            <div>
              <div class="font-semibold text-gray-700 dark:text-gray-200 mb-2">模块</div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-1.5 text-sm">
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">厂商</span><span class="text-gray-800 dark:text-gray-200">{{ device?.manufacturer || '—' }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">型号</span><span class="text-gray-800 dark:text-gray-200">{{ device?.model || '—' }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">固件</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ device?.firmware || '—' }}</span></div>
                <div v-for="row in [
                  ['IMEI', device?.imei], ['IMSI', device?.imsi], ['本机号码', device?.subscriber_number]
                ]" :key="row[0]" class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5">
                  <span class="text-gray-500 dark:text-gray-400">{{ row[0] }}</span>
                  <span class="flex items-center gap-1.5">
                    <span class="font-mono text-gray-800 dark:text-gray-200">{{ row[0] === '本机号码' ? (row[1] ?? '—') : sens(row[1]) }}</span>
                    <template v-if="hasVal(row[1])">
                      <el-button v-if="row[0] !== '本机号码'" text size="small" @click="sensitive = !sensitive"><el-icon><component :is="sensitive ? EyeOff24Regular : Eye24Regular" /></el-icon></el-button>
                      <el-button text size="small" @click="copyText(String(row[1]))"><el-icon><Copy24Regular /></el-icon></el-button>
                    </template>
                  </span>
                </div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">音频端口</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ device?.audio_port ?? '—' }}</span></div>
                <div class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5"><span class="text-gray-500 dark:text-gray-400">数据端口</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ device?.data_port ?? '—' }}</span></div>
              </div>
            </div>
            <div>
              <div class="font-semibold text-gray-700 dark:text-gray-200 mb-2">队列与通话</div>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-1.5 text-sm">
                <div v-for="row in [
                  ['任务', device?.tasks], ['命令', device?.commands],
                  ['通话总数', device?.calls?.total], ['通话中', device?.calls?.active], ['保持', device?.calls?.held],
                  ['拨号', device?.calls?.dialing], ['振铃', device?.calls?.alerting], ['来电', device?.calls?.incoming],
                  ['等待', device?.calls?.waiting], ['释放中', device?.calls?.releasing], ['初始化', device?.calls?.initializing]
                ]" :key="row[0]" class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5">
                  <span class="text-gray-500 dark:text-gray-400">{{ row[0] }}</span>
                  <span class="font-mono text-gray-800 dark:text-gray-200">{{ row[1] ?? '—' }}</span>
                </div>
              </div>
            </div>
          </div>
        </el-tab-pane>
        <el-tab-pane label="蜂窝网络" name="cellular" lazy>
          <div class="space-y-8">
            <CellularCard ref="cellular" />
            <NetworkCard ref="network" @changed="cellular?.load(true); loadDevice()" />
            <SignalChart ref="chart" />
          </div>
        </el-tab-pane>
        <el-tab-pane label="健康检查" name="health">
          <div class="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-5 gap-3 mb-5">
            <div v-for="f in features" :key="f.key" class="ui-panel-muted p-3">
              <div class="flex items-center gap-1.5 mb-1"><StatusLight :tone="f.tone === 'ok' ? 'ok' : f.tone === 'warn' ? 'warn' : 'bad'" size="sm" /><span class="text-xs text-gray-500">{{ f.title }}</span></div>
              <div class="text-sm font-semibold text-gray-900 dark:text-white">{{ f.value }}</div>
              <div class="text-[11px] text-gray-400 break-words">{{ f.detail }}</div>
            </div>
          </div>
          <div class="text-sm space-y-1 text-gray-600 dark:text-gray-300">
            <div>宿主机防火墙巡检：{{ d?.host?.fresh ? '状态有效' : '已过期' }} · 蜂窝上网 {{ d?.host?.wwan_up ? '开启' : '关闭' }} · 看门狗 {{ d?.host?.watchdog_state || '—' }}</div>
            <div>最近巡检：{{ fmtTime(d?.host?.watchdog_checked_at) }} · 检查时间：{{ fmtTime(d?.checked_at) }}</div>
            <div v-for="(e, i) in d?.errors || []" :key="i" class="text-amber-600">{{ e }}</div>
          </div>
        </el-tab-pane>
        <el-tab-pane label="维护" name="repair">
          <div class="max-w-xl space-y-4">
            <p class="text-sm text-gray-600 dark:text-gray-300 leading-relaxed">先检查通话和短信任务，再尝试通道重连、模块重启并等待驻网。正常时只检查；忙碌或状态不明时不重启。蜂窝上网持续关闭。“重启 EC20 模块”会直接执行模块软重启，期间电话短信暂时不可用，通常等待 1–2 分钟；同样遵守任务检查和修复频率限制。</p>
            <p class="text-sm text-gray-500 dark:text-gray-400">每 10 秒刷新；宿主机防火墙与巡检信息每分钟更新。通道就绪表示软件检测通过，实际接打电话、短信送达及外网音频仍需测试。Bark 成功表示推送服务器已接受。</p>
            <RepairPanel />
          </div>
        </el-tab-pane>
        <el-tab-pane label="串口调试" name="console" lazy>
          <AtConsole />
        </el-tab-pane>
        <el-tab-pane label="原始输出" name="raw">
          <div class="flex items-center gap-3 mb-3 flex-wrap">
            <el-select v-model="rawName" class="w-40" @change="loadRaw">
              <el-option v-for="n in rawNames" :key="n.value" :label="n.label" :value="n.value" />
            </el-select>
            <el-button @click="loadRaw" :loading="rawLoading">加载</el-button>
            <el-button @click="copyText(rawData?.output || '')" :disabled="!rawData">复制</el-button>
            <span class="text-xs text-gray-400">{{ rawData?.command }}</span>
          </div>
          <pre v-if="rawData" class="ui-panel-muted p-4 text-xs font-mono whitespace-pre-wrap break-all max-h-[480px] overflow-auto text-gray-700 dark:text-gray-300">{{ rawData.output }}</pre>
          <EmptyState v-else-if="!rawLoading" title="选择输出类型后加载" subtitle="原始 Asterisk CLI 文本，含敏感信息，仅按需查看" />
        </el-tab-pane>
      </el-tabs>
    </template>
  </div>
</template>
