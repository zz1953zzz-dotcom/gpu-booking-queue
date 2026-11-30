<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { getNotification, listNotifications } from './api.js'

const props = defineProps({
  accountId: { type: Number, required: true },
  sessionPending: Boolean,
})
const emit = defineEmits(['session-changed', 'open-record'])
const items = ref([])
const selected = ref(null)
const selectionId = ref(null)
const error = ref('')
const loading = ref(false)
const loaded = ref(false)
const identityUnverified = ref(false)
const hidden = computed(() => props.sessionPending || identityUnverified.value)
const lifetime = new AbortController()
const reviewHeading = ref(null)
let epoch = 0
let selectionGeneration = 0
let timer
const formatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})
function time(value) { return value ? formatter.format(new Date(value)) : '待确认' }

function closeSelection() {
  selectionGeneration++
  selectionId.value = null
  selected.value = null
}

async function failed(failure) {
  error.value = failure.message
  selected.value = null
  if (failure.code === 'NOTIFICATION_NOT_FOUND') closeSelection()
  if (!['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN'].includes(failure.code)) return
  identityUnverified.value = true
  items.value = []
  await nextTick()
  if (lifetime.signal.aborted) return
  emit('session-changed', (accountId) => {
    if (!lifetime.signal.aborted && accountId === props.accountId) identityUnverified.value = false
  })
}

async function refresh() {
  if (loading.value || hidden.value) return
  const revision = epoch
  loading.value = true
  error.value = ''
  try {
    const reply = await listNotifications(props.accountId, lifetime.signal)
    if (lifetime.signal.aborted || hidden.value || revision !== epoch) return
    items.value = reply.notifications
    loaded.value = true
    if (selectionId.value && !items.value.some((item) => item.id === selectionId.value)) closeSelection()
    if (selectionId.value) {
      const selection = selectionGeneration
      const id = selectionId.value
      let detail
      try {
        detail = await getNotification(props.accountId, id, lifetime.signal)
      } catch (failure) {
        if (selection !== selectionGeneration || id !== selectionId.value) return
        throw failure
      }
      if (lifetime.signal.aborted || hidden.value || revision !== epoch
        || selection !== selectionGeneration || id !== selectionId.value) return
      selected.value = detail
    }
  } catch (failure) {
    if (!lifetime.signal.aborted && revision === epoch) await failed(failure)
  } finally {
    loading.value = false
  }
}

async function open(item) {
  if (loading.value || hidden.value) return
  const revision = epoch
  loading.value = true
  error.value = ''
  selected.value = null
  const selection = ++selectionGeneration
  selectionId.value = item.id
  try {
    const detail = await getNotification(props.accountId, item.id, lifetime.signal)
    if (lifetime.signal.aborted || hidden.value || revision !== epoch
      || selection !== selectionGeneration || selectionId.value !== item.id) return
    selected.value = detail
    if (['handoff_review', 'fault'].includes(detail.entry.type)) {
      await nextTick()
      reviewHeading.value?.focus()
    } else {
      emit('open-record', detail)
    }
  } catch (failure) {
    if (!lifetime.signal.aborted && revision === epoch && selection === selectionGeneration) await failed(failure)
  } finally {
    loading.value = false
  }
}

watch(hidden, (value) => {
  if (value) {
    epoch++
    items.value = []
    closeSelection()
    loaded.value = false
  } else void refresh()
})
watch(loading, (value) => {
  if (!value && !hidden.value && !loaded.value && !error.value) void refresh()
})
onMounted(() => {
  void refresh()
  timer = window.setInterval(() => void refresh(), 5000)
})
onUnmounted(() => { lifetime.abort(); window.clearInterval(timer) })
</script>

