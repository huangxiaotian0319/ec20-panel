<script setup lang="ts">
import { copyText } from '../utils/clipboard'
import { Copy24Regular, Phone24Regular } from '@vicons/fluent'

defineProps<{ sip?: { lan_host?: string; public_host?: string; port?: string | number; transport?: string; echo?: string; rtp?: string } | null }>()
</script>

<template>
  <div class="ui-card p-5">
    <div class="flex items-center gap-2 mb-3"><el-icon class="text-gray-400"><Phone24Regular /></el-icon><h3 class="font-bold text-gray-900 dark:text-white">SIP 接入</h3></div>
    <div class="space-y-1.5 text-sm">
      <div class="flex items-center justify-between gap-2"><span class="text-gray-500 dark:text-gray-400 shrink-0">内网服务器</span><span class="font-mono text-gray-800 dark:text-gray-200 truncate">{{ sip?.lan_host || '—' }}</span><el-button v-if="sip?.lan_host" text size="small" @click="copyText(String(sip.lan_host))"><el-icon><Copy24Regular /></el-icon></el-button></div>
      <div class="flex items-center justify-between gap-2"><span class="text-gray-500 dark:text-gray-400 shrink-0">公网服务器</span><span class="font-mono text-gray-800 dark:text-gray-200 truncate">{{ sip?.public_host || '—' }} <span class="text-[10px] text-gray-400">需 IPv6</span></span><el-button v-if="sip?.public_host" text size="small" @click="copyText(String(sip.public_host))"><el-icon><Copy24Regular /></el-icon></el-button></div>
      <div class="flex items-center justify-between gap-2"><span class="text-gray-500 dark:text-gray-400 shrink-0">端口 / 传输</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ sip?.port || '—' }} / {{ sip?.transport || '—' }}</span></div>
      <div class="flex items-center justify-between gap-2"><span class="text-gray-500 dark:text-gray-400 shrink-0">回声测试</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ sip?.echo || '—' }}</span><el-button v-if="sip?.echo" text size="small" @click="copyText(String(sip.echo))"><el-icon><Copy24Regular /></el-icon></el-button></div>
      <div class="flex items-center justify-between gap-2"><span class="text-gray-500 dark:text-gray-400 shrink-0">RTP 端口</span><span class="font-mono text-gray-800 dark:text-gray-200">{{ sip?.rtp || '—' }}</span></div>
    </div>
  </div>
</template>
