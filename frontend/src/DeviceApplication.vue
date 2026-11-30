<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { applicationFieldErrors, beijingStart } from './api.js'
import ApplicationRejectionDetails from './ApplicationRejectionDetails.vue'

const props = defineProps({
  device: { type: Object, required: true },
  filters: { type: Object, required: true },
  notices: { type: Array, required: true },
  submitApplication: { type: Function, required: true },
  formatPeriod: { type: Function, required: true },
  formatTime: { type: Function, required: true },
  sessionPending: Boolean,
  recoveredApplication: Object,
  accountId: { type: Number, required: true },
})
const emit = defineEmits(['close', 'reservation-confirmed', 'usage-confirmed', 'session-changed'])

const scheduled = props.filters.start_mode === 'scheduled'
const draft = reactive({
  min_memory_gb: props.filters.min_memory_gb,
  duration_minutes: props.filters.duration_minutes,
  start_at: scheduled ? props.filters.start_at : '',
})
const hasRisk = props.device.availability.status !== 'NO_KNOWN_CONFLICT'
const durationNotice = computed(() => draft.duration_minutes === props.filters.duration_minutes
  && props.notices.some(({ code }) => code === 'DURATION_LIMIT'))
const startNotice = computed(() => draft.start_at === props.filters.start_at
  && props.notices.some(({ code }) => code === 'ADVANCE_WINDOW'))
const heading = ref(null)
const fieldErrors = ref({})
const error = ref('')
const rejectionDetails = ref(null)
const submitting = ref(false)
const lastAttempt = ref(null)
const attemptId = ref(null)
const verifiedTerminals = new Map()
let attemptPayload = null
let attemptDraft = ''
const canSubmit = computed(() => lastAttempt.value === null
  || lastAttempt.value.terminalRejection
  || JSON.stringify(draft) !== lastAttempt.value.draft)
const feedback = computed(() => lastAttempt.value?.draft === JSON.stringify(draft)
  ? lastAttempt.value : { error: error.value })

function clearFeedback(field) {
  if (field) attemptId.value = null
  if (field) delete fieldErrors.value[field]
  else fieldErrors.value = {}
  error.value = ''
  rejectionDetails.value = null
}

async function submit() {
  if (submitting.value || props.sessionPending || !canSubmit.value) return
  clearFeedback()
  lastAttempt.value = null
  submitting.value = true
  try {
    if (!attemptId.value) attemptId.value = crypto.randomUUID()
    attemptPayload = {
      request_id: attemptId.value,
      device_id: props.device.id,
      min_memory_gb: draft.min_memory_gb,
      duration_minutes: draft.duration_minutes,
      start_mode: props.filters.start_mode,
      ...(scheduled && { start_at: beijingStart(draft.start_at) }),
    }
    attemptDraft = JSON.stringify(draft)
    const requestId = attemptPayload.request_id
    const result = await props.submitApplication(attemptPayload)
    if (verifiedTerminals.has(requestId)) {
      reconcile({ request_id: requestId, result: verifiedTerminals.get(requestId) })
      return
    }
    lastAttempt.value = { draft: JSON.stringify(draft), request_id: attemptId.value, outcome: result }
    if (result.reservation) emit('reservation-confirmed')
    if (result.usage) emit('usage-confirmed')
  } catch (failure) {
    const known = verifiedTerminals.get(attemptPayload?.request_id)
    if (known) {
      reconcile({ request_id: attemptPayload.request_id, result: known })
      return
    }
    fieldErrors.value = applicationFieldErrors(failure)
    if (failure.code === 'RESERVATION_REJECTED' || failure.code === 'USE_REJECTED') {
      rejectionDetails.value = failure.payload
      // This button now represents an explicit new application, with the same
      // preserved input. Original-number retry remains available on the API.
      attemptId.value = null
    }
    if (failure.applicationUnaccepted) attemptId.value = null
    if (failure.code === 'APPLICATION_UNCONFIRMED') {
      lastAttempt.value = { draft: JSON.stringify(draft), request_id: attemptId.value, error: failure.message }
    } else if (!Object.keys(fieldErrors.value).length) {
      error.value = ['NETWORK_ERROR', 'RESPONSE_UNREADABLE'].includes(failure.code)
        ? '申请尚未确认，请重试'
        : failure.message
    }
  } finally {
    submitting.value = false
  }
}

function reconcile(receipt) {
  if (!receipt || receipt.request_id !== attemptPayload?.request_id) return
  verifiedTerminals.set(receipt.request_id, receipt.result)
  clearFeedback()
  const rejected = ['RESERVATION_REJECTED', 'USE_REJECTED'].includes(receipt.result.code)
  if (rejected) {
    rejectionDetails.value = receipt.result
    fieldErrors.value = applicationFieldErrors({ code: receipt.result.code, status: 409, payload: receipt.result })
    attemptId.value = null
  }
  lastAttempt.value = { draft: attemptDraft, request_id: receipt.request_id, error: '', outcome: receipt.result,
    recovered: true, terminalRejection: rejected }
}

watch(() => props.recoveredApplication, reconcile)

onMounted(() => heading.value.focus())
</script>

