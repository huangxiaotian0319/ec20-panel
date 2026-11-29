<script setup lang="ts">
import { computed } from 'vue'
import { useModemsStore } from '../stores/modems'

// "全部模组" or one modem, for lists of stored items. Hidden on a gateway that only ever had one modem.
// `extra`: modem ids found in the data that are no longer configured.
const props = defineProps<{ modelValue: string; extra?: string[] }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: string): void; (e: 'change', v: string): void }>()
const modems = useModemsStore()
const options = computed(() => {
  const known = modems.list.map(m => ({ value: m.id, label: m.label }))
  const gone = (props.extra || []).filter(id => id && !modems.list.some(m => m.id === id)).map(id => ({ value: id, label: `${id}（已移除）` }))
  return [...known, ...gone]
})
const visible = computed(() => options.value.length > 1 || !!props.modelValue)
// Element Plus shows its placeholder for an empty value, so "every modem" has a value of its own inside the select.
const ALL = 'all'
function pick(v: string) { const id = v === ALL ? '' : v; emit('update:modelValue', id); emit('change', id) }
</script>
<template>
  <el-select v-if="visible" :model-value="modelValue || ALL" class="w-32" aria-label="按模组筛选" data-testid="modem-filter" @change="pick">
    <el-option label="全部模组" :value="ALL" />
    <el-option v-for="o in options" :key="o.value" :label="o.label" :value="o.value" />
  </el-select>
</template>
