<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { usePolling } from '../composables/usePolling'
import { useSmsSender, type SmsSendOutcome } from '../composables/useSmsSender'
import { apiGet, apiPost } from '../services/api'
import { fmtTime, fmtDate } from '../utils/format'
import { validateSmsNumber, validateSmsBody } from '../utils/validate'
import { estimateSms } from '../utils/sms'
import { isThreadUnread, deleteThrough } from '../utils/threads'
import { smsStatusLabel, barkStatusLabel } from '../utils/labels'
import { threadKey, seenKeyFor } from '../utils/modems'
import { useModemsStore } from '../stores/modems'
import ModemTag from '../components/ModemTag.vue'
import ModemFilter from '../components/ModemFilter.vue'
import PageHeader from '../components/PageHeader.vue'
import ErrorState from '../components/ErrorState.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import EmptyState from '../components/EmptyState.vue'
import { ArrowLeft24Regular, Search24Regular, Add24Regular, Send24Regular, Delete24Regular, ArrowDownload24Regular } from '@vicons/fluent'
import { copyText } from '../utils/clipboard'
import { Refresh } from '@element-plus/icons-vue'

const route = useRoute()
const modems = useModemsStore()
const data = ref<any>(null)
const err = ref('')
const loading = ref(true)
const threads = ref<any[]>([])
// A conversation is a number on one modem: the same number on two SIM cards is two conversations.
const activeNumber = ref('')
const activeDevice = ref('')
const activeReplyTo = ref('')
const filterDevice = ref('')   // '' = conversations of every modem
const messages = ref<any[]>([])
const msgLoading = ref(false)
const msgErr = ref('')
const hasMore = ref(false)
const search = ref('')
const showNew = ref(false)
const newForm = ref({ number: '', body: '', device: '' })
const text = ref('')
const sender = useSmsSender()
const confirming = ref(false)
const busy = computed(() => confirming.value || sender.sending.value)
const conversationPane = ref(false)
const scrollEl = ref<HTMLElement | null>(null)
const wasAtBottom = ref(true)
const seenKey = (t: any) => seenKeyFor(t.device, t.number)
function seen(t: any) { try { return Number(localStorage.getItem(seenKey(t)) || 0) } catch { return 0 } }
function markSeen(t: any) {
  const last = messages.value.at(-1)
  if (document.hidden || !last || t?.last?.id !== last.id) return
  try { localStorage.setItem(seenKey(t), String(last.created)) } catch { /* ignore */ }
}
const unread = computed(() => {
  const m = new Map<string, boolean>()
  for (const t of threads.value) m.set(threadKey(t), isThreadUnread(t, seen(t)))
  return m
})
const isActive = (t: any) => !!activeNumber.value && t.number === activeNumber.value && (t.device || '') === activeDevice.value
const findActive = () => threads.value.find(isActive)
let selection = 0
let listRequest = 0
let messageRequest = 0

