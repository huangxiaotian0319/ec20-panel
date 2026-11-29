import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'Login', component: () => import('../views/Login.vue') },
    // perModem: the page shows one modem and is rebuilt when another one is picked in the header
    { path: '/', name: 'Dashboard', component: () => import('../views/Dashboard.vue'), meta: { requiresAuth: true, perModem: true } },
    { path: '/device', name: 'Device', component: () => import('../views/Device.vue'), meta: { requiresAuth: true, perModem: true } },
    { path: '/modems', name: 'Modems', component: () => import('../views/Modems.vue'), meta: { requiresAuth: true } },
    { path: '/extensions', name: 'Extensions', component: () => import('../views/Extensions.vue'), meta: { requiresAuth: true } },
    { path: '/sms', name: 'Sms', component: () => import('../views/Sms.vue'), meta: { requiresAuth: true } },
    { path: '/calls', name: 'Calls', component: () => import('../views/Calls.vue'), meta: { requiresAuth: true } },
    { path: '/esim', name: 'Esim', component: () => import('../views/Esim.vue'), meta: { requiresAuth: true, perModem: true } },
    { path: '/incidents', name: 'Incidents', component: () => import('../views/Incidents.vue'), meta: { requiresAuth: true } },
    { path: '/settings', name: 'Settings', component: () => import('../views/Settings.vue'), meta: { requiresAuth: true } }
  ]
})

router.beforeEach(async (to: RouteLocationNormalized) => {
  const auth = useAuthStore()
  if (!auth.ready) await auth.boot()
  if (to.meta?.requiresAuth && !auth.authenticated) {
    const redirect = to.fullPath && to.fullPath !== '/' ? to.fullPath : ''
    return { path: '/login', query: redirect ? { redirect } : {} }
  }
  if (to.name === 'Login' && auth.authenticated) return '/'
})

export default router
