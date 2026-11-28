<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { apiGet, apiPost } from '../services/api'
import { fmtDateTime, formatDuration } from '../utils/format'
import PageHeader from '../components/PageHeader.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import { LockClosed24Regular, Add24Regular, Delete24Regular, Send24Regular, Eye24Regular, EyeOff24Regular } from '@vicons/fluent'

const router = useRouter()
const auth = useAuthStore()

// ---- 安全：修改密码 ----
const pw = ref({ current: '', next: '', confirm: '' })
const pwSaving = ref(false)
async function changePassword() {
  if (pw.value.next.length < 12 || pw.value.next.length > 80) { ElMessage.error('新密码须为 12–80 个字符'); return }
  if (pw.value.next !== pw.value.confirm) { ElMessage.error('两次输入的新密码不一致'); return }
  pwSaving.value = true
  try {
    await auth.changePassword(pw.value.current, pw.value.next, pw.value.confirm)
    ElMessage.success('密码已修改，请重新登录')
    router.push('/login')
  } catch (e: any) { ElMessage.error(e.message) } finally { pwSaving.value = false }
}

// ---- Bark 推送 ----
interface BarkTarget { id?: string; name: string; url: string; enabled: boolean }
const bark = ref<{ targets: BarkTarget[]; limit: number } | null>(null)
const barkDraft = ref<BarkTarget[]>([])
const barkLoading = ref(true)
const barkErr = ref('')
const barkSaving = ref(false)
const testing = ref(false)
const testResults = ref<any[] | null>(null)
const showUrls = ref<Record<number, boolean>>({})

const dirty = computed(() => JSON.stringify(barkDraft.value.map(t => ({ name: t.name, url: t.url, enabled: t.enabled }))) !==
  JSON.stringify((bark.value?.targets || []).map(t => ({ name: t.name, url: t.url, enabled: t.enabled }))))

async function loadBark() {
  barkLoading.value = true; barkErr.value = ''
  try {
    const r = await apiGet('/bark')
    bark.value = r
    barkDraft.value = (r.targets || []).map((t: any) => ({ id: t.id, name: t.name, url: t.url, enabled: !!t.enabled }))
    testResults.value = null
  } catch (e: any) { barkErr.value = e.message }
  finally { barkLoading.value = false }
}
function addTarget() {
  if (barkDraft.value.length >= (bark.value?.limit || 10)) { ElMessage.warning(`最多 ${bark.value?.limit || 10} 个地址`); return }
  barkDraft.value.push({ name: '', url: '', enabled: true })
}
function removeTarget(i: number) { barkDraft.value.splice(i, 1) }
async function saveBark() {
  const targets = barkDraft.value.filter(t => t.name.trim() || t.url.trim())
  for (const t of targets) {
    if (!t.url.trim().startsWith('http')) { ElMessage.error(`「${t.name || '未命名'}」的地址须以 http 开头`); return }
  }
  barkSaving.value = true
  try {
    const r = await apiPost('/bark', { targets: targets.map(t => ({ name: t.name.trim(), url: t.url.trim(), enabled: !!t.enabled })) })
    bark.value = r
    barkDraft.value = (r.targets || []).map((t: any) => ({ id: t.id, name: t.name, url: t.url, enabled: !!t.enabled }))
    testResults.value = null
    ElMessage.success('已保存')
  } catch (e: any) { ElMessage.error(e.message) } finally { barkSaving.value = false }
}
async function discardBark() {
  const ok = await ElMessageBox.confirm('放弃未保存的修改？', '提示', { confirmButtonText: '放弃', cancelButtonText: '取消', type: 'warning' }).then(() => true).catch(() => false)
  if (ok) await loadBark()
}
async function testBark(id?: string) {
  if (dirty.value) { ElMessage.warning('请先保存修改后再测试'); return }
  if (!bark.value?.targets?.length) { ElMessage.warning('暂无已保存的推送地址'); return }
  testing.value = true; testResults.value = null
  try {
    const r = await apiPost('/sms/bark-test', id ? { id } : {})
    testResults.value = r.results || []
    ElMessage[r.failed ? 'warning' : 'success'](`测试完成：成功 ${r.sent}，失败 ${r.failed}`)
  } catch (e: any) { ElMessage.error(e.message) } finally { testing.value = false }
}

// ---- 系统信息 ----
const sys = ref<any>(null)
const sysErr = ref('')
async function loadSys() {
  try { sys.value = await apiGet('/system'); sysErr.value = '' } catch (e: any) { sysErr.value = e.message }
}
const sysRows = computed(() => {
  const s = sys.value
  if (!s) return []
  return [
    ['面板版本', s.panel_version], ['Python', s.python_version], ['Asterisk', s.asterisk_version || '未响应'],
    ['运行时长', s.uptime_seconds != null ? formatDuration(s.uptime_seconds) : '—'],
    ['配置加载', s.reload_seconds != null ? formatDuration(s.reload_seconds) : '—'],
    ['服务器时间', fmtDateTime(s.server_time)],
    ['SIP 内网', s.sip?.lan_host || '—'], ['SIP 公网', (s.sip?.public_host || '—') + (s.sip?.public_host ? '（需 IPv6）' : '')],
    ['SIP 端口 / 传输', `${s.sip?.port || '—'} / ${s.sip?.transport || '—'}`],
    ['回声测试', s.sip?.echo || '—'], ['RTP 端口', s.sip?.rtp || '—']
  ]
})

onMounted(() => { loadBark(); loadSys() })
</script>