async function loadThreads(silent = false) {
  const request = ++listRequest
  if (!silent) loading.value = true
  try {
    const r = await apiGet('/sms/threads?limit=1000' + (filterDevice.value ? `&device=${filterDevice.value}` : ''))
    if (request !== listRequest) return false
    threads.value = r.threads || []; data.value = r; err.value = ''
    const cur = findActive()
    const last = messages.value.at(-1)
    if (cur && !msgLoading.value) {
      if (cur.last.id !== last?.id || cur.last.status !== last.status || cur.last.detail !== last.detail ||
          messages.value.slice(-50).some(m => ['sending', 'queued', 'submitted', 'unknown'].includes(m.status))) {
        await loadMessages('latest')
      } else markSeen(cur)
    }
    return request === listRequest
  } catch (e: any) {
    if (request === listRequest) err.value = e.message
    return false
  } finally { if (request === listRequest) loading.value = false }
}
async function loadMessages(mode: 'replace' | 'older' | 'latest' = 'replace') {
  const number = activeNumber.value, device = activeDevice.value
  if (!number || !device) return
  const request = ++messageRequest
  const query = new URLSearchParams({ number, device, limit: '50' })
  const oldest = messages.value[0]
  if (mode === 'older' && oldest) {
    query.set('before', String(oldest.created))
    if (oldest.cursor) query.set('before_cursor', String(oldest.cursor))
  }
  msgLoading.value = true; msgErr.value = ''
  try {
    const r = await apiGet(`/sms/messages?${query}`)
    if (request !== messageRequest) return
    if (r.device !== device || r.messages.some((m: any) => m.device !== device)) throw new Error('短信所属模组不一致，请刷新会话')
    if (mode === 'older') {
      messages.value = [...r.messages, ...messages.value]
      hasMore.value = !!r.has_more
    } else {
      // Preserve loaded history only when the two pages overlap; never join across a gap.
      const overlap = mode === 'latest' && r.has_more ? messages.value.findIndex(m => m.id === r.messages[0]?.id) : -1
      if (overlap >= 0) messages.value = [...messages.value.slice(0, overlap), ...r.messages]
      else { messages.value = r.messages; hasMore.value = !!r.has_more }
      activeNumber.value = r.number
      markSeen(findActive())
      void scrollBottomIfNeeded()
    }
  } catch (e: any) { if (request === messageRequest) msgErr.value = e.message }
  finally { if (request === messageRequest) msgLoading.value = false }
}
/** Open the conversation with `n` on modem `device`; without a modem, the newest conversation with that number. */
async function selectThread(n: string, device?: string) {
  const t = threads.value.find(x => (x.number === n || x.reply_to === n) && (!device || x.device === device))
  if (!t || !isActive(t)) closeThread()
  activeNumber.value = t?.number || n
  activeDevice.value = t?.device || device || modems.defaultId
  activeReplyTo.value = t?.reply_to || n
  conversationPane.value = true
  await loadMessages()
}
usePolling(async () => { await loadThreads(true) }, 10000, { enabled: () => !loading.value })

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return threads.value
  return threads.value.filter(t => t.number.includes(q) || (t.last?.body || '').toLowerCase().includes(q))
})
const activeThread = computed(() => findActive())
// Sending goes through the modem of the conversation, which has to be in service.
const activeLabel = computed(() => (activeDevice.value && (modems.labels[activeDevice.value] || activeDevice.value)) || '')
const isEnabled = (device: string) => modems.enabled.some(m => m.id === device)
const canSendHere = computed(() => activeThread.value?.device_active !== false && isEnabled(activeDevice.value))
const pendingHere = computed(() => {
  const p = sender.pending.value
  if (p?.device !== activeDevice.value || p.number !== activeReplyTo.value) return null
  // Never offer a second paid submission while the first one is still in flight or has been accepted.
  return messages.value.some(m => m.id === p.id && m.status === 'unknown') ? p : null
})
function onFilter() {
  closeThread()
  threads.value = []
  const current = selection
  void loadThreads().then(ok => {
    const first = threads.value[0]
    if (ok && current === selection && first) void selectThread(first.number, first.device)
  })
}

function onScroll() {
  const el = scrollEl.value
  if (!el) return
  wasAtBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 40
}
async function scrollBottomIfNeeded() {
  await nextTick()
  const el = scrollEl.value
  if (el && wasAtBottom.value) el.scrollTop = el.scrollHeight
}
function statusType(s: string) {
  return ({ received: 'success', sending: 'warning', queued: 'warning', submitted: 'success', delivered: 'success', failed: 'danger', delivery_failed: 'danger', unknown: 'info' } as Record<string, string>)[s] || 'info'
}
function dayLabel(ts?: number) {
  if (!ts) return ''
  const t = new Date(); t.setHours(0, 0, 0, 0)
  const day = new Date(ts * 1000); day.setHours(0, 0, 0, 0)
  const diff = Math.round((t.getTime() - day.getTime()) / 86400000)
  if (diff === 0) return '今天'
  if (diff === 1) return '昨天'
  return fmtDate(ts)
}
function shouldShowDay(i: number) {
  if (i === 0) return true
  const a = messages.value[i - 1]?.created, b = messages.value[i]?.created
  return !a || !b || dayLabel(a) !== dayLabel(b)
}

