<script setup lang="ts">
import { computed, ref } from 'vue'
import { usePolling } from '../composables/usePolling'
import { useNow } from '../composables/useNow'
import { apiGet, apiPost } from '../services/api'
import { copyText } from '../utils/clipboard'
import { validateExtension } from '../utils/validate'
import { callStateLabel } from '../utils/labels'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import StatusLight from '../components/StatusLight.vue'
import SipCard from '../components/SipCard.vue'
import { Phone24Regular, Add24Regular, Person24Regular, Key24Regular, Delete24Regular, Edit24Regular, Copy24Regular, Eye24Regular, EyeOff24Regular, Info24Regular } from '@vicons/fluent'
import { Refresh } from '@element-plus/icons-vue'

const ext = ref<any>(null)
const err = ref('')
const loading = ref(true)
async function load() {
  try { ext.value = await apiGet('/extensions'); err.value = '' } catch (e: any) { err.value = e.message } finally { loading.value = false }
}
usePolling(load, 15000)
const items = computed(() => ext.value?.extensions || [])
const calls = computed(() => ext.value?.calls || [])
// outgoing lines = the modems in service; with one modem there is nothing to choose
const lines = computed<{ id: string; label: string; default: boolean }[]>(() => ext.value?.lines || [])
const multiLine = computed(() => lines.value.length > 1)
const defaultLine = computed(() => lines.value.find(l => l.default)?.label || '')
const sip = computed(() => ext.value?.sip || {})
const sysSip = ref<any>(null)
apiGet('/system').then(r => { sysSip.value = r?.sip }).catch(() => {})
const now = useNow(1000)
const isMobile = computed(() => window.innerWidth < 768)
window.addEventListener('resize', () => {})
function callDur(c: any) {
  if (c.duration_seconds == null) return '—'
  const s = Math.max(0, Math.floor(c.duration_seconds + (now.value / 1000 - (ext.value?.checked_at || 0))))
  const m = Math.floor(s / 60), sec = s % 60
  return m ? `${m} 分 ${sec} 秒` : `${sec} 秒`
}