<template>
  <section v-show="!hidden" class="notification-panel" aria-labelledby="notification-title">
    <h2 id="notification-title">站内提醒</h2>
    <button type="button" :disabled="loading" @click="refresh">{{ loading ? '正在更新提醒…' : '刷新提醒' }}</button>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="loaded && !items.length">暂无提醒</p>
    <ul class="notification-list">
      <li v-for="item in items" :key="item.id" :data-notification-id="item.id">
        <h3>{{ item.device.server }} · {{ item.device.gpu_identifier }}</h3>
        <p>{{ item.message }}</p>
        <p>触发：{{ time(item.trigger_at) }}；生成：{{ time(item.created_at) }}（北京时间）</p>
        <p v-if="item.kind === 'FAULT'">故障 #{{ item.issue_id }}</p>
        <p v-else>用卡 #{{ item.usage_id }}<template v-if="item.reservation_id"> · 预约 #{{ item.reservation_id }}</template></p>
        <button type="button" :disabled="loading" @click="open(item)">{{ item.entry.label }}</button>
      </li>
    </ul>
    <section v-if="selected" class="notification-detail" aria-labelledby="notification-detail-title">
      <h3 id="notification-detail-title" ref="reviewHeading" tabindex="-1">
        {{ selected.entry.type === 'handoff_review' ? '交接核对（只读）' : '通知关联记录' }}
      </h3>
      <p>{{ selected.device.server }} · {{ selected.device.gpu_identifier }} · {{ selected.message }}</p>
      <template v-if="selected.current_record.fault">
        <p>故障 #{{ selected.current_record.id }} · {{ selected.current_record.fault.reason || '原因待确认' }}</p>
        <p>{{ selected.current_record.fault.active ? '故障中' : selected.current_record.fault.recovered_at ? '已登记恢复' : '已结束或未生效' }}</p>
        <p>故障开始（北京时间）{{ time(selected.current_record.fault.start_at) }}</p>
        <p v-if="selected.current_record.fault.recovered_at">修复（北京时间）{{ time(selected.current_record.fault.recovered_at) }} · {{ selected.current_record.fault.repair_result || '结果待确认' }}</p>
      </template>
      <p v-else>联系人：{{ selected.contact?.name ?? '待确认' }} · {{ selected.contact?.value ?? '待确认' }}</p>
      <p v-if="selected.current_record.usage">当前用卡 #{{ selected.current_record.usage.id }}：
        {{ selected.current_record.usage.status === 'RELEASED' ? '已结束' : '使用中' }}；
        确认结束 {{ time(selected.current_record.usage.end_at) }}；
        实际释放 {{ time(selected.current_record.usage.released_at) }}</p>
      <p v-if="selected.current_record.usage?.release_pending_verification">释放待核实</p>
      <p v-else-if="selected.current_record.usage?.release_verified_at">核实完成：{{ time(selected.current_record.usage.release_verified_at) }}</p>
      <template v-if="selected.current_record.reservation">
        <p>受阻预约 #{{ selected.current_record.reservation.id }}：{{ selected.current_record.reservation.status }}；
          {{ time(selected.current_record.reservation.start_at) }} – {{ time(selected.current_record.reservation.end_at) }}</p>
        <p>恢复时刻：{{ time(selected.current_record.reservation.recovery_at) }}；
          登记截止：{{ time(selected.current_record.reservation.registration_deadline) }}</p>
        <p v-for="(reason, index) in selected.current_record.reservation.start_blockers" :key="index">{{ reason.message }}</p>
      </template>
      <button v-if="selected.entry.type === 'handoff_review'" type="button" @click="emit('open-record', selected)">打开释放核实与代登记</button>
      <p v-if="selected.current_record.proxy_release">代登记 #{{ selected.current_record.proxy_release.id }} · 原使用者 #{{ selected.current_record.proxy_release.original_user_id }} · 代办人 #{{ selected.current_record.proxy_release.actor_id }} · {{ selected.current_record.proxy_release.evidence }} · {{ time(selected.current_record.proxy_release.released_at) }}</p>
      <button v-if="!selected.current_record.read_only" type="button" @click="emit('open-record', selected)">{{ selected.entry.label }}</button>
      <button type="button" @click="closeSelection">关闭核对</button>
    </section>
  </section>
</template>

<style scoped>
.notification-panel { margin-top: 1.5rem; padding: 1.5rem; border: 1px solid var(--line); border-radius: .6rem; background: var(--surface); }
.notification-list { padding-left: 1.3rem; }
.notification-list > li { padding: .5rem 0 1rem; border-bottom: 1px solid var(--line); }
.notification-detail { margin-top: 1rem; padding: 1rem; border: 2px solid var(--text-secondary); border-radius: .4rem; }
button { margin-right: .6rem; }
</style>
