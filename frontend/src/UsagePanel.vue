<script setup>
import SystemIcon from './SystemIcon.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import ManagementTable from './ManagementTable.vue'
import { useRecordWorkspace } from './useRecordWorkspace.js'
import { beijingStart, estimateUse, extendUse, listUses, releaseUse, savedUseExtensions } from './api.js'

const props = defineProps({
  accountId: { type: Number, required: true },
  revision: { type: Number, required: true },
  sessionPending: Boolean,
  notificationTarget: Object,
})
const emit = defineEmits(['session-changed', 'usage-changed'])
const uses = ref([])
const selectedRecordId=ref(null)
const workspaceRoot=ref(null)
const useColumns=[{key:'device',label:'设备 / 服务器'},{key:'period',label:'确认用卡时段（北京时间）'},{key:'status',label:'状态'}]
const useRows=computed(()=>uses.value.map(item=>({id:item.id,device:item.gpu_identifier+'\n'+item.server,period:formatTime(item.start_at)+'\n至 '+formatTime(item.end_at),status:item.display_status||(item.status==='RELEASED'?'已结束':'使用中')})))
const recovery = ref({})
const loaded = ref(false)
const loading = ref(false)
const saving = ref(false)
const identityUnverified = ref(false)
const hidden = computed(() => props.sessionPending || identityUnverified.value)
const form = ref(null)
useRecordWorkspace(workspaceRoot,selectedRecordId,()=>!saving.value&&!form.value,()=>{selectedRecordId.value=null})
const heading = ref(null)
const error = ref('')
const notice = ref('')
const lifetime = new AbortController()
let readRevision = -1
let successfulReadRevision = -1
let handledNotification = null

const timeFormat = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

function formatTime(value) {
  return timeFormat.format(new Date(value))
}

function conflictSource(conflict) {
  const labels = { reservation: '预约', deviceissue: '设备状态', deviceuse: '用卡', claimhold: '领取预留' }
  return `${labels[conflict.source.type] || '安排'} #${conflict.source.id}`
}

function localInput(value) {
  if (!value) return ''
  const beijingOffset = 8 * 60 * 60 * 1000
  return new Date(Date.parse(value) + beijingOffset).toISOString().slice(0, 19)
}

function acceptRelease(use) {
  notice.value = `已于 ${formatTime(use.released_at)} 登记释放（北京时间）`
}

