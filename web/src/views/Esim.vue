<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { apiGet, apiPost } from '../services/api'
import { maskMiddle, fmtTime } from '../utils/format'
import { esimOperationLabel } from '../utils/labels'
import { copyText } from '../utils/clipboard'
import { useModemsStore } from '../stores/modems'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import StatusLight from '../components/StatusLight.vue'
import { Add24Regular, Copy24Regular, Eye24Regular, EyeOff24Regular, Sim24Regular } from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const router = useRouter()
const modems = useModemsStore()
// every request names the modem this page was opened for (the page is rebuilt when another one is picked)
const device = modems.multiple ? modems.currentId : undefined
const data = ref<any>(null)
const err = ref('')
const loading = ref(true)
const busy = ref('')
const reveal = ref(false)
const showAdd = ref(false)
const form = ref({ activation: '', confirmation: '' })

async function load(fresh = false) {
  loading.value = true
  try { data.value = await apiGet(modems.scoped('/esim' + (fresh ? '?fresh=1' : ''), device)); err.value = '' } catch (e: any) { err.value = e.message } finally { loading.value = false }
}
onMounted(() => load())

const shown = (v?: string | null) => (v ? (reveal.value ? v : maskMiddle(v)) : '—')
const active = computed(() => (data.value?.profiles || []).find((p: any) => p.state === 'enabled'))
const title = (p: any) => p.nickname || p.name || p.provider || '未命名配置'

async function act(key: string, path: string, body: any, done: string) {
  busy.value = key
  try { await apiPost(path, modems.body(body, device)); ElMessage.success(done); await load(true); return true }
  catch (e: any) { ElMessage.error(e.message); return false }
  finally { busy.value = '' }
}
async function afterSwitch() {
  const go = await ElMessageBox.confirm('eUICC 已切换配置。模组要重启后才会用新的号码驻网，电话和短信在重启期间（约 1–2 分钟）不可用。', '需要重启模组', { confirmButtonText: '去设备页重启', cancelButtonText: '稍后', type: 'info' }).then(() => true).catch(() => false)
  if (go) router.push('/device')
}
async function toggle(p: any) {
  const enable = p.state !== 'enabled'
  const text = enable
    ? `启用「${title(p)}」？${active.value ? `当前的「${title(active.value)}」会被停用，` : ''}SIM 卡号码随之改变，正在使用的电话和短信会中断。`
    : `停用「${title(p)}」？停用后没有可用的号码，电话和短信都不可用，直到启用另一个配置。`
  const ok = await ElMessageBox.confirm(text, enable ? '启用配置' : '停用配置', { confirmButtonText: enable ? '启用' : '停用', cancelButtonText: '取消', type: 'warning' }).then(() => true).catch(() => false)
  if (ok && await act(p.iccid, '/esim/profile', { action: enable ? 'enable' : 'disable', iccid: p.iccid }, enable ? '已启用' : '已停用')) await afterSwitch()
}
async function rename(p: any) {
  const r = await ElMessageBox.prompt('只保存在 eUICC 上，方便区分多个配置。', '备注名', { inputValue: p.nickname || '', confirmButtonText: '保存', cancelButtonText: '取消', inputValidator: (v: string) => new TextEncoder().encode(v || '').length <= 64 || '最长 64 字节' }).catch(() => null)
  if (r) await act(p.iccid, '/esim/profile', { action: 'nickname', iccid: p.iccid, nickname: (r as any).value || '' }, '已保存')
}
async function remove(p: any) {
  const ok = await ElMessageBox.confirm(`从 eUICC 删除「${title(p)}」？删除后无法恢复，再次使用需要向运营商重新申请激活码。`, '删除配置', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }).then(() => true).catch(() => false)
  if (ok) await act(p.iccid, '/esim/profile', { action: 'delete', iccid: p.iccid }, '已删除')
}
async function download() {
  const activation = form.value.activation.trim()
  if (!/^LPA:1\$[^$\s]+\$[^\s]*$/.test(activation)) { ElMessage.error('激活码格式不正确，应为 LPA:1$服务器地址$匹配码'); return }
  if (await act('download', '/esim/download', { activation, confirmation: form.value.confirmation.trim() || undefined }, '配置已下载，默认是停用状态')) {
    showAdd.value = false; form.value = { activation: '', confirmation: '' }
  }
}
const notify = (action: string, seq?: number) => act('n' + (seq ?? 'all'), '/esim/notifications', seq == null ? { action } : { action, seq }, action === 'process' ? '已发送给运营商' : '已清除')
</script>

