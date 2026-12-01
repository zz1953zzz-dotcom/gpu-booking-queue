<script setup>
import { computed, nextTick, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { applyForDevice, searchDevices, searchFieldErrors } from './api.js'
import DeviceApplication from './DeviceApplication.vue'
import SystemIcon from './SystemIcon.vue'
import { searchNextStep } from './searchNextStep.js'

const props = defineProps({ account: { type: Object, required: true }, sessionPending: Boolean, recoveredApplication: Object,
  waitRevision: Number })
const emit = defineEmits(['session-changed', 'reservation-confirmed', 'usage-confirmed'])

const filters = reactive({ min_memory_gb: '16', start_mode: 'now', start_at: '', duration_minutes: '60' })
const viewMode=ref('list')
const fieldErrors = ref({})
const loadError = ref('')
const successfulSearch = ref(null)
const result = computed(() => successfulSearch.value?.result)
const canApply = computed(() => props.account.roles.includes('member'))
const selectedApplication = shallowRef(null)
const selectedDeviceId = computed(() => selectedApplication.value?.deviceId)
const searching = ref(false)
const applicationSubmitting = ref(false)
let filterRevision = 0
let waitRefreshRun = 0
let mounted = true
const timeFormat = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})
const timeFields = [
  ['queried_at', '查询时刻'],
  ['start_at', '开始时间'],
  ['end_at', '预计结束时间'],
]

function formatTime(value) {
  return value == null ? '待确认' : timeFormat.format(new Date(value))
}

function formatPeriod(period) {
  return `${formatTime(period.start_at)} – ${formatTime(period.end_at)}`
}

function isUseRisk(reason) {
  return reason.status === 'NEEDS_CONFIRMATION' || reason.code === 'USE_OVERLAP'
}

function withdrawApplication() {
  selectedApplication.value?.controller.abort()
  selectedApplication.value = null
}

function clearResults() {
  withdrawApplication()
  successfulSearch.value = null
}

watch(filters, () => {
  filterRevision += 1
  clearResults()
}, { flush: 'sync' })

watch(canApply, (allowed) => {
  if (!allowed) withdrawApplication()
}, { flush: 'sync' })

onBeforeUnmount(() => {
  mounted = false
  withdrawApplication()
})

function openApplication(device, event) {
  if (props.sessionPending || applicationSubmitting.value || !canApply.value || !successfulSearch.value) return
  if (selectedDeviceId.value === device.id) return
  withdrawApplication()
  selectedApplication.value = { deviceId: device.id, opener: event.currentTarget, controller: new AbortController() }
}

async function closeApplication() {
  const opener = selectedApplication.value?.opener
  withdrawApplication()
  await nextTick()
  opener?.focus()
}

async function submitApplication(data) {
  const selection = selectedApplication.value
  if (!selection || selection.deviceId !== data.device_id || props.sessionPending) {
    throw new Error('请从当前查卡结果重新打开申请。')
  }
  let controlsLocked = data.start_mode === 'scheduled'
  if (controlsLocked) applicationSubmitting.value = true
  try {
    return await applyForDevice(props.account.id, data, selection.controller.signal, () => {
      controlsLocked = true
      applicationSubmitting.value = true
    })
  } catch (failure) {
    if (mounted && ['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) {
      emit('session-changed')
    }
    throw failure
  } finally {
    if (controlsLocked) applicationSubmitting.value = false
  }
}

async function submit() {
  if (props.sessionPending || searching.value || applicationSubmitting.value) return
  searching.value = true
  fieldErrors.value = {}
  loadError.value = ''
  clearResults()
  const snapshot = { ...filters }
  const revision = filterRevision
  try {
    const response = await searchDevices(snapshot)
    if (revision === filterRevision) successfulSearch.value = { filters: snapshot, result: response }
  } catch (failure) {
    if (failure.code === 'AUTH_REQUIRED' || failure.code === 'SESSION_EXPIRED') {
      emit('session-changed')
      return
    }
    if (revision !== filterRevision) return
    fieldErrors.value = searchFieldErrors(failure)
    if (!Object.keys(fieldErrors.value).length) loadError.value = failure.message
  } finally {
    searching.value = false
  }
}

watch(() => props.waitRevision, async () => {
  const read = ++waitRefreshRun
  const prior = successfulSearch.value
  if (!prior || props.sessionPending) return
  const revision = filterRevision
  try {
    const response = await searchDevices(prior.filters)
    if (mounted && read === waitRefreshRun && revision === filterRevision && successfulSearch.value === prior && !props.sessionPending) {
      successfulSearch.value = { filters: prior.filters, result: response }
    }
  } catch (failure) {
    if (!mounted || read !== waitRefreshRun || revision !== filterRevision || successfulSearch.value !== prior || props.sessionPending) return
    clearResults()
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN'].includes(failure.code)) {
      emit('session-changed')
      return
    }
    fieldErrors.value = searchFieldErrors(failure)
    if (!Object.keys(fieldErrors.value).length) loadError.value = failure.message
  }
})
</script>

