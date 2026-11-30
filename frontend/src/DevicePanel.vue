<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import ManagementTable from './ManagementTable.vue'
import { useRecordWorkspace } from './useRecordWorkspace.js'
import { isDeviceList, request, write } from './api.js'

const props = defineProps({
  sessionPending: Boolean,
  sessionUnverified: Boolean,
  deviceSession: { type: String, required: true },
})
const emit = defineEmits(['session-changed'])

const servers = ref([])
const devices = ref([])
const selectedDeviceId=ref(null),registrationOpen=ref(false)
const workspaceRoot=ref(null)
const activeWorkspace=computed(()=>registrationOpen.value?'registration':selectedDeviceId.value)
const deviceColumns=[{key:'device',label:'GPU / 服务器'},{key:'model',label:'型号'},{key:'memory',label:'总显存'},{key:'status',label:'资料状态'}]
const deviceRows=computed(()=>devices.value.map(item=>({id:item.id,device:item.gpu_identifier+'\n'+item.server,model:item.model??'待补填',memory:item.memory_gb===null?'待补填':item.memory_gb+' GB',status:item.model===null||item.memory_gb===null?'待补填':'资料完整'})))
const loading = ref(true)
const loadError = ref('')
const pending = ref(false)
const unconfirmedMessage = ref('')
const confirmationError = ref('')
const refreshing = ref(false)
const recordsHeading = ref(null)
const confirmationButton = ref(null)
const registration = reactive({ server: '', gpu_identifier: '', model: '', memory_gb: '' })
const registrationNotice = ref('')
const registrationError = ref('')
const duplicateId = ref(null)
const editingId = ref(null)
const details = reactive({ model: '', memory_gb: '' })
const fillError = ref('')
const fillResult = ref(null)
let editTrigger = null
useRecordWorkspace(workspaceRoot,activeWorkspace,()=>!pending.value&&!unconfirmedMessage.value&&editingId.value===null,()=>{registrationOpen.value=false;selectedDeviceId.value=null})

function handleError(failure) {
  if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'FORBIDDEN', 'SESSION_CHANGED'].includes(failure.code)) {
    emit('session-changed')
  }
  if (failure.code === 'WRITE_UNCONFIRMED') {
    unconfirmedMessage.value = failure.message
    confirmationError.value = ''
    nextTick(() => confirmationButton.value?.focus())
    return ''
  }
  return failure.message
}

async function fetchDeviceRecords() {
  const result = await request('devices', { headers: { 'X-Device-Session': props.deviceSession } })
  if (!isDeviceList(result)) {
    throw new Error('设备记录读取失败，请重试')
  }
  return result
}

function showDeviceRecords(result) {
  servers.value = result.servers
  devices.value = result.devices
}

async function loadDevices() {
  loading.value = true
  loadError.value = ''
  try {
    showDeviceRecords(await fetchDeviceRecords())
  } catch (failure) {
    loadError.value = handleError(failure)
  } finally {
    loading.value = false
  }
}

async function confirmDeviceRecords() {
  if (refreshing.value || props.sessionPending) return
  refreshing.value = true
  confirmationError.value = ''
  try {
    const result = await fetchDeviceRecords()
    if (props.sessionPending) return
    showDeviceRecords(result)
    const edited = devices.value.find((device) => device.id === editingId.value)
    if (edited && edited.model !== null && edited.memory_gb !== null) editingId.value = null
    unconfirmedMessage.value = ''
    await nextTick()
    recordsHeading.value?.focus()
  } catch (failure) {
    confirmationError.value = handleError(failure)
  } finally {
    refreshing.value = false
  }
}

function showDevice(device) {
  if (!servers.value.includes(device.server)) servers.value.push(device.server)
  const index = devices.value.findIndex((record) => record.id === device.id)
  if (index === -1) devices.value.push(device)
  else devices.value[index] = device
}

function optionalDetails(form) {
  return {
    model: form.model || null,
    memory_gb: form.memory_gb === '' ? null : form.memory_gb,
  }
}