const dlg = ref(false)
const editing = ref<any>(null)
// line: FOLLOW = use the default modem, else the id of the modem this extension always dials out through
const FOLLOW = 'default'
const form = ref({ number: '', name: '', password: '', line: FOLLOW })
const formErr = ref('')
const saving = ref(false)
function openNew() { editing.value = null; form.value = { number: '', name: '', password: '', line: FOLLOW }; formErr.value = ''; dlg.value = true }
function openEdit(e: any) { editing.value = e; form.value = { number: e.number, name: e.name, password: '', line: e.line_chosen ? e.line : FOLLOW }; formErr.value = ''; dlg.value = true }
async function save() {
  const verr = validateExtension({ number: form.value.number, name: form.value.name, password: form.value.password })
  if (verr) { formErr.value = verr; return }
  formErr.value = ''
  saving.value = true
  const isNew = !editing.value
  try {
    const body: Record<string, unknown> = { number: form.value.number.trim(), name: form.value.name.trim(), password: form.value.password || '' }
    if (multiLine.value) body.line = form.value.line === FOLLOW ? null : form.value.line   // not sent with one modem: a stored choice is kept
    const r = await apiPost('/extensions/save', body)
    ElMessage.success('已保存')
    dlg.value = false
    await load()
    if (isNew) openSecret({ number: r?.number || form.value.number.trim() })
  } catch (e: any) { formErr.value = e.message } finally { saving.value = false }
}
async function del(e: any) {
  const ok = await ElMessageBox.confirm(`删除分机 ${e.number}？`, '删除分机', { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' }).then(() => true).catch(() => false)
  if (!ok) return
  try { await apiPost('/extensions/delete', { number: e.number }); ElMessage.success('已删除'); await load() } catch (err: any) { ElMessage.error(err.message) }
}

const secretDlg = ref(false)
const secret = ref<any>(null)
const secretLoading = ref(false)
const showPw = ref(false)
async function openSecret(e: any) {
  secretDlg.value = true; secretLoading.value = true; secret.value = null; showPw.value = false
  try { secret.value = await apiGet(`/extensions/secret?number=${encodeURIComponent(e.number)}`) } catch (err: any) { ElMessage.error(err.message); secretDlg.value = false } finally { secretLoading.value = false }
}
const secretRows = computed(() => {
  if (!secret.value) return []
  const s = sysSip.value || sip.value || {}
  return [
    ['内网服务器', s.lan_host || '—', ''],
    ['外网服务器', s.public_host || '—', s.public_host ? '需 IPv6 网络' : ''],
    ['端口', String(s.port || '—'), ''], ['传输', s.transport || '—', ''],
    ['用户名', secret.value.number, ''], ['认证用户名', secret.value.number, ''],
    ['密码', showPw.value ? secret.value.password : '••••••••••••', '']
  ]
})
</script>

<template>
  <div>
    <PageHeader title="分机" subtitle="SIP 分机配置、注册状态与当前通话">
      <template #actions>
        <el-button @click="load()" :loading="loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
        <el-button type="primary" @click="openNew"><el-icon class="mr-1"><Add24Regular /></el-icon>新增分机</el-button>
      </template>
    </PageHeader>
    <div v-if="err" class="mb-4"><ErrorState :message="err" @retry="load" /></div>
    <ListSkeleton v-if="loading && !ext" />
    <template v-else>
      <div class="ui-panel-muted p-3 mb-4 flex items-start gap-2 text-sm text-gray-600 dark:text-gray-300">
        <el-icon class="text-primary-500 mt-0.5 shrink-0"><Info24Regular /></el-icon>
        <span v-if="multiLine">每块模组的来电呼叫哪些分机，在“模组”页设置；分机拨外线时走自己的外呼线路，没有单独选择的走默认模组（{{ defaultLine }}）。已配置分机号码走内线。先拨 600 检查当前网络的音频，实际通话和双向声音仍需测试。</span>
        <span v-else>来电会同时呼叫所有已配置分机；分机可拨手机号、固话和客服短号；已配置分机号码走内线。先拨 600 检查当前网络的音频，实际通话和双向声音仍需测试。</span>
      </div>

      <div class="ui-card overflow-hidden">
        <EmptyState v-if="!items.length" title="暂无分机" subtitle="点击右上角新增分机" />
        <template v-else>
          <!-- 桌面表格 -->
          <el-table v-if="!isMobile" :data="items" class="w-full">
            <el-table-column label="分机号" width="90"><template #default="{ row }"><span class="font-mono font-bold">{{ row.number }}</span></template></el-table-column>
            <el-table-column label="名称" prop="name" min-width="100" show-overflow-tooltip />
            <el-table-column label="状态" min-width="170">
              <template #default="{ row }">
                <div class="flex items-center gap-2">
                  <StatusLight :tone="row.online ? 'ok' : 'off'" size="sm" />
                  <span class="text-sm">{{ row.state_label }}</span>
                </div>
                <div v-if="row.contacts?.length" class="text-xs text-gray-400 mt-0.5">{{ row.contacts[0].address }}<span v-if="row.contacts[0].rtt_ms != null"> · {{ row.contacts[0].rtt_ms }}ms</span></div>
              </template>
            </el-table-column>
            <el-table-column v-if="multiLine" label="外呼线路" min-width="120">
              <template #default="{ row }"><span class="text-sm">{{ row.line_label }}</span><span v-if="!row.line_chosen" class="text-xs text-gray-400">（默认）</span></template>
            </el-table-column>
            <el-table-column label="操作" width="280" fixed="right">
              <template #default="{ row }">
                <el-button text type="primary" size="small" @click="openSecret(row)"><el-icon class="mr-1"><Key24Regular /></el-icon>连接参数</el-button>
                <el-button text size="small" @click="openEdit(row)"><el-icon class="mr-1"><Edit24Regular /></el-icon>编辑</el-button>
                <el-button text type="danger" size="small" @click="del(row)"><el-icon class="mr-1"><Delete24Regular /></el-icon>删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <!-- 移动卡片 -->
          <div v-else class="divide-y divide-gray-100 dark:divide-white/5">
            <div v-for="row in items" :key="row.number" class="p-4">
              <div class="flex items-center justify-between gap-2 mb-1">
                <div class="flex items-center gap-2 min-w-0"><span class="font-mono font-bold">{{ row.number }}</span><span class="text-sm text-gray-700 dark:text-gray-200 truncate">{{ row.name }}</span></div>
                <StatusLight :tone="row.online ? 'ok' : 'off'" size="sm" />
              </div>
              <div class="text-xs text-gray-500 dark:text-gray-400 mb-2">{{ row.state_label }}<span v-if="row.contacts?.length"> · {{ row.contacts[0].address }}</span><span v-if="multiLine"> · 外呼 {{ row.line_label }}{{ row.line_chosen ? '' : '（默认）' }}</span></div>
              <div class="flex gap-2">
                <el-button text type="primary" size="small" @click="openSecret(row)"><el-icon class="mr-1"><Key24Regular /></el-icon>连接参数</el-button>
                <el-button text size="small" @click="openEdit(row)"><el-icon class="mr-1"><Edit24Regular /></el-icon>编辑</el-button>
                <el-button text type="danger" size="small" @click="del(row)"><el-icon class="mr-1"><Delete24Regular /></el-icon>删除</el-button>
              </div>
            </div>
          </div>
        </template>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4 mt-4">
        <div class="ui-card p-5">
          <h3 class="font-bold text-gray-900 dark:text-white mb-3 flex items-center gap-2"><el-icon class="text-gray-400"><Phone24Regular /></el-icon>当前通话（{{ calls.length }} 路）</h3>
          <div v-if="!calls.length" class="flex items-center gap-2 text-sm text-gray-400"><el-icon><Phone24Regular /></el-icon>当前没有通话</div>
          <div v-else class="space-y-2">
            <div v-for="c in calls" :key="c.channel" class="ui-panel-muted p-3 flex items-center gap-3">
              <el-icon class="text-primary-500 text-lg"><component :is="c.kind === 'mobile' ? Phone24Regular : Person24Regular" /></el-icon>
              <div class="flex-1 min-w-0">
                <div class="text-sm font-semibold text-gray-800 dark:text-gray-200">{{ c.kind === 'mobile' ? (multiLine && c.device_label ? `移动通话 · ${c.device_label}` : 'EC20 移动通话') : `分机 ${c.extension || '—'}` }} <span class="text-xs font-normal text-gray-400">{{ callStateLabel(c.state) || c.state_label }}</span></div>
                <div class="text-xs text-gray-500 dark:text-gray-400 truncate">{{ c.kind === 'mobile' ? `对方号码 ${c.caller_id || '未知'}` : `主叫 ${c.caller_id || '—'}` + (c.exten && c.exten !== 's' ? ` · 拨打 ${c.exten}` : '') }}</div>
              </div>
              <div class="text-sm font-mono text-gray-600 dark:text-gray-300">{{ callDur(c) }}</div>
            </div>
          </div>
        </div>
        <SipCard :sip="sysSip || sip" />
      </div>
    </template>

    <el-dialog v-model="dlg" :title="editing ? `编辑分机 ${editing.number}` : '新增分机'" width="420px" class="glass-modal">
      <el-form label-width="80px">
        <el-form-item label="分机号"><el-input v-model="form.number" :disabled="!!editing" maxlength="6" placeholder="4–6 位数字" /></el-form-item>
        <el-form-item label="名称"><el-input v-model="form.name" maxlength="40" placeholder="如：客厅话机" /></el-form-item>
        <el-form-item label="密码"><el-input v-model="form.password" type="password" show-password maxlength="80" :placeholder="editing ? '留空保持原密码' : '留空自动生成'" /></el-form-item>
        <el-form-item v-if="multiLine" label="外呼线路">
          <el-select v-model="form.line" class="w-full" aria-label="外呼线路" data-testid="ext-line">
            <el-option :label="`跟随默认模组（${defaultLine}）`" :value="FOLLOW" />
            <el-option v-for="l in lines" :key="l.id" :label="l.label" :value="l.id" />
          </el-select>
          <div class="text-xs text-gray-400 mt-1 leading-snug">这台分机拨手机号、固话时使用的 SIM 卡。</div>
        </el-form-item>
        <div v-if="formErr" class="text-sm text-red-500 -mt-2 mb-2 pl-[80px]">{{ formErr }}</div>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="secretDlg" :title="`分机 ${secret?.number || ''} 连接参数`" width="480px" class="glass-modal">
      <div v-if="secretLoading" class="py-8 text-center text-gray-400">加载中…</div>
      <div v-else-if="secret" class="space-y-2 text-sm">
        <div v-for="row in secretRows" :key="row[0]" class="flex justify-between items-center gap-3 py-1.5 border-b border-gray-50 dark:border-white/5">
          <span class="text-gray-500 dark:text-gray-400 shrink-0">{{ row[0] }}<span v-if="row[2]" class="block text-[10px] text-gray-400">{{ row[2] }}</span></span>
          <span class="flex items-center gap-1 min-w-0">
            <span class="font-mono text-gray-800 dark:text-gray-200 truncate">{{ row[1] }}</span>
            <el-button v-if="row[0] === '密码'" text size="small" @click="showPw = !showPw"><el-icon><component :is="showPw ? EyeOff24Regular : Eye24Regular" /></el-icon></el-button>
            <el-button v-if="row[1] !== '—'" text size="small" @click="copyText(String(row[1]))"><el-icon><Copy24Regular /></el-icon></el-button>
          </span>
        </div>
        <div class="text-xs text-gray-400 pt-2">回声测试：拨打 {{ (sysSip || sip)?.echo || '600' }} 检查音频。</div>
      </div>
    </el-dialog>
  </div>
</template>
