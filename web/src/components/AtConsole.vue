<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { apiPost } from '../services/api'
import { copyText } from '../utils/clipboard'
import { useModemsStore } from '../stores/modems'

interface Entry { command: string; lines: string[]; ok: boolean; note: string }
const QUICK = ['ATI', 'AT+CSQ', 'AT+CPIN?', 'AT+COPS?', 'AT+CEREG?', 'AT+QNWINFO', 'AT+QENG="servingcell"', 'AT+CGDCONT?', 'AT+CGACT?', 'AT+QCFG="nwscanmode"']
const modems = useModemsStore()
const text = ref('')
const timeout = ref(10)
const busy = ref(false)
const log = ref<Entry[]>([])
const out = ref<HTMLElement | null>(null)
// commands typed in this visit, for the up and down keys; nothing is stored
const typed: string[] = []
let cursor = 0

async function run(command = text.value) {
  command = command.trim()
  if (!command || busy.value) return
  busy.value = true
  if (typed[typed.length - 1] !== command) typed.push(command)
  cursor = typed.length
  try {
    const r = await apiPost('/modem/at', modems.body({ command, timeout: timeout.value }))
    log.value.push({ command: r.command, lines: r.lines, ok: r.ok, note: `${r.ms} ms` })
    text.value = ''
  } catch (e: any) {
    log.value.push({ command, lines: [], ok: false, note: e.message })
  } finally {
    busy.value = false
    if (log.value.length > 200) log.value.splice(0, log.value.length - 200)
    await nextTick()
    if (out.value) out.value.scrollTop = out.value.scrollHeight
  }
}
function recall(step: number) {
  if (!typed.length) return
  cursor = Math.min(typed.length, Math.max(0, cursor + step))
  text.value = typed[cursor] ?? ''
}
const transcript = () => log.value.map(e => [`> ${e.command}`, ...e.lines, ...(e.lines.length ? [] : [e.note])].join('\n')).join('\n\n')
</script>

<template>
  <div data-testid="at-console">
    <p class="text-sm text-gray-600 dark:text-gray-300 leading-relaxed mb-3">直接向模组发送一条 AT 命令并查看应答。命令走模组的备用 AT 口，不经过电话通道。有通话或短信任务时只能发以 ? 结尾的查询命令。</p>
    <div class="flex items-center gap-2 flex-wrap mb-2">
      <el-input v-model="text" class="!w-full sm:!w-96 font-mono" placeholder="AT+CSQ" maxlength="202" :disabled="busy" aria-label="AT 命令" data-testid="at-input"
        @keydown.enter.prevent="run()" @keydown.up.prevent="recall(-1)" @keydown.down.prevent="recall(1)" />
      <el-select v-model="timeout" class="!w-28" aria-label="等待时间">
        <el-option label="等 10 秒" :value="10" /><el-option label="等 45 秒" :value="45" />
      </el-select>
      <el-button type="primary" :loading="busy" :disabled="!text.trim()" data-testid="at-send" @click="run()">发送</el-button>
      <el-button :disabled="!log.length" @click="copyText(transcript())">复制</el-button>
      <el-button :disabled="!log.length || busy" @click="log = []">清空</el-button>
    </div>
    <div class="flex flex-wrap gap-1.5 mb-3">
      <el-button v-for="q in QUICK" :key="q" size="small" text bg :disabled="busy" class="!ml-0 font-mono" @click="run(q)">{{ q }}</el-button>
    </div>
    <div ref="out" class="ui-panel-muted p-4 text-xs font-mono h-[360px] overflow-auto text-gray-700 dark:text-gray-300" data-testid="at-output">
      <div v-if="!log.length" class="text-gray-400 font-sans text-sm">还没有发送命令。可以直接点上面的常用命令。</div>
      <div v-for="(e, i) in log" :key="i" class="mb-3 at-entry">
        <div class="text-indigo-600 dark:text-indigo-300">&gt; {{ e.command }} <span class="text-gray-400 font-sans">· {{ e.lines.length ? e.note : '未发送或没有应答' }}</span></div>
        <div v-for="(l, j) in e.lines" :key="j" class="whitespace-pre-wrap break-all" :class="j === e.lines.length - 1 && !e.ok ? 'text-red-600 dark:text-red-300' : ''">{{ l }}</div>
        <div v-if="!e.lines.length" class="text-red-600 dark:text-red-300 font-sans">{{ e.note }}</div>
      </div>
    </div>
    <ul class="text-xs text-gray-400 mt-3 space-y-1 list-disc pl-4 leading-relaxed">
      <li>一次一条 AT+ 开头的命令（另外支持 AT、ATI、AT&amp;V）。扫描和选择运营商请用“蜂窝网络”里的网络选择。</li>
      <li>不执行会关机、进入刷机模式、恢复出厂、改写模组标识或校准数据、设置 SIM 卡锁、改变 USB 模式，或让串口停在等待输入状态的命令。</li>
      <li>写入类命令会直接改变模组的设置，有的重启后仍然保留。应答里可能有 IMEI、IMSI 等标识；记录只在这个页面里，离开后清空，服务器不保存。</li>
    </ul>
  </div>
</template>