async function registerDevice() {
  if (pending.value || props.sessionPending || unconfirmedMessage.value) return
  pending.value = true
  registrationNotice.value = ''
  registrationError.value = ''
  duplicateId.value = null
  try {
    const { device } = await write('POST', 'devices/register', {
      server: registration.server,
      gpu_identifier: registration.gpu_identifier,
      ...optionalDetails(registration),
    }, { deviceSession: props.deviceSession })
    showDevice(device)
    Object.assign(registration, { server: device.server, gpu_identifier: '', model: '', memory_gb: '' })
    registrationNotice.value = '设备已登记'
    registrationOpen.value=false
    selectedDeviceId.value=device.id
  } catch (failure) {
    registrationError.value = handleError(failure)
    if (failure.code === 'DEVICE_ALREADY_REGISTERED') {
      showDevice(failure.payload.device)
      duplicateId.value = failure.payload.device.id
    }
  } finally {
    pending.value = false
  }
}

async function editDevice(device, trigger) {
  editTrigger = trigger
  editingId.value = device.id
  Object.assign(details, { model: '', memory_gb: '' })
  fillError.value = ''
  fillResult.value = null
  await nextTick()
  trigger.closest('article')?.querySelector('#fill-model')?.focus()
}

async function cancelFill() {
  editingId.value = null
  await nextTick()
  if (editTrigger?.disabled) confirmationButton.value?.focus()
  else editTrigger?.focus()
}

async function fillDevice(deviceId) {
  if (pending.value || props.sessionPending || unconfirmedMessage.value) return
  pending.value = true
  fillError.value = ''
  try {
    const result = await write('PATCH', `devices/${deviceId}/missing`, optionalDetails(details), {
      deviceSession: props.deviceSession,
      deviceId,
    })
    showDevice(result.device)
    fillResult.value = { id: deviceId, message: result.message }
    editingId.value = null
  } catch (failure) {
    fillError.value = handleError(failure)
  } finally {
    pending.value = false
  }
}

onMounted(loadDevices)
</script>

