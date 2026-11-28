import { ref } from 'vue'

const sensitiveVisible = ref(false)

export function useSensitiveVisibility() {
  return sensitiveVisible
}
