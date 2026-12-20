<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { usePolling } from '../composables/usePolling'
import { apiGet } from '../services/api'
import { useModemsStore, type Modem, type DetectedModem } from '../stores/modems'
import { portsProblem, ringText } from '../utils/modems'
import { modemStateLabel, providerLabel, registrationLabel } from '../utils/labels'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import StatusLight from '../components/StatusLight.vue'
import SignalBars from '../components/SignalBars.vue'
import { Add24Regular, Edit24Regular, Delete24Regular, Info24Regular, Star24Regular, ArrowRight24Regular } from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const router = useRouter()
const modems = useModemsStore()
const extensions = ref<{ number: string; name: string; line: string; line_chosen: boolean }[]>([])
async function load() {
  await modems.refresh()
  try { extensions.value = (await apiGet('/extensions')).extensions || [] } catch { /* the ring and line columns stay as they were */ }
}
usePolling(load, 8000)

const busy = ref('')
const canAdd = computed(() => modems.list.length < modems.limit)
function tone(m: Modem) {
  if (!m.enabled) return 'off'
  if (m.problem || !m.live) return 'bad'
  return m.live.ready ? 'ok' : m.live.registered ? 'warn' : 'bad'
}
function summary(m: Modem) {
  if (!m.enabled) return '已停用：不接电话、不收发短信'
  if (m.problem) return m.problem
  if (!m.live) return '驱动还没有报告这块模组的状态'
  return `${modemStateLabel(m.live.state)} · ${providerLabel(m.live.provider)} · ${registrationLabel(m.live.registration)}`
}
// extensions that dial out through a modem: the ones that chose it, and for the default modem everyone else
const dialers = (m: Modem) => extensions.value.filter(e => e.line === m.id).map(e => e.number + (e.line_chosen ? '' : '（默认）'))
const portText = (m: Modem, role: 'data' | 'audio' | 'side') => m[role] == null ? '未选择' : `接口 ${m[role]}` + (m.plugged ? (m.ports[role] ? '' : '（不可用）') : '')

// ---- add / edit dialog
const dlg = ref(false)
const target = ref<Modem | null>(null)          // editing this modem ...
const found = ref<DetectedModem | null>(null)   // ... or adding this detected one
const form = ref({ name: '', ringAll: true, ring: [] as string[], data: null as number | null, audio: null as number | null, side: null as number | null })
const formErr = ref('')
const saving = ref(false)
const interfaces = computed(() => (target.value ? target.value.interfaces : found.value?.interfaces) || [])
const knownModel = computed(() => (target.value ? !!target.value.model : !!found.value?.known))
const showPorts = ref(false)

function openAdd(d: DetectedModem) {
  target.value = null; found.value = d
  form.value = { name: '', ringAll: true, ring: [], ...d.suggestion }
  showPorts.value = !d.known; formErr.value = ''; dlg.value = true
}
function openEdit(m: Modem) {
  target.value = m; found.value = null
  form.value = { name: m.name, ringAll: m.ring == null, ring: m.ring ? [...m.ring] : [], data: m.data, audio: m.audio, side: m.side }
  showPorts.value = false; formErr.value = ''; dlg.value = true
}
async function save() {
  const name = form.value.name.trim()
  if ([...name].length > 20) { formErr.value = '名称最长 20 个字符'; return }
  const body: Record<string, unknown> = { name, ring: form.value.ringAll ? null : form.value.ring }
  // ports are only sent when the modem is plugged in and they were looked at: the driver has to reconnect for them
  const withPorts = found.value ? true : !!target.value?.plugged && showPorts.value &&
    (form.value.data !== target.value.data || form.value.audio !== target.value.audio || form.value.side !== target.value.side)
  if (withPorts) {
    const bad = portsProblem(form.value, interfaces.value)
    if (bad) { formErr.value = bad; showPorts.value = true; return }
    Object.assign(body, { data: form.value.data, audio: form.value.audio, side: form.value.side })
  }
  formErr.value = ''; saving.value = true
  try {
    if (found.value) await modems.change('add', { usb: found.value.usb, ...body })
    else await modems.change('update', { id: target.value!.id, ...body })
    ElMessage.success(found.value ? '模组已添加，正在连接' : '已保存')
    dlg.value = false
    await load()
  } catch (e: any) { formErr.value = e?.message || '保存失败' } finally { saving.value = false }
}

async function run(m: Modem, key: string, action: 'update' | 'delete', body: Record<string, unknown>, done: string) {
  busy.value = m.id + key
  try { await modems.change(action, { id: m.id, ...body }); ElMessage.success(done); await load() }
  catch (e: any) { ElMessage.error(e?.message || '操作失败') } finally { busy.value = '' }
}
const ask = (text: string, title: string, button: string, danger = false) =>
  ElMessageBox.confirm(text, title, { confirmButtonText: button, cancelButtonText: '取消', type: 'warning', ...(danger ? { confirmButtonClass: 'el-button--danger' } : {}) }).then(() => true).catch(() => false)