<template>
  <div>
    <PageHeader title="eSIM" :subtitle="(device ? `${modems.labels[device] || device} · ` : '') + '管理 eUICC 上的号码配置：查看、切换、下载、删除'">
      <template #actions>
        <el-button v-if="data?.present" type="primary" @click="showAdd = true"><el-icon class="mr-1"><Add24Regular /></el-icon>下载配置</el-button>
        <el-button @click="load(true)" :loading="loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>
    <div class="ui-panel-muted p-3 mb-4 text-sm text-amber-700 dark:text-amber-300">实验功能：读取卡内信息已在真实的 eSIM 卡上跑通；启用、停用、下载、删除只在模拟器上测过。切换或删除配置会改变 SIM 卡号码，请确认后再操作。</div>
    <div v-if="err" class="mb-4"><ErrorState :message="err" @retry="load(true)" /></div>
    <ListSkeleton v-if="loading && !data" />
    <template v-else-if="data">
      <EmptyState v-if="!data.supported" title="这台设备暂时不能管理 eSIM" :subtitle="data.reason">
        <template #icon><el-icon :size="22"><Sim24Regular /></el-icon></template>
      </EmptyState>
      <EmptyState v-else-if="!data.present" title="没有检测到 eSIM 卡" :subtitle="data.message">
        <template #icon><el-icon :size="22"><Sim24Regular /></el-icon></template>
        <template #actions><span class="text-xs text-gray-400 max-w-md">普通 SIM 卡不受影响，电话和短信照常使用。换上 eSIM 卡（如 5ber、9eSIM、eSTK 等可插拔 eUICC）后，这里会列出卡内的配置。</span></template>
      </EmptyState>
      <div v-else class="grid grid-cols-1 xl:grid-cols-3 gap-4 items-start">
        <div class="xl:col-span-2 space-y-3 min-w-0">
          <EmptyState v-if="!data.profiles.length" title="卡内还没有配置" subtitle="用运营商提供的激活码下载一个">
            <template #actions><el-button type="primary" @click="showAdd = true">下载配置</el-button></template>
          </EmptyState>
          <div v-for="p in data.profiles" :key="p.iccid" class="ui-card p-4 flex items-center gap-4 flex-wrap esim-profile">
            <div class="w-10 h-10 rounded-xl flex items-center justify-center shrink-0" :class="p.state === 'enabled' ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-300' : 'bg-gray-500/10 text-gray-500 dark:text-gray-400'"><el-icon :size="20"><Sim24Regular /></el-icon></div>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="font-bold text-gray-900 dark:text-white">{{ title(p) }}</span>
                <el-tag size="small" :type="p.state === 'enabled' ? 'success' : 'info'" effect="plain">{{ p.state === 'enabled' ? '使用中' : '已停用' }}</el-tag>
              </div>
              <div class="text-xs text-gray-500 dark:text-gray-400 mt-0.5">{{ [p.provider, p.nickname ? p.name : ''].filter(Boolean).join(' · ') || '—' }}</div>
              <div class="text-xs text-gray-400 font-mono mt-0.5">ICCID {{ shown(p.iccid) }}</div>
            </div>
            <div class="flex items-center gap-1 shrink-0">
              <el-button size="small" :type="p.state === 'enabled' ? 'default' : 'primary'" :loading="busy === p.iccid" :disabled="!!busy" @click="toggle(p)">{{ p.state === 'enabled' ? '停用' : '启用' }}</el-button>
              <el-button size="small" text :disabled="!!busy" @click="rename(p)">备注</el-button>
              <el-tooltip :disabled="p.state !== 'enabled'" content="使用中的配置要先停用才能删除" placement="top"><span><el-button size="small" text type="danger" :disabled="!!busy || p.state === 'enabled'" @click="remove(p)">删除</el-button></span></el-tooltip>
            </div>
          </div>
        </div>
        <div class="space-y-4 min-w-0">
          <div class="ui-card p-5">
            <div class="flex items-center justify-between mb-3"><h3 class="font-bold text-gray-900 dark:text-white flex items-center gap-2"><StatusLight tone="ok" />eUICC 芯片</h3>
              <el-button text size="small" :aria-label="reveal ? '隐藏标识' : '显示标识'" @click="reveal = !reveal"><el-icon><component :is="reveal ? EyeOff24Regular : Eye24Regular" /></el-icon></el-button></div>
            <div class="space-y-1.5 text-sm">
              <div class="flex justify-between gap-3"><span class="text-gray-500 dark:text-gray-400 shrink-0">EID</span><span class="flex items-center gap-1 min-w-0"><span class="font-mono text-gray-800 dark:text-gray-200 break-all text-right text-xs">{{ shown(data.eid) }}</span><el-button v-if="data.eid" text size="small" aria-label="复制 EID" @click="copyText(data.eid)"><el-icon><Copy24Regular /></el-icon></el-button></span></div>
              <div class="flex justify-between gap-3"><span class="text-gray-500 dark:text-gray-400">配置数量</span><span class="text-gray-800 dark:text-gray-200">{{ data.profiles.length }}</span></div>
              <div class="flex justify-between gap-3"><span class="text-gray-500 dark:text-gray-400">剩余空间</span><span class="text-gray-800 dark:text-gray-200">{{ data.free_memory != null ? Math.round(data.free_memory / 1024) + ' KB' : '—' }}</span></div>
              <div class="flex justify-between gap-3"><span class="text-gray-500 dark:text-gray-400">芯片固件 / 规范</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ data.firmware || '—' }} / {{ data.sgp22 || '—' }}</span></div>
              <div class="text-xs text-gray-400 pt-1">读取时间 {{ fmtTime(data.checked_at) }}</div>
            </div>
          </div>
          <div class="ui-card p-5">
            <div class="flex items-center justify-between mb-1"><h3 class="font-bold text-gray-900 dark:text-white">待发送的通知</h3>
              <el-button v-if="data.notifications.length" size="small" :loading="busy === 'nall'" :disabled="!!busy" @click="notify('process')">全部发送</el-button></div>
            <p class="text-xs text-gray-500 dark:text-gray-400 mb-3">安装、启用、停用、删除配置后，eUICC 会留下一条要告知运营商的通知。按规范应尽快发送；发送后自动清除。</p>
            <div v-if="!data.notifications.length" class="text-sm text-gray-400 py-2 text-center">没有待发送的通知</div>
            <ul v-else class="divide-y divide-gray-100 dark:divide-white/5">
              <li v-for="n in data.notifications" :key="n.seq" class="py-2 flex items-center justify-between gap-2">
                <div class="min-w-0"><div class="text-sm text-gray-800 dark:text-gray-200">{{ esimOperationLabel(n.operation) }} <span class="text-xs text-gray-400 font-mono">#{{ n.seq }}</span></div><div class="text-[11px] text-gray-400 truncate">{{ n.address }}</div></div>
                <el-button text size="small" :disabled="!!busy" @click="notify('remove', n.seq)">不发送，清除</el-button>
              </li>
            </ul>
          </div>
        </div>
      </div>
    </template>

    <el-dialog v-model="showAdd" title="下载 eSIM 配置" width="480px" class="glass-modal">
      <el-form label-position="top">
        <el-form-item label="激活码"><el-input v-model="form.activation" type="textarea" :rows="3" placeholder="LPA:1$rsp.example.com$XXXX-XXXX" /></el-form-item>
        <el-form-item label="确认码（运营商要求时填写）"><el-input v-model="form.confirmation" placeholder="可留空" /></el-form-item>
      </el-form>
      <p class="text-xs text-gray-500 dark:text-gray-400">激活码就是运营商给的二维码里的文字。下载需要路由器能访问运营商的服务器，通常 1 分钟内完成；下载后的配置默认停用，不影响当前号码。</p>
      <template #footer>
        <el-button @click="showAdd = false" :disabled="busy === 'download'">取消</el-button>
        <el-button type="primary" :loading="busy === 'download'" @click="download">下载</el-button>
      </template>
    </el-dialog>
  </div>
</template>
