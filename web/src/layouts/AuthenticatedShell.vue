<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useDiagnosticsStore } from '../stores/diagnostics'
import { useModemsStore } from '../stores/modems'
import { usePolling } from '../composables/usePolling'
import SwitchDark from '../components/SwitchDark.vue'
import ListSkeleton from '../components/ListSkeleton.vue'
import {
  Board24Regular, Phone24Regular, People24Regular, Mail24Regular,
  DocumentText24Regular, Settings24Regular, SignOut24Regular,
  Navigation24Regular, Person24Regular, Call24Regular, Sim24Regular, CellularData124Regular
} from '@vicons/fluent'
import { Expand, Fold } from '@element-plus/icons-vue'

defineProps<{ isDark: boolean }>()
const emit = defineEmits(['toggle-theme'])
const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const diag = useDiagnosticsStore()
const modems = useModemsStore()
// The modem list comes first: every page asks about "the current modem", so it has to be known before they load.
usePolling(async () => {
  if (!modems.loaded && !modems.error) await modems.refresh()
  await diag.refresh()
}, () => (diag.data?.repair?.state === 'running' ? 3000 : 10000))
usePolling(() => modems.refresh(), 15000)
// Another modem picked (or the current one taken out of service): everything on screen is about the old one.
watch(() => modems.currentId, (id, old) => { if (modems.loaded && old && id !== old) void diag.reset() })
const current = computed({ get: () => modems.currentId, set: (id: string) => modems.select(id) })

const collapsed = ref(localStorage.getItem('sidebar_collapsed') === '1')
const isMobile = ref(false)
const drawerOpen = ref(false)

const menuItems = [
  { index: '/', label: '仪表盘', icon: Board24Regular },
  { index: '/device', label: '设备', icon: Phone24Regular },
  { index: '/modems', label: '模组', icon: CellularData124Regular },
  { index: '/extensions', label: '分机', icon: People24Regular },
  { index: '/sms', label: '短信', icon: Mail24Regular },
  { index: '/calls', label: '通话记录', icon: Call24Regular },
  { index: '/esim', label: 'eSIM', icon: Sim24Regular },
  { index: '/incidents', label: '事件日志', icon: DocumentText24Regular },
  { index: '/settings', label: '设置', icon: Settings24Regular }
]

const pillToneClass: Record<string, string> = {
  ok: 'bg-emerald-50 text-emerald-600 border-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:border-emerald-500/20',
  info: 'bg-sky-50 text-sky-600 border-sky-200 dark:bg-sky-500/10 dark:text-sky-300 dark:border-sky-500/20',
  warn: 'bg-amber-50 text-amber-600 border-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:border-amber-500/20',
  bad: 'bg-red-50 text-red-600 border-red-200 dark:bg-red-500/10 dark:text-red-300 dark:border-red-500/20'
}
const pillDotClass: Record<string, string> = {
  ok: 'bg-emerald-500', info: 'bg-sky-500', warn: 'bg-amber-500', bad: 'bg-red-500'
}

async function handleLogout() {
  const ok = await ElMessageBox.confirm('确认退出登录？', '提示', {
    confirmButtonText: '退出', cancelButtonText: '取消', type: 'warning'
  }).then(() => true).catch(() => false)
  if (!ok) return
  await auth.logout()
  router.push('/login')
}
function syncMobile() {
  isMobile.value = window.matchMedia('(max-width: 767px)').matches
  if (!isMobile.value) drawerOpen.value = false
}
function navToggle() {
  if (isMobile.value) drawerOpen.value = true
  else {
    collapsed.value = !collapsed.value
    try { localStorage.setItem('sidebar_collapsed', collapsed.value ? '1' : '0') } catch { /* ignore */ }
  }
}
watch(() => route.fullPath, () => { drawerOpen.value = false })
onMounted(() => { syncMobile(); window.addEventListener('resize', syncMobile, { passive: true }) })
onUnmounted(() => window.removeEventListener('resize', syncMobile))
const activePath = computed(() => route.path)
const pill = computed(() => diag.statusPill)
</script>