async function toggle(m: Modem) {
  if (m.enabled && !(await ask(`停用「${m.label}」？这块模组不再接电话和收发短信；用它外呼的分机改走默认模组。它的短信和通话记录会保留。`, '停用模组', '停用'))) return
  await run(m, 'toggle', 'update', { enabled: !m.enabled }, m.enabled ? '已停用' : '已启用，正在连接')
}
async function makeDefault(m: Modem) {
  if (!(await ask(`把「${m.label}」设为默认模组？没有单独选择外呼线路的分机改用它拨出，页面和通知默认显示它。`, '设为默认', '设为默认'))) return
  await run(m, 'default', 'update', { default: true }, '已设为默认模组')
}
async function remove(m: Modem) {
  if (!(await ask(`从列表中移除「${m.label}」？它的短信、通话和事件记录会保留，并标为已移除的模组。模组还插着的话，会重新出现在“检测到的模组”里。`, '移除模组', '移除', true))) return
  await run(m, 'remove', 'delete', {}, '已移除')
}
function view(m: Modem) { modems.select(m.id); void router.push('/device') }
</script>

<template>
  <div>
    <PageHeader title="模组" subtitle="接在路由器上的 4G 模组：每块模组一张 SIM 卡、一条电话线路">
      <template #actions>
        <el-button @click="load()" :loading="modems.loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>
    <div v-if="modems.error && !modems.loaded" class="mb-4"><ErrorState :message="modems.error" @retry="load" /></div>
    <ListSkeleton v-if="!modems.loaded && !modems.error" />
    <template v-else-if="modems.loaded">
      <div class="ui-panel-muted p-3 mb-4 flex items-start gap-2 text-sm text-gray-600 dark:text-gray-300">
        <el-icon class="text-primary-500 mt-0.5 shrink-0"><Info24Regular /></el-icon>
        <span>模组按所插的 USB 口识别，重启或重新上电后不会认错。把一块已配置的模组换到别的 USB 口，需要在这里重新添加；只有一块模组时会自动跟随。每块模组的蜂窝上网都保持关闭。</span>
      </div>

      <div v-if="modems.detected.length" class="ui-card p-5 mb-4 border border-primary-500/30" data-testid="detected">
        <h3 class="font-bold text-gray-900 dark:text-white mb-1">检测到 {{ modems.detected.length }} 块未配置的模组</h3>
        <p class="text-xs text-gray-500 dark:text-gray-400 mb-3">添加后它会有自己的电话线路和短信会话。添加时没有通话进行即可，其他模组不受影响。</p>
        <ul class="divide-y divide-gray-100 dark:divide-white/5">
          <li v-for="d in modems.detected" :key="d.usb" class="py-2.5 flex items-center gap-3 flex-wrap">
            <div class="min-w-0 flex-1">
              <div class="text-sm font-semibold text-gray-800 dark:text-gray-200">{{ d.model || d.product || '未知型号' }} <el-tag v-if="!d.known" size="small" type="warning" effect="plain">未知型号，需手动选择串口</el-tag></div>
              <div class="text-xs text-gray-500 dark:text-gray-400 font-mono">USB 口 {{ d.usb }} · {{ d.usb_id }} · {{ d.interfaces.length }} 个串口</div>
            </div>
            <el-tooltip :disabled="canAdd" :content="`最多管理 ${modems.limit} 块模组`" placement="top">
              <span><el-button type="primary" :disabled="!canAdd" @click="openAdd(d)"><el-icon class="mr-1"><Add24Regular /></el-icon>添加</el-button></span>
            </el-tooltip>
          </li>
        </ul>
      </div>

      <div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <div v-for="m in modems.list" :key="m.id" class="modem-card ui-card p-5" :data-modem="m.id" :class="m.enabled ? '' : 'opacity-70'">
          <div class="flex items-center gap-2 flex-wrap mb-1">
            <StatusLight :tone="tone(m)" />
            <h3 class="font-bold text-gray-900 dark:text-white">{{ m.label }}</h3>
            <el-tag v-if="m.default" size="small" type="success" effect="plain">默认</el-tag>
            <el-tag v-if="!m.enabled" size="small" type="info" effect="plain">已停用</el-tag>
            <el-tag v-if="modems.multiple && m.id === modems.currentId" size="small" effect="plain">顶部当前显示</el-tag>
            <span class="ml-auto"><SignalBars v-if="m.enabled && m.live" :level="m.live.signal.level" :dbm="m.live.signal.dbm" /></span>
          </div>
          <div class="text-sm mb-3" :class="m.enabled && (m.problem || !m.live) ? 'text-amber-700 dark:text-amber-300' : 'text-gray-600 dark:text-gray-300'">{{ summary(m) }}</div>
          <dl class="grid grid-cols-[5.5rem_1fr] gap-x-3 gap-y-1.5 text-sm mb-4">
            <dt class="text-gray-500 dark:text-gray-400">设备</dt>
            <dd class="text-gray-800 dark:text-gray-200 min-w-0 break-words"><span class="font-mono">{{ m.id }}</span> · {{ m.model || (m.plugged ? '未知型号' : '未插入') }}<template v-if="m.usb"> · USB 口 <span class="font-mono">{{ m.usb }}</span></template></dd>
            <dt class="text-gray-500 dark:text-gray-400">来电响铃</dt>
            <dd class="text-gray-800 dark:text-gray-200">{{ ringText(m.ring) }}</dd>
            <dt class="text-gray-500 dark:text-gray-400">外呼分机</dt>
            <dd class="text-gray-800 dark:text-gray-200">{{ !m.enabled ? '—' : dialers(m).length ? dialers(m).join('、') : '没有分机使用这条线路' }}</dd>
            <dt class="text-gray-500 dark:text-gray-400">串口</dt>
            <dd class="text-gray-800 dark:text-gray-200">AT {{ portText(m, 'data') }} · 音频 {{ portText(m, 'audio') }} · 备用 AT {{ portText(m, 'side') }}</dd>
          </dl>
          <div class="flex flex-wrap gap-2">
            <el-button v-if="m.enabled" size="small" @click="view(m)">查看状态<el-icon class="ml-1"><ArrowRight24Regular /></el-icon></el-button>
            <el-button size="small" @click="openEdit(m)"><el-icon class="mr-1"><Edit24Regular /></el-icon>编辑</el-button>
            <el-button v-if="m.enabled && !m.default" size="small" :loading="busy === m.id + 'default'" @click="makeDefault(m)"><el-icon class="mr-1"><Star24Regular /></el-icon>设为默认</el-button>
            <el-tooltip :disabled="!(m.enabled && modems.enabled.length === 1)" content="至少要保留一块启用的模组" placement="top">
              <span><el-button size="small" :type="m.enabled ? 'warning' : 'primary'" plain :disabled="m.enabled && modems.enabled.length === 1" :loading="busy === m.id + 'toggle'" @click="toggle(m)">{{ m.enabled ? '停用' : '启用' }}</el-button></span>
            </el-tooltip>
            <el-button v-if="modems.list.length > 1" size="small" type="danger" plain :disabled="m.enabled && modems.enabled.length === 1" :loading="busy === m.id + 'remove'" @click="remove(m)"><el-icon class="mr-1"><Delete24Regular /></el-icon>移除</el-button>
          </div>
        </div>
      </div>
      <p class="text-xs text-gray-400 mt-4 leading-relaxed">添加、启停、移除模组或调整串口时，所有模组都不能有通话、短信或维护任务；改名称和响铃分机随时可以。自动巡检分别检查每块模组，一块异常时只恢复它自己，不打断其他模组上的通话。</p>
    </template>

    <el-dialog v-model="dlg" :title="found ? '添加模组' : `编辑 ${target?.label || ''}`" width="480px" class="glass-modal">
      <el-form label-width="84px" @submit.prevent>
        <el-form-item label="名称">
          <el-input v-model="form.name" maxlength="20" :placeholder="found ? '如：副卡、工作号（可留空）' : '留空则按顺序命名'" data-testid="modem-name" />
        </el-form-item>
        <el-form-item label="来电响铃">
          <el-radio-group v-model="form.ringAll">
            <el-radio :value="true">全部分机</el-radio>
            <el-radio :value="false">指定分机</el-radio>
          </el-radio-group>
          <div v-if="!form.ringAll" class="w-full mt-1">
            <el-checkbox-group v-model="form.ring">
              <el-checkbox v-for="e in extensions" :key="e.number" :value="e.number">{{ e.number }}<span class="text-gray-400 ml-1">{{ e.name }}</span></el-checkbox>
            </el-checkbox-group>
            <div class="text-xs text-gray-400 leading-snug">这张 SIM 卡来电时只呼叫勾选的分机；一个都不勾则直接挂断。</div>
          </div>
        </el-form-item>
        <el-form-item v-if="found || target?.plugged" label="串口">
          <div class="w-full">
            <el-button v-if="!showPorts" text type="primary" class="!px-0" @click="showPorts = true">{{ knownModel ? '已按型号自动选择，点此调整' : '选择串口' }}</el-button>
            <div v-else class="space-y-2">
              <div v-for="role in ([['data', 'AT 口（电话短信）'], ['audio', '音频口'], ['side', '备用 AT 口']] as const)" :key="role[0]" class="flex items-center gap-2">
                <span class="w-28 text-xs text-gray-500 dark:text-gray-400 shrink-0">{{ role[1] }}</span>
                <el-select v-model="form[role[0]]" class="flex-1" :clearable="role[0] === 'side'" :placeholder="role[0] === 'side' ? '没有（蜂窝详情和 eSIM 不可用）' : '请选择'" :aria-label="role[1]">
                  <el-option v-for="i in interfaces" :key="i" :label="`接口 ${i}`" :value="i" />
                </el-select>
              </div>
              <div class="text-xs text-gray-400 leading-snug">接口号是模组 USB 描述里的串口编号，与 ttyUSB 序号无关。{{ knownModel ? '这个型号的默认值一般不用改。' : '未知型号请查它的手册：AT 口和音频口选错时模组无法连接。' }}</div>
            </div>
          </div>
        </el-form-item>
        <div v-if="formErr" class="text-sm text-red-500 -mt-2 mb-2 pl-[84px]">{{ formErr }}</div>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">{{ found ? '添加' : '保存' }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>
