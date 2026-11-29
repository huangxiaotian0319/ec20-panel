<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { apiGet } from '../services/api'
import { chartShape } from '../utils/chart'
import { fmtTime } from '../utils/format'
import { useModemsStore } from '../stores/modems'

const W = 640, H = 150
const modems = useModemsStore()
const hours = ref(24)
const metric = ref('rsrp')
const data = ref<any>(null)
const err = ref('')
const loading = ref(true)
const ranges = [{ value: 6, label: '6 小时' }, { value: 24, label: '24 小时' }, { value: 72, label: '3 天' }, { value: 168, label: '7 天' }, { value: 720, label: '30 天' }]
const metrics = [{ value: 'rsrp', label: 'RSRP', unit: 'dBm' }, { value: 'sinr', label: 'SINR', unit: 'dB' }, { value: 'rsrq', label: 'RSRQ', unit: 'dB' }, { value: 'dbm', label: 'RSSI', unit: 'dBm' }]

async function load() {
  loading.value = true
  try {
    const r = await apiGet(modems.scoped(`/signal?hours=${hours.value}`))
    data.value = r; err.value = ''
    // LTE quality needs the spare AT port; without it only the driver's RSSI is recorded.
    if (!r.points.some((p: any) => p[metric.value] != null) && r.points.some((p: any) => p.dbm != null)) metric.value = 'dbm'
  } catch (e: any) { err.value = e.message } finally { loading.value = false }
}
onMounted(load)
defineExpose({ load })

const unit = computed(() => metrics.find(m => m.value === metric.value)?.unit || '')
const shape = computed(() => data.value ? chartShape(data.value.points, metric.value, data.value.since, data.value.until, W, H, data.value.bucket_seconds) : null)
const ticks = computed(() => {
  const s = shape.value
  if (!s || s.min == null) return []
  return [s.hi, (s.hi + s.lo) / 2, s.lo].map(v => ({ y: s.y(v), label: String(Math.round(v)) }))
})
const hover = ref<{ x: number; t: number; v: number | null; down: boolean } | null>(null)
function onMove(e: MouseEvent) {
  const s = shape.value, pts = data.value?.points
  if (!s || !pts?.length) return
  const box = (e.currentTarget as SVGElement).getBoundingClientRect()
  const px = ((e.clientX - box.left) / box.width) * W
  let best = pts[0]
  for (const p of pts) if (Math.abs(s.x(p.t) - px) < Math.abs(s.x(best.t) - px)) best = p
  hover.value = { x: s.x(best.t), t: best.t, v: best.registered === false ? null : best[metric.value], down: best.registered === false }
}
</script>

<template>
  <div>
    <div class="flex items-center justify-between gap-3 flex-wrap mb-3">
      <div class="font-semibold text-gray-700 dark:text-gray-200">信号历史</div>
      <div class="flex items-center gap-2">
        <el-select v-model="metric" size="small" class="w-24" aria-label="指标"><el-option v-for="m in metrics" :key="m.value" :label="m.label" :value="m.value" /></el-select>
        <el-select v-model="hours" size="small" class="w-24" aria-label="时间范围" @change="load"><el-option v-for="r in ranges" :key="r.value" :label="r.label" :value="r.value" /></el-select>
      </div>
    </div>
    <div v-if="err" class="text-sm text-red-600 dark:text-red-300">{{ err }} <el-button text size="small" @click="load">重试</el-button></div>
    <el-skeleton v-else-if="loading && !data" :rows="3" animated />
    <div v-else-if="!shape || shape.min == null" class="ui-panel-muted p-6 text-center text-sm text-gray-400">这段时间还没有信号记录（每分钟记录一次）</div>
    <template v-else>
      <div class="flex">
        <div class="relative w-9 shrink-0 text-[10px] text-gray-400 font-mono" :style="{ height: '150px' }">
          <span v-for="t in ticks" :key="t.y" class="absolute right-1.5 -translate-y-1/2" :style="{ top: (t.y / H * 100) + '%' }">{{ t.label }}</span>
        </div>
        <svg class="signal-chart flex-1 min-w-0" :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" style="height: 150px" role="img" :aria-label="`信号历史 ${metric}`" @mousemove="onMove" @mouseleave="hover = null">
          <line v-for="t in ticks" :key="t.y" x1="0" :x2="W" :y1="t.y" :y2="t.y" class="signal-grid" vector-effect="non-scaling-stroke" />
          <rect v-for="(g, i) in shape.gaps" :key="'g' + i" :x="g.x" y="0" :width="g.width" :height="H" class="signal-gap" />
          <path v-for="(d, i) in shape.area" :key="'a' + i" :d="d" class="signal-area" />
          <path v-for="(d, i) in shape.lines" :key="'l' + i" :d="d" class="signal-line" vector-effect="non-scaling-stroke" />
          <line v-if="hover" :x1="hover.x" :x2="hover.x" y1="0" :y2="H" class="signal-cursor" vector-effect="non-scaling-stroke" />
        </svg>
      </div>
      <div class="flex justify-between text-[11px] text-gray-400 mt-1 pl-9 font-mono"><span>{{ fmtTime(data.since) }}</span><span>{{ fmtTime(data.until) }}</span></div>
      <div class="flex flex-wrap gap-x-5 gap-y-1 text-xs text-gray-500 dark:text-gray-400 mt-2 pl-9">
        <template v-if="hover"><span class="text-gray-800 dark:text-gray-200 font-semibold">{{ fmtTime(hover.t) }}：{{ hover.down ? '未驻网' : hover.v != null ? hover.v + ' ' + unit : '无读数' }}</span></template>
        <template v-else>
          <span>当前 <b class="text-gray-800 dark:text-gray-200">{{ shape.last }} {{ unit }}</b></span>
          <span>平均 {{ shape.avg }}</span><span>最低 {{ shape.min }}</span><span>最高 {{ shape.max }}</span>
          <span v-if="shape.gaps.length" class="text-red-500 dark:text-red-300">红色区域：未驻网或无读数</span>
        </template>
      </div>
    </template>
  </div>
</template>