<template>
  <section class="application" aria-labelledby="application-title">
    <button type="button" class="application-dismiss" aria-label="关闭用卡申请" @click="emit('close')">关闭</button>
    <h5 id="application-title" ref="heading" tabindex="-1">{{ scheduled ? '提前预约' : '立即使用' }}</h5>
    <p class="device-name">{{ device.server }} · {{ device.gpu_identifier }}</p>
    <div v-if="hasRisk" class="application-risk">
      <span>查卡时的风险提示</span>
      <strong>{{ device.availability.label }}</strong>
      <ul>
        <li v-for="(reason, index) in device.availability.reasons" :key="index">{{ reason.message }}</li>
      </ul>
    </div>
    <form aria-labelledby="application-title" novalidate @submit.prevent="submit">
      <fieldset :disabled="submitting || sessionPending">
        <label for="application-memory">最低总显存（GB）</label>
        <input id="application-memory" v-model="draft.min_memory_gb" inputmode="decimal" required
          @input="clearFeedback('min_memory_gb')"
          :aria-invalid="fieldErrors.min_memory_gb ? 'true' : undefined"
          :aria-describedby="fieldErrors.min_memory_gb ? 'application-memory-error' : undefined">
        <p v-if="fieldErrors.min_memory_gb" id="application-memory-error" class="error" role="alert">
          {{ fieldErrors.min_memory_gb }}
        </p>

        <label for="application-duration">预计使用时长（分钟）</label>
        <input id="application-duration" v-model="draft.duration_minutes" inputmode="numeric" required
          @input="clearFeedback('duration_minutes')"
          :aria-invalid="fieldErrors.duration_minutes ? 'true' : undefined"
          :aria-describedby="fieldErrors.duration_minutes ? 'application-duration-error' : durationNotice ? 'application-duration-notice' : undefined">
        <p v-if="fieldErrors.duration_minutes" id="application-duration-error" class="error" role="alert">
          {{ fieldErrors.duration_minutes }}
        </p>
        <p v-else-if="durationNotice" id="application-duration-notice" class="application-notice">
          {{ scheduled ? '申请时长超限，请调整。' : '预计使用时长超出申请限制，请调整。' }}
        </p>

        <template v-if="scheduled">
          <label for="application-start">开始时间（北京时间，UTC+08:00）</label>
          <input id="application-start" v-model="draft.start_at" type="datetime-local" required
            @input="clearFeedback('start_at')"
            :aria-invalid="fieldErrors.start_at ? 'true' : undefined"
            :aria-describedby="fieldErrors.start_at ? 'application-start-error' : startNotice ? 'application-start-notice' : undefined">
          <p v-if="fieldErrors.start_at" id="application-start-error" class="error" role="alert">
            {{ fieldErrors.start_at }}
          </p>
          <p v-else-if="startNotice" id="application-start-notice" class="application-notice">
            开始时间超出提前预约窗口，请调整。
          </p>
        </template>
        <p v-else class="application-notice">以服务端收到申请的时刻为开始时间。</p>

        <div class="application-actions">
          <button type="submit" :disabled="!canSubmit">提交申请</button>
          <button type="button" class="close-button" @click="emit('close')">关闭申请</button>
        </div>
      </fieldset>
      <p v-if="submitting" role="status">处理中</p>
      <div v-if="feedback.outcome" role="status">
        <p v-if="feedback.recovered">已核对原申请结果；当前状态请查看预约或用卡列表。</p>
        <p>{{ feedback.outcome.message }}</p>
        <template v-if="feedback.outcome.reservation">
          <p>预约编号 {{ feedback.outcome.reservation.id }} · {{ feedback.outcome.reservation.server }} · {{ feedback.outcome.reservation.gpu_identifier }}</p>
          <p>确认时段（北京时间）{{ formatPeriod(feedback.outcome.reservation) }}</p>
        </template>
        <template v-if="feedback.outcome.usage">
          <p>{{ feedback.outcome.usage.server }} · {{ feedback.outcome.usage.gpu_identifier }}</p>
          <p>登记开始（北京时间）
            <time :datetime="feedback.outcome.usage.start_at">{{ formatTime(feedback.outcome.usage.start_at) }}</time>
          </p>
          <p>确认结束（北京时间）
            <time :datetime="feedback.outcome.usage.end_at">{{ formatTime(feedback.outcome.usage.end_at) }}</time>
          </p>
        </template>
      </div>
      <p v-if="feedback.error" class="error" role="alert">{{ feedback.error }}</p>
      <p v-if="!canSubmit && feedback.error">请在「原申请查询与重试」核对原编号。</p>
      <ApplicationRejectionDetails :key="rejectionDetails?.request_id" :result="rejectionDetails" :format-period="formatPeriod"
        :device-label="`${device.server} · ${device.gpu_identifier}`" :duration="draft.duration_minutes"
        :device-id="device.id" :account-id="accountId" :session-pending="sessionPending"
        @session-changed="(callback) => emit('session-changed', callback)" />
    </form>
  </section>
</template>

<style scoped>
.application {
  margin-top: 1rem;
  padding: 1rem;
  border: 1px solid var(--line);
  border-radius: 0.45rem;
  background: var(--surface-soft);
}

h5 {
  margin: 0;
  font-size: 1.15rem;
}

.device-name { margin: 0.25rem 0 1rem; }

.application-risk {
  margin-bottom: 1rem;
  padding: 0.65rem 0.75rem;
  border: 1px solid var(--warning-line);
  border-radius: 0.45rem;
  background: var(--warning-soft);
  color: var(--warning);
}

.application-risk span { display: block; margin-bottom: 0.2rem; font-size: 0.875rem; }
.application-risk ul { margin: 0.25rem 0 0; padding-inline-start: 1.25rem; }

.application-notice { margin: 0 0 0.5rem; color: var(--warning); }

fieldset {
  display: grid;
  gap: 0.45rem;
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}

.application-actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
.application-actions button { width: auto; }

.close-button {
  border-color: var(--control-border);
  background: var(--surface);
  color: var(--text-main);
}

.close-button:hover:not(:disabled) { background: var(--surface-soft); }
</style>