const seg = computed(() => estimateSms(text.value))
const charCount = computed(() => [...text.value].length)
const canSend = computed(() => !busy.value && canSendHere.value && !!activeReplyTo.value && !!text.value.trim() && !validateSmsBody(text.value) && charCount.value <= 500)

async function confirmSend(number: string, device: string) {
  if (busy.value || !isEnabled(device)) return false
  const sim = modems.list.length > 1 ? `「${modems.labels[device] || device}」的 SIM 卡` : 'SIM 卡'
  confirming.value = true
  try {
    await ElMessageBox.confirm(`确认使用 ${sim}向 ${number} 发送短信？长短信可能按多条计费。`, '发送短信', { confirmButtonText: '发送', cancelButtonText: '取消', type: 'info' })
    return isEnabled(device)
  } catch { return false } finally { confirming.value = false }
}
function present(out: SmsSendOutcome) {
  if (out.error) { ElMessage.error((out.message || '发送失败') + '；请先检查发送记录，避免重复发送'); return }
  const st = out.status
  const detail = out.detail || ''
  if (st === 'submitted' || st === 'delivered') ElMessage.success(detail || '已提交发送')
  else if (st === 'queued') ElMessage.warning(detail || '已进入队列')
  else if (st === 'failed' || st === 'delivery_failed') ElMessage.error(detail || '发送失败')
  else ElMessage.warning(detail || '发送结果待核对，请先检查发送记录')
}
async function send(retry = false) {
  const pending = retry ? pendingHere.value : null
  if (retry ? !pending || !canSendHere.value : !canSend.value) return
  const number = activeReplyTo.value, device = activeDevice.value, current = selection
  const body = pending?.body ?? text.value.trim()
  const numErr = validateSmsNumber(number)
  if (numErr) { ElMessage.error(numErr); return }
  const bodyErr = validateSmsBody(body)
  if (bodyErr) { ElMessage.error(bodyErr); return }
  if (!(await confirmSend(number, device)) || current !== selection) return
  if (pending && pending !== pendingHere.value) return
  const out = await sender.deliver(number, body, device)
  present(out)
  if (current === selection && text.value.trim() === body && !sender.draft.value?.body) text.value = ''
  await loadThreads(true)
}
function onKeydown(e: Event | KeyboardEvent) {
  const ke = e as KeyboardEvent
  if (ke.key === 'Enter' && !ke.shiftKey && !ke.isComposing) { ke.preventDefault(); void send() }
}
const deleting = ref(false)
function closeThread() {
  selection++; messageRequest++
  msgLoading.value = false; msgErr.value = ''; wasAtBottom.value = true
  activeNumber.value = ''; activeDevice.value = ''; activeReplyTo.value = ''; messages.value = []; hasMore.value = false
  text.value = ''; conversationPane.value = false
}
async function deleteMessage(m: any) {
  if (deleting.value || m.status === 'sending') return
  const current = selection
  const ok = await ElMessageBox.confirm('删除这条短信？删除后无法恢复。', '删除短信',
    { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }).then(() => true).catch(() => false)
  if (!ok || current !== selection) return
  deleting.value = true
  try {
    const r = await apiPost('/sms/delete', { ids: [m.id] })
    if (r?.skipped > 0) { ElMessage.warning('这条短信正在提交，暂时不能删除'); return }
    if (current === selection) messages.value = messages.value.filter(x => x.id !== m.id)
    ElMessage.success('已删除')
    if (await loadThreads(true) && current === selection && !findActive()) closeThread()
  } catch (e: any) { ElMessage.error(e?.message || '删除失败') } finally { deleting.value = false }
}
async function deleteThread() {
  if (deleting.value || !activeNumber.value || !activeDevice.value) return
  const current = selection
  const target = { number: activeNumber.value, device: activeDevice.value, through: deleteThrough(activeThread.value, messages.value) }
  const count = activeThread.value?.count ?? messages.value.length
  const ok = await ElMessageBox.confirm(`删除与 ${activeNumber.value} 的全部 ${count} 条短信？删除后无法恢复。`, '删除会话',
    { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }).then(() => true).catch(() => false)
  if (!ok || current !== selection) return
  deleting.value = true
  try {
    const r = await apiPost('/sms/delete', target)
    let msg = `已删除 ${r?.deleted ?? 0} 条短信`
    if (r?.skipped > 0) msg += `，${r.skipped} 条正在提交的短信未删除`
    ElMessage.success(msg)
    if (!await loadThreads(true) || current !== selection) return
    if (findActive()) await loadMessages()
    else closeThread()
  } catch (e: any) { ElMessage.error(e?.message || '删除失败') } finally { deleting.value = false }
}

