<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { apiGet } from '../services/api'
import { maskMiddle, fmtTime } from '../utils/format'
import { copyText } from '../utils/clipboard'
import { cellStateLabel, rsrpLevel, sinrLevel } from '../utils/labels'
import { useModemsStore } from '../stores/modems'
import StatusLight from './StatusLight.vue'
import { Eye24Regular, EyeOff24Regular, Copy24Regular } from '@vicons/fluent'

const modems = useModemsStore()
const data = ref<any>(null)
const err = ref('')
const loading = ref(true)
const showIccid = ref(false)
async function load(fresh = false) {
  loading.value = true
  try { data.value = await apiGet(modems.scoped('/cellular' + (fresh ? '?fresh=1' : ''))); err.value = '' } catch (e: any) { err.value = e.message } finally { loading.value = false }
}
onMounted(() => load())
defineExpose({ load })

const c = computed(() => data.value || {})
const rsrp = computed(() => rsrpLevel(c.value.signal?.rsrp))
const sinr = computed(() => sinrLevel(c.value.signal?.sinr))
const quality = computed(() => [
  { label: 'RSRP', value: c.value.signal?.rsrp, unit: 'dBm', hint: rsrp.value.text, tone: rsrp.value.tone, note: '参考信号功率' },
  { label: 'SINR', value: c.value.signal?.sinr, unit: 'dB', hint: sinr.value.text, tone: sinr.value.tone, note: '信噪比' },
  { label: 'RSRQ', value: c.value.signal?.rsrq, unit: 'dB', hint: '', tone: 'off', note: '参考信号质量' },
  { label: 'RSSI', value: c.value.signal?.rssi, unit: 'dBm', hint: '', tone: 'off', note: '总接收功率' }
])
const dataActive = computed(() => (c.value.contexts || []).filter((x: any) => x.active && !['ims', 'sos'].includes(String(x.apn).toLowerCase())))
const rows = computed(() => {
  const n = c.value.network, cell = c.value.cell || {}
  return [
    ['网络制式', n ? n.act : '无服务'],
    ['频段 / 频点', n ? `${n.band} / ${n.channel ?? '—'}` : '—'],
    ['运营商', c.value.operator ? `${c.value.operator.name}（${n?.plmn || '—'}）` : n?.plmn || '—'],
    ['小区状态', cellStateLabel(cell.state)],
    ['带宽', cell.bandwidth_mhz ? cell.bandwidth_mhz + ' MHz' : '—'],
    ['基站 / 扇区', cell.enb != null ? `${cell.enb} / ${cell.sector}` : '—'],
    ['PCI', cell.pci ?? '—'],
    ['TAC', cell.tac ? `${parseInt(cell.tac, 16)}（0x${cell.tac}）` : '—'],
    ['搜网模式', c.value.scan_mode || '—'],
    ['模组温度', c.value.temperature != null ? c.value.temperature + ' °C' : '—'],
    ['固件版本', c.value.firmware || '—']
  ]
})
</script>

<template>
  <div>
    <div v-if="err" class="text-sm text-red-600 dark:text-red-300 mb-3">{{ err }} <el-button text size="small" @click="load(true)">重试</el-button></div>
    <el-skeleton v-if="loading && !data" :rows="5" animated />
    <div v-else-if="data && !data.available" class="ui-panel-muted p-6 text-sm text-gray-500 dark:text-gray-400">
      <div class="font-semibold text-gray-700 dark:text-gray-200 mb-1">蜂窝详情不可用</div>
      <div>{{ data.reason }}</div>
      <div class="mt-2 text-xs">这些信息通过模组的第二个 AT 口读取，不经过电话通道。备用 AT 口在“模组”页里选择；有的型号没有这个口。</div>
    </div>
    <template v-else-if="data">
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-5">
        <div v-for="q in quality" :key="q.label" class="ui-panel-muted p-3">
          <div class="flex items-center gap-1.5 text-xs text-gray-500 dark:text-gray-400"><StatusLight :tone="q.tone as any" size="sm" />{{ q.label }}<span class="text-gray-400">· {{ q.note }}</span></div>
          <div class="mt-1 text-lg font-bold text-gray-900 dark:text-white font-mono">{{ q.value ?? '—' }}<span v-if="q.value != null" class="text-xs font-normal text-gray-400 ml-1">{{ q.unit }}</span></div>
          <div class="text-[11px] text-gray-400 h-4">{{ q.hint }}</div>
        </div>
      </div>
      <div class="flex flex-wrap gap-2 mb-4">
        <el-tag :type="c.ims?.volte ? 'success' : 'warning'" effect="plain">VoLTE {{ c.ims?.volte ? '已就绪' : c.ims ? '未就绪' : '未知' }}</el-tag>
        <el-tag :type="c.sim?.ready ? 'success' : 'danger'" effect="plain">SIM {{ c.sim?.ready ? '就绪' : c.sim?.inserted === false ? '未插卡' : '未就绪' }}</el-tag>
        <el-tag type="info" effect="plain">蜂窝数据 {{ dataActive.length ? '已连接' + (dataActive.some((x: any) => x.apn) ? '：' + dataActive.map((x: any) => x.apn).filter(Boolean).join('、') : '') : '未连接' }}</el-tag>
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-1.5 text-sm">
        <div v-for="r in rows" :key="r[0]" class="flex justify-between gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">{{ r[0] }}</span><span class="font-mono text-gray-800 dark:text-gray-200 text-right break-all">{{ r[1] }}</span>
        </div>
        <div class="flex justify-between gap-3 py-1 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">ICCID</span>
          <span class="flex items-center gap-1.5 min-w-0">
            <span class="font-mono text-gray-800 dark:text-gray-200 truncate">{{ c.sim?.iccid ? (showIccid ? c.sim.iccid : maskMiddle(c.sim.iccid)) : '—' }}</span>
            <template v-if="c.sim?.iccid">
              <el-button text size="small" :aria-label="showIccid ? '隐藏 ICCID' : '显示 ICCID'" @click="showIccid = !showIccid"><el-icon><component :is="showIccid ? EyeOff24Regular : Eye24Regular" /></el-icon></el-button>
              <el-button text size="small" aria-label="复制 ICCID" @click="copyText(c.sim.iccid)"><el-icon><Copy24Regular /></el-icon></el-button>
            </template>
          </span>
        </div>
      </div>
      <div class="text-xs text-gray-400 mt-3">读取时间 {{ fmtTime(c.checked_at) }} · 来自备用 AT 口 {{ c.port }}，只做查询<span v-if="c.errors?.length"> · {{ c.errors.length }} 项读取失败</span><span v-if="c.busy"> · 备用 AT 口正忙（扫描网络或 eSIM 操作），显示的是上一次读到的内容</span></div>
    </template>
  </div>
</template>