<template>
  <div>
    <PageHeader title="设置" subtitle="安全、推送与系统信息" />
    <div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
      <!-- 安全 -->
      <div class="ui-card p-5">
        <h3 class="font-bold text-gray-900 dark:text-white mb-1 flex items-center gap-2"><el-icon class="text-gray-400"><LockClosed24Regular /></el-icon>安全</h3>
        <p class="text-xs text-gray-400 mb-4">修改此网页的登录密码，用户名和 SIP 分机密码保持不变。新密码须为 12–80 个字符。</p>
        <el-form label-width="90px" class="max-w-md">
          <el-form-item label="当前密码"><el-input v-model="pw.current" type="password" show-password /></el-form-item>
          <el-form-item label="新密码"><el-input v-model="pw.next" type="password" show-password placeholder="12–80 个字符" /></el-form-item>
          <el-form-item label="确认新密码"><el-input v-model="pw.confirm" type="password" show-password /></el-form-item>
          <el-form-item><el-button type="primary" :loading="pwSaving" @click="changePassword">修改密码</el-button></el-form-item>
        </el-form>
      </div>

      <!-- 系统信息 -->
      <div class="ui-card p-5">
        <h3 class="font-bold text-gray-900 dark:text-white mb-4">系统信息</h3>
        <div v-if="sysErr" class="text-sm text-red-500">{{ sysErr }}</div>
        <ListSkeleton v-else-if="!sys" :rows="6" />
        <div v-else class="space-y-1.5 text-sm">
          <div v-for="row in sysRows" :key="row[0]" class="flex justify-between py-1 border-b border-gray-50 dark:border-white/5">
            <span class="text-gray-500 dark:text-gray-400">{{ row[0] }}</span>
            <span class="font-mono text-gray-800 dark:text-gray-200 text-right">{{ row[1] }}</span>
          </div>
        </div>
      </div>

      <!-- Bark 推送 -->
      <div class="ui-card p-5 xl:col-span-2">
        <div class="flex items-center justify-between mb-1 flex-wrap gap-2">
          <h3 class="font-bold text-gray-900 dark:text-white">Bark 推送</h3>
          <div class="flex gap-2">
            <el-button size="small" :disabled="dirty" :loading="testing" @click="testBark()"><el-icon class="mr-1"><Send24Regular /></el-icon>测试全部</el-button>
            <el-button v-if="dirty" size="small" @click="discardBark">放弃修改</el-button>
            <el-button size="small" type="primary" :disabled="!dirty" :loading="barkSaving" @click="saveBark">保存</el-button>
          </div>
        </div>
        <p class="text-xs text-gray-400 mb-4">新短信会推送到所有已启用的地址，最多 {{ bark?.limit || 10 }} 个。修改后先保存，再发送测试通知；未启用推送时，短信仍保存在收件箱。</p>
        <ListSkeleton v-if="barkLoading" :rows="3" />
        <ErrorState v-else-if="barkErr" :message="barkErr" @retry="loadBark" />
        <template v-else>
          <div class="space-y-3">
            <div v-for="(t, i) in barkDraft" :key="i" class="ui-panel-muted p-3 flex items-center gap-3 flex-wrap">
              <el-input v-model="t.name" placeholder="名称（如 iPhone）" class="w-40" maxlength="40" />
              <el-input v-model="t.url" :type="showUrls[i] ? 'text' : 'password'" placeholder="https://api.day.app/KEY" class="flex-1 min-w-[220px] font-mono" maxlength="512" />
              <el-button text size="small" @click="showUrls[i] = !showUrls[i]"><el-icon><component :is="showUrls[i] ? EyeOff24Regular : Eye24Regular" /></el-icon></el-button>
              <el-switch v-model="t.enabled" active-text="启用" />
              <el-button v-if="t.id" text size="small" type="primary" :disabled="dirty || testing" @click="testBark(t.id)">测试</el-button>
              <el-button text size="small" type="danger" @click="removeTarget(i)"><el-icon><Delete24Regular /></el-icon></el-button>
            </div>
            <el-button v-if="barkDraft.length < (bark?.limit || 10)" @click="addTarget"><el-icon class="mr-1"><Add24Regular /></el-icon>添加 Bark 地址</el-button>
            <div v-if="!barkDraft.length" class="text-sm text-gray-400 py-4 text-center">暂无推送地址，短信仍会保存在收件箱。</div>
          </div>
          <div v-if="testResults?.length" class="mt-4 space-y-1.5">
            <div v-for="r in testResults" :key="r.id" class="flex items-center gap-2 text-sm">
              <span :class="r.ok ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-500'">{{ r.ok ? '✓' : '✗' }}</span>
              <span class="font-medium text-gray-700 dark:text-gray-200">{{ r.name }}</span>
              <span class="text-xs text-gray-400">{{ r.ok ? '推送成功' : r.error || '推送失败' }}</span>
            </div>
          </div>
        </template>
      </div>



      <!-- 关于 -->
      <div class="ui-card p-5">
        <h3 class="font-bold text-gray-900 dark:text-white mb-3">关于</h3>
        <p class="text-sm text-gray-600 dark:text-gray-300 leading-relaxed mb-3">EC20 Panel 是面向 Quectel EC20 4G 模组的家庭电话与短信网关管理面板：SIP 分机接入、SIM 卡短信收发、Bark 推送与自动巡检修复。配置持久保存，分机操作直接同步到 Asterisk。公网管理请使用 HTTPS 地址。</p>
        <p class="text-xs text-gray-400 leading-relaxed">界面与交互设计参考了开源项目 VoHive（PolyForm Noncommercial 1.0.0），本项目为个人非商业用途。</p>
      </div>
    </div>
  </div>
</template>
