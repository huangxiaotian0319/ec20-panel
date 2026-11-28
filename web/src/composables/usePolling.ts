import { onMounted, onUnmounted, ref } from 'vue'

export function usePolling(task: () => Promise<void> | void, intervalMs: number | (() => number), opts: { enabled?: () => boolean } = {}) {
  const running = ref(false)
  let timer: number | null = null
  let stopped = false
  let inFlight = false

  function schedule() {
    if (timer != null) window.clearTimeout(timer)
    timer = null
    if (stopped) return
    timer = window.setTimeout(tick, typeof intervalMs === 'function' ? intervalMs() : intervalMs)
  }

  async function tick() {
    if (stopped) return
    if (inFlight || document.hidden || (opts.enabled && !opts.enabled())) {
      schedule()
      return
    }
    inFlight = true
    running.value = true
    try {
      await task()
    } catch {
      // task handles its own errors
    } finally {
      inFlight = false
      running.value = false
      schedule()
    }
  }

  function trigger() {
    if (inFlight || stopped) return
    void tick()
  }

  function onVisibility() {
    if (!document.hidden) trigger()
  }

  onMounted(() => {
    stopped = false
    void tick()
    document.addEventListener('visibilitychange', onVisibility)
  })
  onUnmounted(() => {
    stopped = true
    if (timer != null) window.clearTimeout(timer)
    document.removeEventListener('visibilitychange', onVisibility)
  })

  return { running, trigger }
}