<template>
  <el-container class="h-full">
    <el-aside v-if="!isMobile" :width="collapsed ? '60px' : '232px'" class="h-full ui-glass transition-[width] duration-200 relative sidebar-shell">
      <div class="h-14 px-4 flex items-center" :class="collapsed ? 'justify-center px-0' : ''">
        <div class="sidebar-brand-icon">EC</div>
        <div v-if="!collapsed" class="ml-3 min-w-0">
          <div class="sidebar-brand-title text-lg font-bold leading-tight">EC20 Panel</div>
          <div class="text-[11px] text-gray-400 dark:text-gray-500 leading-tight mt-0.5">电话与短信网关</div>
        </div>
      </div>
      <el-menu :collapse="collapsed" :collapse-transition="false" :default-active="activePath" class="sidebar-menu !border-0 !bg-transparent mt-2" router>
        <el-menu-item v-for="item in menuItems" :key="item.index" :index="item.index">
          <el-icon><component :is="item.icon" /></el-icon>
          <template #title><span class="sidebar-menu-label">{{ item.label }}</span></template>
        </el-menu-item>
      </el-menu>
      <div class="absolute bottom-4 w-full px-3" v-if="!collapsed">
        <div class="ui-panel-muted p-3 flex items-center gap-3">
          <div class="w-9 h-9 rounded-xl bg-primary-50 dark:bg-primary-500/10 flex items-center justify-center text-primary-600 dark:text-primary-300">
            <el-icon><Person24Regular /></el-icon>
          </div>
          <div class="flex-1 min-w-0">
            <div class="text-sm font-bold truncate">{{ auth.username || 'admin' }}</div>
            <div class="text-xs text-gray-400 truncate">面板管理员</div>
          </div>
          <el-button text type="danger" @click="handleLogout"><el-icon><SignOut24Regular /></el-icon></el-button>
        </div>
      </div>
    </el-aside>

    <el-drawer v-model="drawerOpen" direction="ltr" size="256px" :with-header="false" class="mobile-drawer">
      <div class="h-full bg-white/95 dark:bg-[#141418]/95 backdrop-blur-md relative sidebar-shell">
        <div class="h-16 px-4 flex items-center">
          <div class="sidebar-brand-icon">EC</div>
          <div class="ml-3">
            <div class="sidebar-brand-title text-lg font-bold leading-tight">EC20 Panel</div>
            <div class="text-[11px] text-gray-400 dark:text-gray-500 leading-tight mt-0.5">电话与短信网关</div>
          </div>
        </div>
        <el-menu :collapse="false" :collapse-transition="false" :default-active="activePath" class="sidebar-menu !border-0 !bg-transparent mt-2" router>
          <el-menu-item v-for="item in menuItems" :key="item.index" :index="item.index">
            <el-icon><component :is="item.icon" /></el-icon>
            <template #title><span class="sidebar-menu-label">{{ item.label }}</span></template>
          </el-menu-item>
        </el-menu>
        <div class="absolute bottom-4 w-full px-3">
          <div class="ui-panel-muted p-3 flex items-center gap-3">
            <div class="w-9 h-9 rounded-xl bg-primary-50 dark:bg-primary-500/10 flex items-center justify-center text-primary-600 dark:text-primary-300">
              <el-icon><Person24Regular /></el-icon>
            </div>
            <div class="flex-1 min-w-0">
              <div class="text-sm font-bold truncate">{{ auth.username || 'admin' }}</div>
              <div class="text-xs text-gray-400 truncate">面板管理员</div>
            </div>
            <el-button text type="danger" @click="handleLogout"><el-icon><SignOut24Regular /></el-icon></el-button>
          </div>
        </div>
      </div>
    </el-drawer>

    <el-container class="h-full">
      <el-header class="h-14 px-4 sm:px-5 flex items-center justify-between ui-glass border-b border-gray-100 dark:border-white/5 sticky top-0 z-10">
        <div class="flex items-center gap-2 min-w-0">
          <el-button text @click="navToggle" class="!px-2"><el-icon><Fold v-if="!isMobile && !collapsed" /><Expand v-else /><Navigation24Regular v-if="isMobile" class="hidden" /></el-icon></el-button>
          <el-select v-if="modems.multiple" v-model="current" size="small" class="modem-switch" aria-label="当前模组" data-testid="modem-switch" :teleported="false">
            <el-option v-for="m in modems.enabled" :key="m.id" :label="m.label" :value="m.id" />
          </el-select>
          <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border whitespace-nowrap" :class="pillToneClass[pill.tone]">
            <span class="w-1.5 h-1.5 rounded-full" :class="pillDotClass[pill.tone]"></span>{{ pill.text }}
          </span>
        </div>
        <div class="flex items-center gap-3">
          <span class="hidden sm:inline text-xs text-gray-400 dark:text-gray-500 font-mono">v{{ auth.version }}</span>
          <SwitchDark :is-dark="isDark" @toggle="(e) => emit('toggle-theme', e)" />
        </div>
      </el-header>
      <el-main class="p-4 sm:p-6 overflow-auto bg-gray-50/50 dark:bg-transparent">
        <div class="main-inner mx-auto w-full">
          <router-view v-if="modems.loaded || modems.error" :key="route.meta.perModem ? modems.currentId : 'all'" />
          <ListSkeleton v-else />
        </div>
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.sidebar-shell { font-family: "Inter Variable", Inter, -apple-system, sans-serif; -webkit-font-smoothing: antialiased; }
.sidebar-brand-title { letter-spacing: -0.02em; }
.sidebar-brand-icon { width: 1.7rem; height: 1.7rem; border-radius: 8px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; color: #fff; font-size: 0.72rem; font-weight: 800; letter-spacing: -0.02em; }
.sidebar-menu-label { font-weight: 500; }
:deep(.sidebar-menu) { --el-menu-hover-bg-color: rgba(91,91,214,0.06); --el-menu-active-color: #5b5bd6; --el-menu-text-color: #475569; }
:global(html.dark .sidebar-shell) :deep(.sidebar-menu) { --el-menu-active-color: #a5a6f6; --el-menu-text-color: rgba(255,255,255,0.84); --el-menu-hover-bg-color: rgba(91,91,214,0.14); }
:deep(.sidebar-menu .el-menu-item) { height: 40px; min-height: 40px; line-height: 40px; margin: 2px 8px; border-radius: 10px; padding-left: 13px !important; padding-right: 13px !important; font-size: 0.92rem; color: var(--el-menu-text-color); }
:deep(.sidebar-menu .el-menu-item .el-icon) { margin-right: 8px !important; font-size: 1.1rem; }
:deep(.sidebar-menu .el-menu-item:hover) { background: rgba(91,91,214,0.06); }
:global(html.dark .sidebar-shell .sidebar-menu .el-menu-item:not(.is-active)) { color: rgba(236,241,252,0.9) !important; }
:deep(.sidebar-menu .el-menu-item.is-active) { background: rgba(91,91,214,0.1); color: #5b5bd6; box-shadow: inset 0 0 0 1px rgba(91,91,214,0.14); }
:global(html.dark .sidebar-shell .sidebar-menu .el-menu-item.is-active) { background: rgba(91,91,214,0.18); color: #a5a6f6; }
:deep(.mobile-drawer .el-drawer__body) { padding: 0 !important; }
.main-inner { max-width: 100%; }
.modem-switch { width: 7.5rem; }
@media (min-width: 768px) { .main-inner { max-width: clamp(0px, calc(100vw - 260px - 48px), 88rem); } }
</style>