async function createConversation() {
  if (busy.value) return
  const numErr = validateSmsNumber(newForm.value.number)
  if (numErr) { ElMessage.error(numErr); return }
  const bodyErr = validateSmsBody(newForm.value.body)
  if (bodyErr) { ElMessage.error(bodyErr); return }
  const { number, body, device } = newForm.value
  const current = selection
  if (!isEnabled(device)) { ElMessage.error('请选择启用的模组'); return }
  if (!(await confirmSend(number.trim(), device)) || !showNew.value) return
  const out = await sender.deliver(number.trim(), body, device)
  present(out)
  if (!['submitted', 'queued', 'delivered'].includes(out.status || '')) {
    await loadThreads(true)
    return
  }
  showNew.value = false
  newForm.value = { number: '', body: '', device: '' }
  if (current === selection && filterDevice.value && filterDevice.value !== device) filterDevice.value = ''
  if (!await loadThreads(true) || current !== selection) return
  const hit = threads.value.find(t => t.device === device && t.last?.id === out.id)
  await selectThread(hit?.number || number.trim(), device)
}
async function openRoute() {
  const q = route.query.number, dev = route.query.device
  if (typeof q !== 'string' || !q) return
  const device = typeof dev === 'string' && dev ? dev : undefined
  if (filterDevice.value && device && filterDevice.value !== device) {
    filterDevice.value = ''
    void loadThreads()
  }
  await selectThread(q, device || filterDevice.value || undefined)
}
onMounted(async () => {
  if (!await loadThreads() || activeNumber.value) return
  if (route.query.number) await openRoute()
  else if (threads.value.length) await selectThread(threads.value[0].number, threads.value[0].device)
})
watch([() => route.query.number, () => route.query.device], openRoute)
function openNew() {
  if (!newForm.value.body && !newForm.value.number) newForm.value.device = modems.currentId
  showNew.value = true
}
</script>