<template>
  <section ref="workspaceRoot" v-show="!sessionUnverified || !!unconfirmedMessage" class="device-panel" aria-labelledby="device-panel-title">
    <h2 id="device-panel-title">设备管理</h2>
    <div v-if="unconfirmedMessage">
      <p class="error" role="alert">{{ unconfirmedMessage }}</p>
      <button ref="confirmationButton" type="button" :disabled="refreshing || sessionPending" @click="confirmDeviceRecords">查看设备记录</button>
      <p v-if="confirmationError && !sessionUnverified" class="error" role="alert">{{ confirmationError }}</p>
    </div>
    <div v-show="!sessionUnverified">
      <p v-if="loading" role="status">正在读取设备…</p>
      <template v-else-if="loadError">
        <p class="error" role="alert">{{ loadError }}</p>
        <button type="button" :disabled="sessionPending" @click="loadDevices">重试读取设备</button>
      </template>
      <template v-else>
        <div class="record-page-actions" :inert="!!activeWorkspace"><p>集中登记 GPU，并核对服务器、型号及显存资料。</p><button :disabled="pending||!!unconfirmedMessage" @click="registrationOpen=true;selectedDeviceId=null">新增设备</button></div>
        <div v-show="registrationOpen" class="record-detail-workspace" role="region" aria-label="新增设备表单">
        <header class="record-detail-title"><div><span>设备台账</span><h3 id="register-device-title">登记设备</h3></div><button class="button-secondary" :disabled="pending||!!unconfirmedMessage" @click="registrationOpen=false">关闭新增设备</button></header>
        <form aria-labelledby="register-device-title" @submit.prevent="registerDevice">
          <fieldset :disabled="pending || sessionPending">
            <label for="register-server">所属服务器</label>
            <input id="register-server" v-model="registration.server" list="registered-servers" required>
            <datalist id="registered-servers">
              <option v-for="server in servers" :key="server" :value="server"></option>
            </datalist>
            <label for="register-identifier">GPU 标识</label>
            <input id="register-identifier" v-model="registration.gpu_identifier" required>
            <label for="register-model">型号</label>
            <input id="register-model" v-model="registration.model">
            <label for="register-memory">总显存（GB）</label>
            <input id="register-memory" v-model="registration.memory_gb" type="number" min="1" max="2147483647" step="1">
            <button type="submit" :disabled="!!unconfirmedMessage">登记设备</button>
          </fieldset>
        </form>
        </div>
        <p v-if="registrationNotice" role="status">{{ registrationNotice }}</p>
        <p v-if="registrationError" class="error" role="alert">
          {{ registrationError }}
          <a v-if="duplicateId !== null" :href="`#device-${duplicateId}`" @click.prevent="selectedDeviceId=duplicateId;registrationOpen=false">查看原记录</a>
        </p>

        <h3 ref="recordsHeading" tabindex="-1">已登记设备</h3>
        <ManagementTable :inert="!!activeWorkspace" name="设备台账记录" noun="设备" :rows="deviceRows" :columns="deviceColumns" :selected-id="selectedDeviceId" :busy="loading" :selection-disabled="pending||editingId!==null||registrationOpen" empty-text="尚未登记设备，请点击新增设备。" @select="selectedDeviceId=$event" @filter-change="!pending&&editingId===null&&(selectedDeviceId=null)" />
        <div v-show="selectedDeviceId!==null&&!registrationOpen" class="record-detail-workspace" role="region" aria-label="设备详情与资料">
        <header class="record-detail-title"><div><span>设备台账</span><h3>设备 #{{ selectedDeviceId }}</h3></div><button class="button-secondary" :disabled="pending||editingId!==null" @click="selectedDeviceId=null">关闭设备详情</button></header>
        <div class="device-records-grid">
        <article v-for="device in devices" v-show="selectedDeviceId===device.id" :id="`device-${device.id}`" :key="device.id" class="device-record" tabindex="-1">
          <h4>{{ device.server }} · {{ device.gpu_identifier }}</h4>
          <dl class="device-details">
            <div>
              <dt>型号</dt>
              <dd>{{ device.model ?? '待补填' }}</dd>
            </div>
            <div>
              <dt>总显存（GB）</dt>
              <dd>{{ device.memory_gb ?? '待补填' }}</dd>
            </div>
          </dl>
          <p v-if="fillResult?.id === device.id" role="status">{{ fillResult.message }}</p>
          <button
            v-if="device.model === null || device.memory_gb === null"
            v-show="editingId !== device.id"
            type="button"
            :disabled="pending || sessionPending || !!unconfirmedMessage"
            @click="editDevice(device, $event.currentTarget)"
          >补填设备资料</button>
          <template v-if="editingId === device.id">
            <h5 id="fill-device-title">补填设备资料</h5>
            <p id="fill-device-description">已填字段会保留原值，即使提交了不同的值。</p>
            <form aria-labelledby="fill-device-title" aria-describedby="fill-device-description" @submit.prevent="fillDevice(device.id)">
              <fieldset :disabled="pending || sessionPending">
                <label for="fill-model">型号</label>
                <input id="fill-model" v-model="details.model">
                <label for="fill-memory">总显存（GB）</label>
                <input id="fill-memory" v-model="details.memory_gb" type="number" min="1" max="2147483647" step="1">
                <p v-if="fillError" class="error" role="alert">{{ fillError }}</p>
                <div class="device-actions">
                  <button type="submit" :disabled="!!unconfirmedMessage">保存</button>
                  <button type="button" @click="cancelFill">取消</button>
                </div>
              </fieldset>
            </form>
          </template>
        </article>
        </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.device-panel {
  width: min(100%, 42rem);
  margin-top: 1.5rem;
  padding: clamp(1.35rem, 5vw, 2.5rem);
  border: 1px solid var(--line);
  border-radius: 1rem;
  background: var(--surface);
}

h2, h4, h5 {
  margin: 0;
  overflow-wrap: anywhere;
}

h5 {
  margin-block: 1rem 0.5rem;
  font-size: 1rem;
}

fieldset {
  display: grid;
  gap: 0.45rem;
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}

.device-record {
  margin-block: 0.75rem;
  padding: 1rem;
  border: 1px solid var(--line);
  border-radius: 0.45rem;
  scroll-margin: 1rem;
}

.device-record:target {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.device-details, .device-actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
}

.device-actions button:last-child {
  border-color: var(--control-border);
  background: var(--surface);
  color: var(--text-main);
}

a {
  color: inherit;
}
</style>
