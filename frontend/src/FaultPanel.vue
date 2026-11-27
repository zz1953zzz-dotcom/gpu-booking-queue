<script setup>
import { onUnmounted, ref, watch } from 'vue'
import { clearMaintenanceWrite, faultDescription, maintenanceRequest, readMaintenanceWrites, retainMaintenanceWrite } from './api.js'

const props = defineProps({ accountId: Number, deviceSession: String, sessionPending: Boolean })
const emit = defineEmits(['session-changed', 'changed'])
const devices = ref([]), faults = ref([]), deviceId = ref(''), reason = ref(''), repairs = ref({})
const pending = ref(null), busy = ref(false), error = ref(''), notice = ref(''), storageWarning = ref('')
const format = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23' })
let controller, generation = 0

function deviceLabel(id) {
  const device = devices.value.find((item) => item.id === id)
  return device ? `${device.server} · ${device.gpu_identifier}` : `GPU #${id}`
}
function restore() {
  const cached = readMaintenanceWrites(props.accountId, 'fault')
  pending.value = cached.entries[0] ?? null
  storageWarning.value = cached.warning
}
async function refresh(options) {
  const reply = await maintenanceRequest('faults', options)
  if (options.signal.aborted) return
  devices.value = reply.devices
  if (deviceId.value && !devices.value.some((device) => device.id === deviceId.value)) deviceId.value = ''
  faults.value = reply.faults
  restore()
}
async function run(action) {
  if (props.sessionPending || busy.value) return
  const current = generation
  controller = new AbortController()
  const options = { deviceSession: props.deviceSession, signal: controller.signal }
  busy.value = true
  error.value = ''
  try { await action(options) }
  catch (failure) {
    if (current !== generation) return
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) {
      devices.value = []; faults.value = []; emit('session-changed')
    }
    error.value = pending.value ? `故障写入结果尚未确认。请核对原请求。 ${failure.message}` : failure.message
  } finally { if (current === generation) busy.value = false }
}
function submit(path, data) {
  void run(async (options) => {
    restore()
    if (storageWarning.value) return
    if (path) {
      if (pending.value) return
      pending.value = retainMaintenanceWrite(props.accountId,
        { path, data: { ...data, request_id: crypto.randomUUID() } }, 'fault')
    }
    const entry = pending.value
    if (!entry) return
    notice.value = ''
    let result
    try {
      result = await maintenanceRequest(entry.path, { ...options, data: entry.data })
    } catch (failure) {
      if (options.signal.aborted) return
      if (['FAULT_ALREADY_ACTIVE', 'FAULT_ALREADY_CLOSED'].includes(failure.code)) result = failure.payload
      else {
        if (['INVALID_INPUT', 'DEVICE_NOT_FOUND', 'FAULT_NOT_FOUND', 'REQUEST_ID_ALREADY_USED'].includes(failure.code)) {
          clearMaintenanceWrite(props.accountId, entry, 'fault')
          pending.value = null
          if (failure.code === 'DEVICE_NOT_FOUND') await refresh(options)
        }
        throw failure
      }
    }
    if (options.signal.aborted) return
    clearMaintenanceWrite(props.accountId, entry, 'fault')
    pending.value = null
    notice.value = `${result.message} · 故障 #${result.fault.id}${result.code === 'FAULT_REPAIRED'
      ? result.can_handoff ? ' · 可以交接' : ' · 仍有交接阻碍' : ''}`
    if (result.code === 'FAULT_REPORTED') reason.value = ''
    if (result.code === 'FAULT_REPAIRED') delete repairs.value[result.fault.id]
    emit('changed')
    await refresh(options)
  })
}
watch(() => props.sessionPending, (hidden) => {
  generation++; controller?.abort(); busy.value = false
  devices.value = []; faults.value = []; pending.value = null; notice.value = ''; error.value = ''
  if (!hidden) { restore(); void run(refresh) }
}, { immediate: true })
onUnmounted(() => { generation++; controller?.abort() })
</script>

<template>
  <section v-if="!sessionPending" class="device-panel" aria-labelledby="fault-panel-title">
    <h2 id="fault-panel-title">设备故障与修复</h2>
    <button type="button" :disabled="busy" @click="run(refresh)">刷新故障记录</button>
    <p v-if="error || storageWarning" role="alert" class="error">{{ error || storageWarning }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <div v-if="pending">
      <p>待核对的原请求 {{ pending.data.request_id }} · {{ pending.data.reason || pending.data.repair_result }}</p>
      <button type="button" :disabled="busy" @click="submit()">按原编号重试并核对故障请求</button>
    </div>
    <form @submit.prevent="submit('faults', { device_id: Number(deviceId), reason })">
      <fieldset :disabled="busy || !!pending || !!storageWarning">
        <legend>登记设备故障</legend>
        <label for="fault-device">故障 GPU</label>
        <select id="fault-device" v-model="deviceId" required>
          <option value="" disabled>选择设备</option>
          <option v-for="device in devices" :key="device.id" :value="device.id">{{ deviceLabel(device.id) }}</option>
        </select>
        <label for="fault-reason">故障原因</label>
        <textarea id="fault-reason" v-model="reason" required></textarea>
        <button type="submit" :disabled="!deviceId || !faultDescription(reason)">登记故障</button>
      </fieldset>
    </form>
    <article v-for="fault in faults" :key="fault.id" :data-fault-id="fault.id">
      <h3>故障 #{{ fault.id }} · {{ deviceLabel(fault.device_id) }}</h3>
      <p>{{ fault.active ? '故障中' : fault.recovered_at ? '已登记恢复' : '已结束或未生效' }} · {{ fault.reason || '原因待确认' }}</p>
      <p>故障开始（北京时间）{{ format.format(new Date(fault.start_at)) }} · 登记人 #{{ fault.reported_by_id ?? '待确认' }}</p>
      <p v-if="fault.recovered_at">修复（北京时间）{{ format.format(new Date(fault.recovered_at)) }} · 处理人 #{{ fault.repaired_by_id ?? '待确认' }} · {{ fault.repair_result || '结果待确认' }}</p>
      <form v-if="fault.active" @submit.prevent="submit(`faults/${fault.id}/repair`, { repair_result: repairs[fault.id] })">
        <label :for="`repair-${fault.id}`">故障 #{{ fault.id }} 修复结果</label>
        <input :id="`repair-${fault.id}`" v-model="repairs[fault.id]" :disabled="busy || !!pending" required>
        <button type="submit" :disabled="busy || !!pending || !!storageWarning || !faultDescription(repairs[fault.id])">登记修复结果</button>
      </form>
    </article>
  </section>
</template>
