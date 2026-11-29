<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { usePolling } from '../composables/usePolling'
import { useSmsSender } from '../composables/useSmsSender'
import { draftIdFor } from '../utils/sendDraft'
import { apiPost } from '../services/api'
import { apiGet } from '../services/api'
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
const newSending = ref(false)
const text = ref('')
const sender = useSmsSender()
const scrollEl = ref<HTMLElement | null>(null)
const wasAtBottom = ref(true)
const seenKey = (t: any) => seenKeyFor(t.device, t.number)
function seen(t: any) { try { return Number(localStorage.getItem(seenKey(t)) || 0) } catch { return 0 } }
function markSeen(t: any) { try { localStorage.setItem(seenKey(t), String(Math.floor(Date.now() / 1000))) } catch { /* ignore */ } }
const unread = computed(() => {
  const m = new Map<string, boolean>()
  for (const t of threads.value) m.set(threadKey(t), isThreadUnread(t, seen(t)))
  return m
})
const isActive = (t: any) => !!activeNumber.value && t.number === activeNumber.value && (t.device || '') === activeDevice.value
const findActive = () => threads.value.find(isActive)
// the modem part of a request about the open conversation
const scope = () => (activeDevice.value ? `&device=${activeDevice.value}` : '')

async function loadThreads(silent = false) {
  if (!silent) loading.value = true
  try {
    const r = await apiGet('/sms/threads?limit=1000' + (filterDevice.value ? `&device=${filterDevice.value}` : ''))
    const prevLast = findActive()?.last
    threads.value = r.threads || []; data.value = r; err.value = ''
    const cur = findActive()
    if (cur?.last && (!prevLast || cur.last.id !== prevLast.id || cur.last.status !== prevLast.status)) {
      await mergeLatest()
    }
    if (cur && !document.hidden) markSeen(cur)
  } catch (e: any) { err.value = e.message }
  finally { loading.value = false }
}
async function fetchLatest() {
  const r = await apiGet(`/sms/messages?number=${encodeURIComponent(activeNumber.value)}&limit=50` + scope())
  return r
}
async function mergeLatest() {
  try {
    const r = await fetchLatest()
    const map = new Map(messages.value.map((m: any) => [m.id, m]))
    for (const m of r.messages || []) map.set(m.id, m)
    messages.value = [...map.values()].sort((a: any, b: any) => (a.created || 0) - (b.created || 0))
    hasMore.value = !!r.has_more
    scrollBottomIfNeeded()
  } catch { /* keep old messages */ }
}
async function loadMessages(n: string, before?: number) {
  msgLoading.value = true; msgErr.value = ''
  try {
    const r = await apiGet(`/sms/messages?number=${encodeURIComponent(n)}&limit=50${before ? '&before=' + before : ''}` + scope())
    messages.value = before ? [...r.messages, ...messages.value] : r.messages
    hasMore.value = !!r.has_more
    scrollBottomIfNeeded()
  } catch (e: any) { msgErr.value = e.message } finally { msgLoading.value = false }
}
/** Open the conversation with `n` on modem `device`; without a modem, the newest conversation with that number. */
async function selectThread(n: string, device?: string) {
  const t = threads.value.find(x => x.number === n && (device == null || (x.device || '') === device))
  activeNumber.value = n
  activeDevice.value = t?.device || device || ''
  activeReplyTo.value = t?.reply_to || n
  await loadMessages(n)
  if (t) markSeen(t)
  conversationPane.value = true
}
usePolling(() => loadThreads(true), 10000)

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return threads.value
  return threads.value.filter(t => t.number.includes(q) || (t.last?.body || '').toLowerCase().includes(q))
})
const activeThread = computed(() => findActive())
// Sending goes through the modem of the conversation, which has to be in service.
const activeLabel = computed(() => (activeDevice.value && (modems.labels[activeDevice.value] || activeDevice.value)) || '')
const canSendHere = computed(() => !modems.loaded || !activeDevice.value || modems.enabled.some(m => m.id === activeDevice.value))
const sendDevice = () => (activeDevice.value && (modems.list.length > 1 || activeDevice.value !== modems.defaultId) ? activeDevice.value : undefined)
function onFilter() {
  // another list: nothing is open until the first conversation of that list is loaded (read markers are kept)
  activeNumber.value = ''; activeDevice.value = ''; activeReplyTo.value = ''; messages.value = []; hasMore.value = false; text.value = ''; conversationPane.value = false
  void loadThreads().then(() => { if (threads.value.length) void selectThread(threads.value[0].number, threads.value[0].device) })
}
const conversationPane = ref(false)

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
const canSend = computed(() => !sender.sending.value && canSendHere.value && !!activeReplyTo.value && !!text.value.trim() && !validateSmsBody(text.value) && charCount.value <= 500)