async function checkIdentity(failure) {
  if (!['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) return
  identityUnverified.value = true
  await nextTick()
  if (lifetime.signal.aborted) return
  emit('session-changed', (accountId) => {
    if (!lifetime.signal.aborted && accountId === props.accountId) identityUnverified.value = false
  })
}

function refreshRecovery() {
  recovery.value = Object.fromEntries(uses.value.map((use) => [use.id, savedUseExtensions(props.accountId, use.id)]))
}

async function refresh({ afterSettlement = false } = {}) {
  if (loading.value || (saving.value && !afterSettlement) || hidden.value) return
  readRevision = props.revision
  const responseRevision = props.revision
  loading.value = true
  error.value = ''
  try {
    const records = await listUses(props.accountId, lifetime.signal)
    if (lifetime.signal.aborted) return
    const activeEnds = new Map(uses.value.filter((use) => use.status === 'IN_USE').map((use) => [use.id, use.end_at]))
    uses.value = records
    successfulReadRevision = responseRevision
    refreshRecovery()
    loaded.value = true
    if (form.value) {
      const current = records.find((use) => use.id === form.value.use.id)
      if (current?.status === 'RELEASED' && form.value.mode !== 'extend') {
        if (form.value.mode === 'release') acceptRelease(current)
        form.value = null
      } else if (!current) {
        form.value = null
      } else if (form.value.mode === 'estimate') {
        const freshEstimate = localInput(current.estimated_end_at)
        if (form.value.estimate === form.value.originalEstimate) {
          form.value.estimate = freshEstimate
        } else if (freshEstimate !== form.value.originalEstimate) {
          error.value = '预计结束已在另一页更新，已保留本页输入，请核对后再保存'
        }
        form.value.use = current
        form.value.originalEstimate = freshEstimate
      } else if (form.value.mode === 'extend') {
        form.value.use = current
      }
    }
    if (records.some((use) => activeEnds.has(use.id)
      && (use.status === 'RELEASED' || use.end_at !== activeEnds.get(use.id)))) {
      emit('usage-changed')
    }
  } catch (failure) {
    if (lifetime.signal.aborted) return
    error.value = failure.message
    await checkIdentity(failure)
  } finally {
    loading.value = false
  }
}

function open(use, mode, savedRequest = null) {
  if (hidden.value || saving.value || loading.value || form.value) return
  error.value = ''
  notice.value = ''
  const estimate = localInput(use.estimated_end_at)
  const pending = mode === 'extend' ? savedRequest || savedUseExtensions(props.accountId, use.id)[0] : null
  form.value = { use, mode, estimate, originalEstimate: estimate, minutes: pending?.duration_minutes ?? '30',
    request: pending, unknown: !!pending, conflicts: [] }
  if (pending) error.value = '续用结果还没确认，已恢复原编号和参数，可重试原续用申请'
  void nextTick(() => heading.value?.focus())
}

async function submit() {
  const current = form.value
  if (!current || hidden.value || loading.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    if (current.mode === 'extend') {
      const minutes = String(current.minutes)
      if (!current.request || String(current.request.duration_minutes) !== minutes
        || (!current.unknown && current.request.expected_end_at !== current.use.end_at)) {
        current.request = { request_id: crypto.randomUUID(), expected_end_at: current.use.end_at,
          duration_minutes: minutes }
      }
      const reply = await extendUse(props.accountId, current.use, current.request, lifetime.signal)
      if (lifetime.signal.aborted) return
      form.value = null
      notice.value = `已确认续用 ${reply.approved_minutes} 分钟，确认至 ${formatTime(reply.usage.end_at)}（北京时间）`
      refreshRecovery()
      emit('usage-changed')
      await refresh({ afterSettlement: true })
      return
    }
    const estimate = current.estimate === current.originalEstimate ? current.use.estimated_end_at
      : beijingStart(current.estimate) || null
    const released = current.mode === 'release'
    const use = await (released ? releaseUse(props.accountId, current.use, lifetime.signal)
      : estimateUse(props.accountId, current.use, estimate, lifetime.signal))
    if (lifetime.signal.aborted) return
    uses.value = uses.value.map((record) => record.id === use.id ? use : record)
    form.value = null
    if (released) {
      acceptRelease(use)
      emit('usage-changed')
    } else {
      notice.value = '预计结束已更新'
      emit('usage-changed')
    }
  } catch (failure) {
    if (lifetime.signal.aborted) return
    error.value = failure.message
    if (current.mode === 'extend') {
      current.unknown = failure.extensionSettled ? false
        : current.unknown || failure.code === 'USE_EXTENSION_UNCONFIRMED'
      current.conflicts = failure.payload?.conflicts || []
      if (failure.payload?.remaining_extension_minutes !== undefined) {
        current.use.remaining_extension_minutes = failure.payload.remaining_extension_minutes
      }
      if (failure.extensionSettled || !current.unknown) current.request = null
      refreshRecovery()
    }
    await checkIdentity(failure)
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  window.addEventListener('storage', refreshRecovery)
  void refresh()
})
watch([() => props.notificationTarget, uses, loading, saving, hidden], async () => {
  const target = props.notificationTarget
  if (!target || target.type !== 'use' || target.nonce === handledNotification
    || hidden.value || loading.value || saving.value || successfulReadRevision !== props.revision) return
  const use = uses.value.find((item) => item.id === target.id)
  if (!use) return
  handledNotification = target.nonce
  selectedRecordId.value=use.id
  form.value = null
  if (use.status === 'IN_USE') open(use, 'release')
  await nextTick()
  document.getElementById(`use-record-${use.id}`)?.scrollIntoView({ block: 'center' })
}, { flush: 'post' })

watch([() => props.revision, loading, saving, hidden], () => {
  if (readRevision !== props.revision) void refresh()
})
onUnmounted(() => {
  window.removeEventListener('storage', refreshRecovery)
  lifetime.abort()
})
</script>

<template>
  <section ref="workspaceRoot" v-show="!hidden" class="usage-panel" aria-labelledby="usage-title">
    <h2 id="usage-title">我的用卡</h2>
    <button v-show="selectedRecordId===null" type="button" :disabled="loading || saving" @click="refresh">刷新用卡</button>
    <p v-if="loading" role="status">正在读取用卡…</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <ManagementTable :inert="selectedRecordId!==null" name="用卡记录" noun="用卡" :rows="useRows" :columns="useColumns" :selected-id="selectedRecordId" :busy="loading" :selection-disabled="saving||!!form" empty-text="暂无用卡记录，可从预约登记开始或申请立即使用。" @select="selectedRecordId=$event" @filter-change="!form&&!saving&&(selectedRecordId=null)" />
    <div v-show="selectedRecordId!==null" class="record-detail-workspace" aria-label="用卡详情与办理" role="region">
    <header class="record-detail-title"><div><span>用卡办理</span><h3>用卡 #{{ selectedRecordId }}</h3></div><div class="record-detail-tools"><button type="button" class="button-secondary" :disabled="loading || saving" @click="refresh">刷新用卡</button><button class="button-secondary" :disabled="saving||!!form" @click="selectedRecordId=null">关闭用卡详情</button></div></header>
    <ul v-if="uses.length" class="usage-list">
      <li v-for="use in uses" v-show="selectedRecordId===use.id" :id="`use-record-${use.id}`" :key="use.id" tabindex="-1">
        <header class="record-resource-summary"><span class="resource-gpu-icon"><SystemIcon name="activity" :size="27"/></span><div><strong>{{ use.server }} · {{ use.gpu_identifier }}</strong><small>用卡记录 #{{ use.id }}</small></div><span class="record-state" :data-tone="use.status==='IN_USE'?'positive':'quiet'">{{ use.display_status || (use.status === 'RELEASED' ? '已结束' : '使用中') }}</span></header><h4 class="record-section-heading">确认时段与续用额度</h4>
        <p v-if="use.fault">故障 #{{ use.fault.id }} · {{ use.fault.reason || '原因待确认' }}</p>
        <dl>
          <div><dt>登记开始</dt><dd>{{ formatTime(use.start_at) }}</dd></div>
          <div><dt>确认用卡至</dt><dd>{{ formatTime(use.end_at) }}</dd></div>
          <div><dt>初始确认时长</dt><dd>{{ use.initial_confirmed_duration_minutes }} 分钟</dd></div>
          <div><dt>已获批续用</dt><dd>{{ use.approved_extension_minutes }} 分钟</dd></div>
          <div><dt>累计确认时长</dt><dd>{{ use.confirmed_duration_minutes }} 分钟</dd></div>
          <div><dt>剩余续用额度</dt><dd>{{ use.remaining_extension_minutes }} 分钟</dd></div>
          <div><dt>预计结束</dt><dd>{{ use.estimated_end_at ? formatTime(use.estimated_end_at) : '未填写，需联系确认' }}</dd></div>
          <div v-if="use.estimate_updated_at"><dt>预计信息更新时间</dt><dd>{{ formatTime(use.estimate_updated_at) }}</dd></div>
          <div v-if="use.released_at"><dt>实际释放</dt><dd>{{ formatTime(use.released_at) }}</dd></div>
        </dl>
        <div v-if="use.status === 'IN_USE'" class="usage-actions">
          <button type="button" :disabled="loading || saving || !!form" @click="open(use, 'estimate')">更新预计结束</button>
          <button type="button" :disabled="loading || saving || !!form" @click="open(use, 'extend')">申请续用</button>
          <button type="button" :disabled="loading || saving || !!form" @click="open(use, 'release')">登记释放</button>
        </div>
        <div v-if="recovery[use.id]?.length" class="usage-actions" aria-label="待核对的续用申请">
          <button v-for="pending in recovery[use.id]" :key="pending.request_id" type="button"
            :disabled="loading || saving || !!form" @click="open(use, 'extend', pending)">
            核对续用申请 #{{ pending.request_id }}
          </button>
        </div>
      </li>
    </ul>
    <p v-if="notice" role="status">{{ notice }}</p>
    <section v-if="form" class="usage-editor" aria-labelledby="usage-editor-title">
      <h3 id="usage-editor-title" ref="heading" tabindex="-1">
        {{ form.mode === 'estimate' ? '更新预计结束' : form.mode === 'extend' ? '申请续用' : '登记释放' }} #{{ form.use.id }}
      </h3>
      <p>{{ form.use.server }} · {{ form.use.gpu_identifier }}</p>
      <form aria-labelledby="usage-editor-title" @submit.prevent="submit">
        <template v-if="form.mode === 'estimate'">
          <label for="usage-estimate">预计结束（可选，北京时间）</label>
          <input id="usage-estimate" v-model="form.estimate" type="datetime-local" step="1" :disabled="saving || loading">
        </template>
        <template v-if="form.mode === 'extend'">
          <p v-if="form.unknown && form.request">
            核对原申请，从 {{ formatTime(form.request.expected_end_at) }} 申请延长 {{ form.request.duration_minutes }} 分钟。
          </p>
          <p>当前确认结束 {{ formatTime(form.use.end_at) }}，最多还可申请 {{ form.use.remaining_extension_minutes }} 分钟。</p>
          <label for="usage-extension-minutes">续用时长（分钟）</label>
          <input id="usage-extension-minutes" v-model="form.minutes" type="number" min="1" step="1" required :disabled="saving || loading">
          <p v-if="form.request">请求编号：{{ form.request.request_id }}</p>
          <p v-if="form.unknown">原结果待确认；保留时长重试使用原编号，修改时长后提交为新申请。</p>
          <ul v-if="form.conflicts.length" aria-label="续用冲突">
            <li v-for="(conflict, index) in form.conflicts" :key="index">
              {{ conflict.message }}：{{ formatTime(conflict.overlap.start_at) }} 至 {{ formatTime(conflict.overlap.end_at) }}（北京时间）
              <span v-if="conflict.source"> · {{ conflictSource(conflict) }}</span>
            </li>
          </ul>
        </template>
        <div class="usage-actions">
          <button type="submit" :disabled="saving || loading || hidden">{{ form.mode === 'estimate' ? '保存预计结束' : form.mode === 'extend' ? (form.unknown && String(form.request?.duration_minutes) === String(form.minutes) ? '重试原续用申请' : '提交续用申请') : '确认释放' }}</button>
          <button type="button" :disabled="saving || loading" @click="form = null">关闭</button>
        </div>
      </form>
    </section>
    </div>
  </section>
</template>

<style scoped>
.usage-panel { margin-top: 1.2rem; }
.usage-panel > button { width: auto; }
.usage-list { list-style: none; padding: 0; display: grid; gap: 0.65rem; }
.usage-list > li, .usage-editor { border: 1px solid var(--line); border-radius: 0.6rem; padding: 0.85rem; }
.usage-list dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: 0.55rem; }
.usage-list dd { margin: 0.25rem 0 0; }
.usage-actions { display: flex; flex-wrap: wrap; gap: 0.55rem; margin-top: 0.65rem; }
.usage-actions button { width: auto; }
</style>
