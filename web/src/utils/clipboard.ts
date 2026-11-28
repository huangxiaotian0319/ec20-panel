import { ElMessage } from 'element-plus'

export async function copyText(text: string, msg = '已复制'): Promise<boolean> {
  const val = String(text ?? '')
  if (!val) return false
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(val)
      ElMessage.success(msg)
      return true
    }
  } catch { /* fallback */ }
  try {
    const ta = document.createElement('textarea')
    ta.value = val
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    if (ok) {
      ElMessage.success(msg)
      return true
    }
  } catch { /* ignore */ }
  ElMessage.warning('复制失败，请手动复制')
  return false
}