<template>
  <section v-show="!sessionPending" class="search-panel" aria-labelledby="search-title">
    <h2 id="search-title">按时段和显存查卡</h2>
    <div class="search-layout"><aside class="search-filter-panel surface"><header class="surface-header"><div class="panel-title"><span class="panel-icon"><SystemIcon name="search" :size="20"/></span><div><h3>查询条件</h3><p>设置时段与硬件需求</p></div></div></header>
    <form aria-labelledby="search-title" novalidate @submit.prevent="submit">
      <fieldset :disabled="searching || sessionPending || applicationSubmitting" class="search-filters">
        <div class="filter-field"><label for="search-memory">最低总显存（GB）</label><input id="search-memory" v-model="filters.min_memory_gb" inputmode="decimal" placeholder="例如 16" required :aria-invalid="fieldErrors.min_memory_gb ? 'true' : undefined" :aria-describedby="fieldErrors.min_memory_gb ? 'search-memory-error' : undefined"><p v-if="fieldErrors.min_memory_gb" id="search-memory-error" class="error" role="alert">{{ fieldErrors.min_memory_gb }}</p></div>
        <div class="filter-field"><label for="search-mode">开始方式</label><select id="search-mode" v-model="filters.start_mode" required :aria-invalid="fieldErrors.start_mode ? 'true' : undefined" :aria-describedby="fieldErrors.start_mode ? 'search-mode-error' : undefined"><option value="now">立即开始</option><option value="scheduled">指定开始</option></select><p v-if="fieldErrors.start_mode" id="search-mode-error" class="error" role="alert">{{ fieldErrors.start_mode }}</p></div>
        <div v-if="filters.start_mode==='scheduled'" class="filter-field"><label for="search-start">开始时间（北京时间）</label><input id="search-start" v-model="filters.start_at" type="datetime-local" required :aria-invalid="fieldErrors.start_at ? 'true' : undefined" :aria-describedby="fieldErrors.start_at ? 'search-start-error' : undefined"><p v-if="fieldErrors.start_at" id="search-start-error" class="error" role="alert">{{ fieldErrors.start_at }}</p></div>
        <div class="filter-field"><label for="search-duration">预计使用时长（分钟）</label><input id="search-duration" v-model="filters.duration_minutes" inputmode="numeric" placeholder="例如 60" required :aria-invalid="fieldErrors.duration_minutes ? 'true' : undefined" :aria-describedby="fieldErrors.duration_minutes ? 'search-duration-error' : undefined"><p v-if="fieldErrors.duration_minutes" id="search-duration-error" class="error" role="alert">{{ fieldErrors.duration_minutes }}</p></div>
        <div class="filter-actions"><button type="submit">{{ searching?'正在查询…':loadError?'重试查卡':'查卡' }}</button></div>
      </fieldset><p v-if="loadError" class="error" role="alert">{{ loadError }}</p>
    </form><div class="search-filter-note"><SystemIcon name="info" :size="17"/><p>查询展示指定时段的已知状态；申请时会再次核对冲突。</p></div></aside><div class="search-results"><header class="search-results-header"><div><h3>GPU 资源</h3><p>{{ result?`本次查询返回 ${result.matches.length+result.missing_memory.length} 张设备`:'按所需时段查询并申请设备' }}</p></div><div class="view-switch" aria-label="设备结果显示方式"><button :aria-pressed="viewMode==='list'" @click="viewMode='list'"><SystemIcon name="queue" :size="16"/>列表</button><button :aria-pressed="viewMode==='cards'" @click="viewMode='cards'"><SystemIcon name="grid" :size="16"/>卡片</button></div></header>
    <div v-if="!result && !searching && !loadError" class="search-empty"><svg width="64" height="56" viewBox="0 0 64 56" fill="none" aria-hidden="true"><rect x="9" y="5" width="46" height="19" rx="4" stroke="currentColor" stroke-width="2"/><rect x="9" y="32" width="46" height="19" rx="4" stroke="currentColor" stroke-width="2"/><circle cx="18" cy="14.5" r="2" fill="currentColor"/><circle cx="18" cy="41.5" r="2" fill="currentColor"/><path d="M30 14h16M30 42h16" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg><h3>查找适合你的 GPU</h3><p>填写查询条件后，设备资料、冲突原因和申请入口将在这里展示。</p></div>

    <p v-if="searching" role="status">正在查卡…</p>
    <template v-if="result">
      <h3>查询时段（北京时间）</h3>
      <dl class="search-times">
        <div v-for="[key, label] in timeFields" :key="key">
          <dt>{{ label }}</dt>
          <dd><time :datetime="result[key]">{{ formatTime(result[key]) }}</time></dd>
        </div>
      </dl>
      <ul v-if="result.notices.length" class="notices" aria-label="查询提示">
        <li v-for="notice in result.notices" :key="notice.code">{{ notice.message }}</li>
      </ul>

      <template v-for="[devices, title, group] in [
        [result.matches, '匹配设备', 'matches'],
        [result.missing_memory, '资料待补充', 'missing-memory'],
      ]" :key="group">
        <section v-if="devices.length" :aria-labelledby="`search-${group}`">
          <h3 :id="`search-${group}`">{{ title }}</h3>
          <ul class="search-devices" :class="viewMode==='list'?'device-list-view':'device-card-view'">
            <li v-for="device in devices" :key="device.id" :data-device-id="device.id">
              <div class="resource-card-header"><span class="resource-gpu-icon"><SystemIcon name="chip" :size="25"/></span><div><h4>{{ device.server }} · {{ device.gpu_identifier }}</h4>
              <p v-if="device.availability" class="availability-status" :data-status="device.availability.status">
                {{ device.availability.label }}
              </p>
              <p v-if="device.availability" class="availability-next-step">{{ searchNextStep(device.availability) }}</p></div></div>
              <dl>
                <div><dt>型号</dt><dd>{{ device.model ?? '待补填' }}</dd></div>
                <div><dt>总显存（GB）</dt><dd>{{ device.memory_gb ?? '待补填' }}</dd></div>
                <div v-if="device.availability"><dt>等待中</dt><dd>{{ device.availability.waiting_count }} 人</dd></div>
                
              </dl>
              <details v-if="device.availability?.reasons.length" class="availability-details">
                <summary>查看原因与时段（北京时间）</summary>
                <ul class="availability-reasons">
                  <li v-for="(reason, index) in device.availability.reasons" :key="index" :data-reason="reason.code">
                    <h5>{{ reason.message }}</h5>
                    <p v-if="reason.detail">{{ reason.detail }}</p>
                    <dl>
                      <div v-if="reason.person">
                        <dt>{{ isUseRisk(reason) ? '当前使用者' : '关联人员' }}</dt>
                        <dd>{{ reason.person.name }}（ID {{ reason.person.id }}）</dd>
                      </div>
                      <div v-if="reason.period"><dt>已登记时段</dt><dd>{{ formatPeriod(reason.period) }}</dd></div>
                      <div v-if="reason.overlap"><dt>重叠时段</dt><dd>{{ formatPeriod(reason.overlap) }}</dd></div>
                      <template v-if="isUseRisk(reason)">
                        <div><dt>确认用卡至</dt><dd>{{ formatTime(reason.period.end_at) }}</dd></div>
                        <div><dt>预计结束</dt><dd>{{ reason.estimated_end_at ? formatTime(reason.estimated_end_at) : '未填写，需联系确认' }}</dd></div>
                        <div><dt>预计信息更新时间</dt><dd>{{ formatTime(reason.estimate_updated_at) }}</dd></div>
                      </template>
                      <div v-if="reason.contact !== undefined">
                        <dt>{{ reason.status === 'UNAVAILABLE' ? '设备管理员联系方式' : '当前使用者联系方式' }}</dt>
                        <dd>
                          <template v-if="reason.contact?.name">{{ reason.contact.name }} · </template>
                          {{ reason.contact?.value ?? '待确认' }}
                        </dd>
                      </div>
                    </dl>
                  </li>
                </ul>
              </details>
              <div class="resource-actions"><button v-if="group === 'matches' && canApply" type="button" class="apply-button"
                :disabled="sessionPending || applicationSubmitting" :aria-expanded="selectedDeviceId === device.id"
                @click="openApplication(device, $event)">
                {{ device.availability.status === 'NO_KNOWN_CONFLICT' ? '发起用卡申请' : '核对用卡申请' }}
              </button><details v-if="device.availability?.handoff_window" class="resource-window"><summary>查看交接空档</summary><p>可交接空档（北京时间）</p><p>{{ formatPeriod(device.availability.handoff_window) }}</p></details></div>
              <DeviceApplication v-if="group === 'matches' && canApply && selectedDeviceId === device.id"
                :key="device.id" :device="device" :filters="successfulSearch.filters" :notices="result.notices"
                :submit-application="submitApplication" :session-pending="sessionPending"
                :recovered-application="recoveredApplication"
                :account-id="account.id" @session-changed="(callback) => emit('session-changed', callback)"
                :format-period="formatPeriod" :format-time="formatTime"
                @reservation-confirmed="emit('reservation-confirmed')"
                @usage-confirmed="emit('usage-confirmed')"
                @close="closeApplication" />
            </li>
          </ul>
        </section>
      </template>
    </template></div></div>
  </section>
