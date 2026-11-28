<script setup lang="ts">
import { ref, computed, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { ApiError } from '../services/api'
import { Person24Regular, LockClosed24Regular, ArrowRight24Regular } from '@vicons/fluent'

const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const form = ref({ username: '', password: '', remember: false })
const loading = ref(false)
const error = ref('')
const lockSeconds = ref(0)
let timer: number | null = null

const locked = computed(() => lockSeconds.value > 0)
function tick() {
  if (lockSeconds.value > 0) lockSeconds.value--
  else if (timer != null) { window.clearInterval(timer); timer = null }
}
onUnmounted(() => { if (timer != null) window.clearInterval(timer) })

async function handleLogin() {
  error.value = ''
  if (!form.value.username || !form.value.password) { error.value = '请输入用户名和密码'; return }
  loading.value = true
  try {
    await auth.login(form.value.username, form.value.password, form.value.remember)
    const q = typeof route.query.redirect === 'string' ? route.query.redirect : ''
    router.push(q && q.startsWith('/') ? q : '/')
  } catch (e: any) {
    if (e instanceof ApiError && e.status === 429) {
      error.value = e.message
      lockSeconds.value = e.retryAfter || 600
      if (timer == null) timer = window.setInterval(tick, 1000)
    } else {
      error.value = e?.message || '登录失败，请检查凭证'
    }
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="relative w-full h-full flex items-center justify-center overflow-hidden p-4">
    <div class="absolute -top-32 -left-32 w-[520px] h-[520px] rounded-full bg-primary-500/15 dark:bg-primary-500/20 blur-[120px] animate-pulse-slow" />
    <div class="absolute -bottom-32 -right-32 w-[520px] h-[520px] rounded-full bg-primary-500/12 dark:bg-primary-500/16 blur-[120px] animate-pulse-slow" style="animation-delay: 2s" />
    <div class="relative w-full max-w-md p-1">
      <div class="relative bg-white/70 dark:bg-[#141418]/70 backdrop-blur-xl border border-gray-100 dark:border-white/10 rounded-2xl p-8 shadow-2xl overflow-hidden">
        <div class="text-center mb-8">
          <div class="w-20 h-20 rounded-2xl mx-auto flex items-center justify-center text-white text-2xl font-extrabold shadow-lg shadow-primary-500/20 mb-5" style="background: linear-gradient(135deg,#5b5bd6,#4a4ac2)">EC</div>
          <h2 class="text-3xl font-bold bg-clip-text text-transparent" style="background-image: linear-gradient(90deg,#1f2430,#5b5bd6)">EC20 Panel</h2>
          <p class="text-gray-500 dark:text-gray-400 text-sm mt-2 tracking-wide">电话与短信网关</p>
        </div>
        <form @submit.prevent="handleLogin" class="space-y-5">
          <div class="relative">
            <div class="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><Person24Regular class="w-5 h-5" /></div>
            <input v-model="form.username" :disabled="locked" class="w-full bg-white/70 dark:bg-black/20 border border-gray-200 dark:border-white/10 rounded-lg py-3 pl-10 pr-4 text-gray-900 dark:text-gray-100 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-primary-500/25 focus:border-primary-500/40 transition-all text-sm" placeholder="用户名" type="text" autocomplete="username" />
          </div>
          <div class="relative">
            <div class="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400"><LockClosed24Regular class="w-5 h-5" /></div>
            <input v-model="form.password" :disabled="locked" class="w-full bg-white/70 dark:bg-black/20 border border-gray-200 dark:border-white/10 rounded-lg py-3 pl-10 pr-4 text-gray-900 dark:text-gray-100 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-primary-500/25 focus:border-primary-500/40 transition-all text-sm" placeholder="密码" type="password" autocomplete="current-password" />
          </div>
          <label class="flex items-center gap-2 text-sm text-gray-600 dark:text-gray-300 cursor-pointer select-none">
            <input v-model="form.remember" type="checkbox" class="accent-primary-600 w-4 h-4" />保持登录
          </label>
          <p v-if="error" class="text-sm text-red-600 dark:text-red-400 text-center">{{ error }}<span v-if="locked">（{{ lockSeconds }} 秒后可重试）</span></p>
          <button type="submit" :disabled="loading || locked" class="w-full text-white font-bold py-3 px-4 rounded-lg shadow-sm flex items-center justify-center gap-2 transition-all active:scale-95 disabled:opacity-60 disabled:cursor-not-allowed" style="background: linear-gradient(135deg,#5b5bd6,#4a4ac2)">
            <span v-if="loading" class="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin"></span>
            <template v-else>登录<el-icon class="ml-1"><ArrowRight24Regular /></el-icon></template>
          </button>
        </form>
      </div>
    </div>
  </div>
</template>