<template>
  <div>
    <PageHeader title="短信" subtitle="EC20 SIM 卡短信收发与会话记录">
      <template #actions>
        <ModemFilter v-model="filterDevice" :extra="threads.map(t => t.device)" @change="onFilter" />
        <a :href="'/api/sms/export.csv' + (filterDevice ? `?device=${filterDevice}` : '')" download class="inline-flex"><el-button><el-icon class="mr-1"><ArrowDownload24Regular /></el-icon>导出 CSV</el-button></a>
        <el-button @click="loadThreads()" :loading="loading"><el-icon class="mr-1"><Refresh /></el-icon>刷新</el-button>
      </template>
    </PageHeader>
    <div v-if="err" class="mb-4"><ErrorState :message="err" @retry="loadThreads" /></div>
    <div v-if="data?.health && (!data.health.connected || !data.health.bark_configured)" class="ui-panel-muted p-3 mb-4 text-sm text-amber-700 dark:text-amber-300">
      <span v-if="!data.health.connected">短信控制连接中，发送暂不可用。</span>
      <span v-if="!data.health.bark_configured">Bark 推送未配置。</span>
    </div>
    <ListSkeleton v-if="loading && !data" />
    <div v-else class="ui-card overflow-hidden flex" style="height: calc(100vh - 190px); min-height: 480px">
      <div class="w-full sm:w-80 border-r border-gray-100 dark:border-white/5 flex flex-col" :class="conversationPane ? 'hidden sm:flex' : 'flex'">
        <div class="p-3 border-b border-gray-100 dark:border-white/5">
          <el-input v-model="search" size="small" placeholder="搜索号码或内容" clearable><template #prefix><el-icon><Search24Regular /></el-icon></template></el-input>
        </div>
        <div class="flex-1 overflow-y-auto">
          <EmptyState v-if="!filtered.length" title="暂无会话" subtitle="收到短信后会显示在这里" />
          <div v-for="t in filtered" :key="threadKey(t)" class="sms-thread px-3 py-2.5 cursor-pointer flex items-center gap-3 border-b border-gray-50 dark:border-white/5 hover:bg-gray-50 dark:hover:bg-white/5" :class="isActive(t) ? 'bg-primary-500/10' : ''" @click="selectThread(t.number, t.device)">
            <div class="w-9 h-9 rounded-xl bg-primary-500/10 flex items-center justify-center text-primary-600 dark:text-primary-300 text-xs font-bold shrink-0">{{ t.number.slice(-4) }}</div>
            <div class="flex-1 min-w-0">
              <div class="flex items-center gap-2 min-w-0"><span class="text-sm font-semibold text-gray-800 dark:text-gray-200 truncate">{{ t.number }}</span><ModemTag :device="t.device" :label="t.device_label" class="shrink-0" /><span v-if="unread.get(threadKey(t))" class="w-2 h-2 rounded-full bg-primary-500 inline-block shrink-0"></span></div>
              <div class="text-xs text-gray-500 dark:text-gray-400 truncate">{{ t.last?.body || '' }}</div>
            </div>
            <div class="text-[11px] text-gray-400 shrink-0">{{ fmtTime(t.last?.created) }}</div>
          </div>
        </div>
        <div class="p-3 border-t border-gray-100 dark:border-white/5">
          <div v-if="data?.thread_total > threads.length" class="text-[11px] text-gray-400 mb-2 text-center">仅显示最近 {{ threads.length }} 个会话（共 {{ data.thread_total }} 个）</div>
          <el-button class="w-full" :disabled="busy || !modems.loaded" @click="openNew"><el-icon class="mr-1"><Add24Regular /></el-icon>新建短信</el-button>
        </div>
      </div>
      <div class="flex-1 flex flex-col min-w-0" :class="!conversationPane ? 'hidden sm:flex' : 'flex'">
        <div v-if="!activeNumber" class="flex-1 flex items-center justify-center"><EmptyState title="选择一个会话" subtitle="从左侧选择号码查看短信" /></div>
        <template v-else>
          <div class="px-4 py-3 border-b border-gray-100 dark:border-white/5 flex items-center gap-3">
            <el-button text size="small" class="sm:hidden" @click="conversationPane = false"><el-icon><ArrowLeft24Regular /></el-icon></el-button>
            <div class="font-bold text-gray-900 dark:text-white">{{ activeNumber }}</div>
            <ModemTag :device="activeDevice" :label="activeThread?.device_label" />
            <span class="text-xs text-gray-400">{{ activeThread?.count || messages.length }} 条</span>
            <el-button text type="danger" size="small" class="ml-auto" :disabled="deleting || !messages.length" :title="'删除会话'" aria-label="删除会话" @click="deleteThread"><el-icon class="mr-1 sm:mr-1.5"><Delete24Regular /></el-icon><span class="hidden sm:inline">删除会话</span></el-button>
          </div>
          <div v-if="msgErr" class="p-3"><ErrorState :message="msgErr" @retry="loadMessages()" /></div>
          <div ref="scrollEl" class="flex-1 overflow-y-auto p-4 space-y-1" @scroll="onScroll">
            <div v-if="hasMore" class="text-center pb-2"><el-button text size="small" @click="loadMessages('older')" :loading="msgLoading">加载更多</el-button></div>
            <template v-for="(m, i) in messages" :key="m.id">
              <div v-if="shouldShowDay(i)" class="text-center text-xs text-gray-400 py-2">{{ dayLabel(m.created) }}</div>
              <div class="sms-msg flex mb-2" :class="m.direction === 'out' ? 'justify-end' : 'justify-start'">
                <div class="max-w-[75%]">
                  <div class="px-3.5 py-2 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap break-words" :class="m.direction === 'out' ? 'sms-bubble-out rounded-br-md' : 'sms-bubble-in rounded-bl-md'">{{ m.body }}</div>
                  <div class="flex items-center gap-2 mt-1 text-[11px] text-gray-400" :class="m.direction === 'out' ? 'justify-end' : ''">
                    <span>{{ fmtTime(m.created) }}</span>
                    <el-tag v-if="m.direction === 'out'" size="small" :type="statusType(m.status) as any">{{ smsStatusLabel(m.status) }}</el-tag>
                    <span v-if="m.direction === 'in' && m.bark_status" class="text-gray-400">Bark {{ barkStatusLabel(m.bark_status) }}</span>
                    <button v-if="m.code" type="button" class="sms-code" :title="'复制验证码 ' + m.code" @click="copyText(m.code, '验证码已复制')">复制验证码 {{ m.code }}</button>
                    <button v-if="m.status !== 'sending'" type="button" class="sms-msg-delete text-gray-400 hover:text-red-500 transition-colors" :disabled="deleting" @click="deleteMessage(m)">删除</button>
                  </div>
                  <div v-if="m.detail" class="text-[11px] text-gray-400 mt-0.5" :class="m.direction === 'out' ? 'text-right' : ''">{{ m.detail }}</div>
                </div>
              </div>
            </template>
          </div>
          <div v-if="pendingHere" class="border-t border-amber-200 dark:border-amber-500/20 bg-amber-50/60 dark:bg-amber-500/10 px-4 py-2.5">
            <div class="text-sm text-amber-800 dark:text-amber-200">{{ pendingHere.detail || '发送结果待核对' }}</div>
            <div class="text-xs text-amber-700 dark:text-amber-300 mt-0.5">重试沿用原发送编号。放弃后再发送会按新短信提交，可能重复计费。</div>
            <div class="flex gap-2 mt-2">
              <el-button size="small" type="warning" plain :disabled="busy || !canSendHere" @click="send(true)">重试原请求</el-button>
              <el-button size="small" text :disabled="busy" @click="sender.discard()">放弃原请求</el-button>
            </div>
          </div>
          <div class="border-t border-gray-100 dark:border-white/5 p-3">
            <div v-if="!canSendHere" class="text-xs text-amber-700 dark:text-amber-300 mb-2">这个会话所属的模组（{{ activeLabel }}）已停用或已移除，不能从这里发送。可以用“新建短信”改用其他模组。</div>
            <div class="flex items-end gap-2">
              <el-input v-model="text" type="textarea" :rows="2" resize="none" placeholder="输入短信内容，Enter 发送" @keydown="onKeydown" :maxlength="500" :disabled="!canSendHere" />
              <el-button type="primary" :disabled="!canSend" :loading="sender.sending.value" @click="send()" class="shrink-0"><el-icon class="mr-1"><Send24Regular /></el-icon>发送</el-button>
            </div>
            <div class="flex justify-between text-[11px] text-gray-400 mt-1.5 px-0.5">
              <span>{{ charCount }} / 500 字 · 约 {{ seg.min === seg.max ? seg.min : seg.min + '–' + seg.max }} 条（按运营商计费）</span>
              <span class="hidden sm:inline">{{ modems.list.length > 1 && activeLabel ? `使用「${activeLabel}」的 SIM 卡发送` : '使用 SIM 卡发送' }}</span>
            </div>
          </div>
        </template>
      </div>
    </div>

    <el-dialog v-model="showNew" title="新建短信" width="440px" class="glass-modal">
      <el-form label-width="70px" :disabled="busy">
        <el-form-item v-if="modems.multiple || !isEnabled(newForm.device)" label="模组">
          <el-select v-model="newForm.device" class="w-full" aria-label="发送模组" data-testid="sms-new-modem">
            <el-option v-for="m in modems.enabled" :key="m.id" :label="m.label" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="号码"><el-input v-model="newForm.number" placeholder="+8613800138000" /></el-form-item>
        <el-form-item label="内容"><el-input v-model="newForm.body" type="textarea" :rows="4" maxlength="500" placeholder="短信内容（不支持 emoji）" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showNew = false">取消</el-button>
        <el-button type="primary" :loading="busy" @click="createConversation">发送</el-button>
      </template>
    </el-dialog>
  </div>
</template>
