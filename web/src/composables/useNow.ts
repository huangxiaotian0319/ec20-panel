import { onMounted, onUnmounted, ref } from 'vue'

export function useNow(intervalMs = 1000) {
  const now = ref(Date.now())
  let timer: number | null = null
  onMounted(() => { timer = window.setInterval(() => { now.value = Date.now() }, intervalMs) })
  onUnmounted(() => { if (timer != null) window.clearInterval(timer) })
  return now
}