async function confirmSend(number: string, device?: string) {
  const sim = device && modems.list.length > 1 ? `「${modems.labels[device] || device}」的 SIM 卡` : 'SIM 卡'
  return ElMessageBox.confirm(`确认使用 ${sim}向 ${number} 发送短信？长短信可能按多条计费。`, '发送短信', { confirmButtonText: '发送', cancelButtonText: '取消', type: 'info' }).then(() => true).catch(() => false)
}
function present(out: any) {
  if (out.error) { ElMessage.error((out.message || '发送失败') + '；请先检查发送记录，避免重复发送'); return }
  const st = out.status
  const detail = out.detail || ''
  if (st === 'submitted' || st === 'delivered') ElMessage.success(detail || '已提交发送')
  else if (st === 'queued') ElMessage.warning(detail || '已进入队列')
  else if (st === 'failed' || st === 'delivery_failed') ElMessage.error(detail || '发送失败')
  // unknown/sending -> pending block, no toast
}
async function send() {
  if (!canSend.value) return
  const numErr = validateSmsNumber(activeReplyTo.value)
  if (numErr) { ElMessage.error(numErr); return }
  const bodyErr = validateSmsBody(text.value.trim())
  if (bodyErr) { ElMessage.error(bodyErr); return }
  const device = sendDevice()
  if (!(await confirmSend(activeReplyTo.value, device))) return
  const body = text.value.trim()
  const out = await sender.deliver(activeReplyTo.value, body, device)
  text.value = sender.draft.value?.body ?? ''
  present(out)
  if (!out.error) { await loadMessages(activeNumber.value); await loadThreads(true) }
}
async function resendPending() {
  const r = sender.resend()
  if (!r) return
  if (!(await confirmSend(r.number, r.device))) { sender.discard(); return }
  const out = await sender.deliver(r.number, r.body, r.device)
  text.value = sender.draft.value?.body ?? ''
  present(out)
  if (!out.error) { if (activeNumber.value === r.number || threads.value.some(t => t.reply_to === r.number)) { await loadMessages(activeNumber.value); await loadThreads(true) } }
}
function onKeydown(e: Event | KeyboardEvent) {
  const ke = e as KeyboardEvent
  if (ke.key === 'Enter' && !ke.shiftKey) { ke.preventDefault(); void send() }
}
const deleting = ref(false)
function closeThread() {
  if (activeNumber.value) { try { localStorage.removeItem(seenKeyFor(activeDevice.value, activeNumber.value)) } catch { /* ignore */ } }
  activeNumber.value = ''; activeDevice.value = ''; activeReplyTo.value = ''; messages.value = []; hasMore.value = false
  text.value = ''; conversationPane.value = false
}
async function deleteMessage(m: any) {
  if (deleting.value || m.status === 'sending') return
  const ok = await ElMessageBox.confirm('删除这条短信？删除后无法恢复。', '删除短信',
    { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }).then(() => true).catch(() => false)
  if (!ok) return
  deleting.value = true
  try {
    const r = await apiPost('/sms/delete', { ids: [m.id] })
    if (r?.skipped > 0) { ElMessage.warning('这条短信正在提交，暂时不能删除'); return }
    messages.value = messages.value.filter(x => x.id !== m.id)
    ElMessage.success('已删除')
    await loadThreads(true)
    if (activeNumber.value && !findActive()) closeThread()
  } catch (e: any) { ElMessage.error(e?.message || '删除失败') } finally { deleting.value = false }
}
async function deleteThread() {
  if (deleting.value || !activeNumber.value) return
  const count = activeThread.value?.count ?? messages.value.length
  const ok = await ElMessageBox.confirm(`删除与 ${activeNumber.value} 的全部 ${count} 条短信？删除后无法恢复。`, '删除会话',
    { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning', confirmButtonClass: 'el-button--danger' }).then(() => true).catch(() => false)
  if (!ok) return
  deleting.value = true
  try {
    const r = await apiPost('/sms/delete', { number: activeNumber.value, through: deleteThrough(activeThread.value, messages.value), ...(activeDevice.value ? { device: activeDevice.value } : {}) })
    let msg = `已删除 ${r?.deleted ?? 0} 条短信`
    if (r?.skipped > 0) msg += `，${r.skipped} 条正在提交的短信未删除`
    ElMessage.success(msg)
    await loadThreads(true)
    if (findActive()) await loadMessages(activeNumber.value)
    else closeThread()
  } catch (e: any) { ElMessage.error(e?.message || '删除失败') } finally { deleting.value = false }
}

async function createConversation() {
  const numErr = validateSmsNumber(newForm.value.number)
  if (numErr) { ElMessage.error(numErr); return }
  const bodyErr = validateSmsBody(newForm.value.body)
  if (bodyErr) { ElMessage.error(bodyErr); return }
  const num = newForm.value.number.trim(), body = newForm.value.body
  const device = modems.multiple ? (newForm.value.device || modems.currentId) : undefined
  if (!(await confirmSend(num, device))) return
  newSending.value = true
  try {
    const r = await apiPost('/sms/send', { id: draftIdFor(null, num, body, device), number: num, body, ...(device ? { device } : {}) })
    ElMessage.success(r?.detail || '已提交发送')
    showNew.value = false
    newForm.value = { number: '', body: '', device: '' }
    if (filterDevice.value && device && filterDevice.value !== device) filterDevice.value = ''
    await loadThreads(true)
    const hit = threads.value.find(t => t.last?.id === r?.id)
    if (hit) await selectThread(hit.number, hit.device)
  } catch (e: any) { ElMessage.error((e?.message || '发送失败') + '；请先检查发送记录，避免重复发送') } finally { newSending.value = false }
}
onMounted(async () => {
  await loadThreads()
  const q = route.query.number, dev = typeof route.query.device === 'string' && route.query.device ? route.query.device : undefined
  if (typeof q === 'string' && q) await selectThread(q, dev)
  else if (threads.value.length) await selectThread(threads.value[0].number, threads.value[0].device)
})
watch(() => route.query.number, async (q) => { if (typeof q === 'string' && q && q !== activeNumber.value) await selectThread(q, typeof route.query.device === 'string' && route.query.device ? route.query.device : undefined) })
function openNew() { newForm.value.device = modems.currentId; showNew.value = true }
</script>

<template>
  <div>
    <PageHeader title="短信" subtitle="EC20 SIM 卡短信收发与会话记录">
      <template #actions>
        <ModemFilter v-model="filterDevice" :extra="threads.map(t => t.device)" @change="onFilter" />
        <a href="/api/sms/export.csv" download class="inline-flex"><el-button><el-icon class="mr-1"><ArrowDownload24Regular /></el-icon>导出 CSV</el-button></a>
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
          <el-button class="w-full" @click="openNew"><el-icon class="mr-1"><Add24Regular /></el-icon>新建短信</el-button>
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
            <el-button text type="danger" size="small" class="ml-auto" :disabled="deleting" :title="'删除会话'" aria-label="删除会话" @click="deleteThread"><el-icon class="mr-1 sm:mr-1.5"><Delete24Regular /></el-icon><span class="hidden sm:inline">删除会话</span></el-button>
          </div>
          <div v-if="msgErr" class="p-3"><ErrorState :message="msgErr" @retry="loadMessages(activeNumber)" /></div>
          <div ref="scrollEl" class="flex-1 overflow-y-auto p-4 space-y-1" @scroll="onScroll">
            <div v-if="hasMore" class="text-center pb-2"><el-button text size="small" @click="loadMessages(activeNumber, messages[0]?.created)" :loading="msgLoading">加载更多</el-button></div>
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
          <div v-if="sender.pending.value" class="border-t border-amber-200 dark:border-amber-500/20 bg-amber-50/60 dark:bg-amber-500/10 px-4 py-2.5">
            <div class="text-sm text-amber-800 dark:text-amber-200">{{ sender.pending.value.detail || '发送结果待核对' }}</div>
            <div class="text-xs text-amber-700 dark:text-amber-300 mt-0.5">请先在会话中核对；确认未送达后可点击“重新发送”</div>
            <div class="flex gap-2 mt-2">
              <el-button size="small" type="warning" plain @click="resendPending">重新发送</el-button>
              <el-button size="small" text @click="sender.discard()">放弃</el-button>
            </div>
          </div>
          <div class="border-t border-gray-100 dark:border-white/5 p-3">
            <div v-if="!canSendHere" class="text-xs text-amber-700 dark:text-amber-300 mb-2">这个会话所属的模组（{{ activeLabel }}）已停用或已移除，不能从这里发送。可以用“新建短信”改用其他模组。</div>
            <div class="flex items-end gap-2">
              <el-input v-model="text" type="textarea" :rows="2" resize="none" placeholder="输入短信内容，Enter 发送" @keydown="onKeydown" :maxlength="500" :disabled="!canSendHere" />
              <el-button type="primary" :disabled="!canSend" :loading="sender.sending.value" @click="send" class="shrink-0"><el-icon class="mr-1"><Send24Regular /></el-icon>发送</el-button>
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
      <el-form label-width="70px">
        <el-form-item v-if="modems.multiple" label="模组">
          <el-select v-model="newForm.device" class="w-full" aria-label="发送模组" data-testid="sms-new-modem">
            <el-option v-for="m in modems.enabled" :key="m.id" :label="m.label" :value="m.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="号码"><el-input v-model="newForm.number" placeholder="+8613800138000" /></el-form-item>
        <el-form-item label="内容"><el-input v-model="newForm.body" type="textarea" :rows="4" maxlength="500" placeholder="短信内容（不支持 emoji）" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showNew = false">取消</el-button>
        <el-button type="primary" :loading="newSending" @click="createConversation">发送</el-button>
      </template>
    </el-dialog>
  </div>
</template>