</template>

<style scoped>
.search-panel {
  width: min(100%, 42rem);
  margin-top: 1.5rem;
  padding: clamp(1.35rem, 5vw, 2.5rem);
  border: 1px solid var(--line);
  border-radius: 1rem;
  background: var(--surface);
}

h2 {
  margin: 0 0 1rem;
}

h4 {
  margin: 0;
  overflow-wrap: anywhere;
}

fieldset {
  display: grid;
  gap: 0.45rem;
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}

select {
  width: 100%;
  min-height: 2.85rem;
  margin-bottom: 0.75rem;
  padding: 0.55rem 0.7rem;
  border: 1px solid var(--control-border);
  border-radius: 0.45rem;
  background: var(--surface);
  color: inherit;
  font: inherit;
}

.search-times, .search-devices dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(8rem, 100%), 1fr));
  gap: 0.75rem;
}

.notices {
  padding: 0.75rem 0.75rem 0.75rem 2rem;
  border-radius: 0.45rem;
  background: var(--surface-soft);
}

.search-devices {
  list-style: none;
  padding: 0;
}

.search-devices > li {
  margin-block: 0.75rem;
  padding: 1rem;
  border: 1px solid var(--line);
  border-radius: 0.45rem;
}

.search-devices dl {
  margin-bottom: 0;
}

.apply-button {
  width: auto;
  margin-top: 1rem;
}

.availability-status {
  margin: 0.4rem 0;
  color: var(--positive);
  font-weight: 700;
}

.availability-status[data-status="UNAVAILABLE"] { color: var(--danger); }
.availability-status[data-status="CONFLICT"] { color: var(--warning); }
.availability-status[data-status="NEEDS_CONFIRMATION"] { color: var(--warning); }

.availability-next-step:empty { display: none; }

.availability-details {
  margin-top: 1rem;
  border-top: 1px solid var(--line);
  padding-top: 0.75rem;
  overflow-wrap: anywhere;
}

.availability-details summary { cursor: pointer; }

.availability-reasons {
  display: grid;
  gap: 0.75rem;
  padding-inline-start: 1.5rem;
}

.availability-reasons h5 { margin: 0; font-size: 1rem; }
.availability-reasons dl { grid-template-columns: repeat(auto-fit, minmax(min(15rem, 100%), 1fr)); }
</style>
