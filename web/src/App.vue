<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from './stores/auth'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import LoadingScreen from './components/LoadingScreen.vue'

const route = useRoute()
const auth = useAuthStore()
const isDark = ref(false)

function applyTheme(dark: boolean) {
  isDark.value = dark
  document.documentElement.classList.toggle('dark', dark)
  try { localStorage.setItem('theme', dark ? 'dark' : 'light') } catch { /* ignore */ }
}
function toggleTheme() {
  applyTheme(!isDark.value)
}
onMounted(() => {
  let dark = false
  try {
    const t = localStorage.getItem('theme')
    dark = t ? t === 'dark' : window.matchMedia('(prefers-color-scheme: dark)').matches
  } catch { dark = false }
  applyTheme(dark)
})

const AuthenticatedShell = defineAsyncComponent(() => import('./layouts/AuthenticatedShell.vue'))
const UnauthenticatedShell = defineAsyncComponent(() => import('./layouts/UnauthenticatedShell.vue'))
const shell = computed(() =>
  auth.authenticated && route.name !== 'Login' ? AuthenticatedShell : UnauthenticatedShell
)
</script>

<template>
  <el-config-provider :locale="zhCn"><div class="vh-app-root h-screen w-screen overflow-hidden bg-gray-50 dark:bg-[#101014] text-gray-900 dark:text-gray-100 font-sans selection:bg-primary-500 selection:text-white transition-colors duration-300">
    <Suspense>
      <template #default>
        <component :is="shell" :is-dark="isDark" @toggle-theme="toggleTheme" />
      </template>
      <template #fallback>
        <LoadingScreen />
      </template>
    </Suspense>
  </div></el-config-provider>
</template>
