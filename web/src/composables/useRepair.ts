import { computed, ref } from 'vue'
import { apiPost } from '../services/api'
import { useDiagnosticsStore } from '../stores/diagnostics'
import { useModemsStore } from '../stores/modems'
import { ElMessage, ElMessageBox } from 'element-plus'

export function useRepair() {
  const diag = useDiagnosticsStore()
  const modems = useModemsStore()
  const busy = ref(false)
  const repair = computed(() => diag.data?.repair || { state: 'idle' })
  const running = computed(() => repair.value.state === 'running')
  const canRun = computed(() => !busy.value && !!diag.data?.safe_to_repair && !running.value)
  const hint = computed(() =>
    !!diag.data && !diag.data.safe_to_repair && !running.value
      ? '当前通话或短信处理中，或状态未确认；暂不可修复。'
      : ''
  )
  async function run(reboot = false) {
    if (!canRun.value) return
    // the request names the modem that was on screen when the button was pressed
    const target = modems.multiple ? modems.currentId : undefined
    if (reboot) {
      const ok = await ElMessageBox.confirm(
        modems.multiple
          ? `确定软重启「${modems.current?.label || target}」？这块模组的电话和短信将暂时不可用，其他模组不受影响。系统会先检查任务，蜂窝上网保持关闭。`
          : '确定软重启 EC20 模块？电话和短信将暂时不可用。系统会先检查任务，蜂窝上网保持关闭。',
        '重启 EC20 模块',
        { confirmButtonText: '确定', cancelButtonText: '取消', type: 'warning' }
      ).then(() => true).catch(() => false)
      if (!ok) return
    }
    busy.value = true
    try {
      const job: any = await apiPost(reboot ? '/modem/reboot' : '/repair', target ? { device: target } : {})
      ElMessage.success(job?.message || '已开始执行，请稍候…')
      await diag.refresh()
    } catch (e: any) {
      ElMessage.error(e?.message || '操作失败')
    } finally {
      busy.value = false
    }
  }
  return { busy, repair, running, canRun, hint, run }
}
