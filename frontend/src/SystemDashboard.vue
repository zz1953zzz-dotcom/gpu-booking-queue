<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isDeviceList, listNotifications, listReservations, listUses, listWaits, request } from './api.js'
import SystemIcon from './SystemIcon.vue'
const props = defineProps({ account: Object, sessionPending: Boolean, revision: Number, active: Boolean })
const emit = defineEmits(['navigate', 'session-changed'])
const loading = ref(false), error = ref(''), refreshed = ref(''), data = ref(null)
let controller = null, run = 0
const member = computed(() => props.account.roles.includes('member'))
const activeUses = computed(() => data.value?.uses.filter(x => x.status === 'IN_USE') || [])
const upcoming = computed(() => (data.value?.reservations || []).filter(x => x.status === 'CONFIRMED').sort((a,b) => new Date(a.start_at)-new Date(b.start_at)))
const currentWaits = computed(() => data.value?.waits.filter(x => ['WAITING','READY','PROCESSING','AFFECTED'].includes(x.status)) || [])
const metrics = computed(() => member.value ? [
  { title:'设备资源', value:data.value?.devices.length, icon:'server', view:'search', note:'已登记、可查询的设备' },
  { title:'我的有效预约', value:upcoming.value.length, icon:'calendar', view:'reservations', note:'已确认的预约安排' },
  { title:'正在使用', value:activeUses.value.length, icon:'activity', view:'usage', note:'尚未登记释放的用卡' },
  { title:'当前等待', value:currentWaits.value.length, icon:'queue', view:'waiting', note:'含待领取和受影响记录' },
] : [
  { title:'已登记 GPU', value:data.value?.devices.length, icon:'chip', view:'devices', note:'设备台账中的实际记录' },
  { title:'所属服务器', value:new Set(data.value?.devices.map(x => x.server)).size, icon:'server', view:'devices', note:'按服务器名称去重' },
  { title:'资料待补充', value:data.value?.devices.filter(x => !x.model || !x.memory_gb).length, icon:'info', view:'devices', note:'型号或总显存尚未填写' },
  { title:'站内提醒', value:data.value?.notifications.length, icon:'bell', view:'notifications', note:'当前账号可见提醒' },
])
const format = value => new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(value))
async function refresh() {
  if (props.sessionPending) return
  controller?.abort(); controller = new AbortController(); const id = ++run
  loading.value = true; error.value = ''
  try {
    const signal = controller.signal
    const notices = listNotifications(props.account.id,signal)
    let result
    if(member.value) {
      const [reservations,uses,waits,notifications] = await Promise.all([listReservations(props.account.id,signal),listUses(props.account.id,signal),listWaits(props.account.id,signal),notices])
      result = { devices:reservations.devices,reservations:reservations.reservations,uses,waits:waits.waits,notifications:notifications.notifications }
    } else {
      const [devices,notifications] = await Promise.all([request('devices',{headers:{'X-Device-Session':props.account.deviceSession},signal}),notices])
      if(!isDeviceList(devices)) throw new Error('设备资料尚未核对，请重新读取')
      result={devices:devices.devices,reservations:[],uses:[],waits:[],notifications:notifications.notifications}
    }
    if(id !== run) return
    data.value=result;refreshed.value=new Intl.DateTimeFormat('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(new Date())
  } catch(failure) {
    if(id !== run || failure.name==='AbortError') return
    error.value=failure.message
    if(['AUTH_REQUIRED','SESSION_EXPIRED','SESSION_CHANGED','FORBIDDEN'].includes(failure.code)) emit('session-changed')
  } finally { if(id===run) loading.value=false }
}
watch(() => [props.active,props.sessionPending,props.revision], () => {if(props.active && !props.sessionPending) refresh()})
onMounted(refresh)
onBeforeUnmount(() => {run++;controller?.abort()})
</script>
<template>
  <section class="dashboard" aria-label="工作台概览">
    <div class="dashboard-greeting"><div><h2>{{ member?'我的资源安排':'课题组资源概览' }}</h2><p>{{ member?'核对有效预约、当前用卡与交接等待。':'集中查看设备资料和当前账号的站内提醒。' }}</p></div><div class="dashboard-update"><span v-if="refreshed">最近更新 {{ refreshed }}</span><button class="button-secondary" :disabled="loading || sessionPending" @click="refresh"><SystemIcon name="refresh" :size="16" />{{ loading?'正在更新':'刷新概览' }}</button><button class="dashboard-primary" @click="emit('navigate',member?'search':'devices')"><SystemIcon :name="member?'search':'server'" :size="17" />{{ member?'查询与申请':'设备台账' }}</button></div></div>
    <p v-if="error" class="error" role="alert">{{ error }}。请点击“刷新概览”重试，旧数据仅供参考。</p>
    <div class="metric-grid"><button v-for="metric in metrics" :key="metric.title" class="metric" @click="emit('navigate',metric.view)"><span class="metric-icon"><SystemIcon :name="metric.icon" :size="23" /></span><span class="metric-label">{{ metric.title }}</span><strong>{{ data ? metric.value : '—' }}</strong><small>{{ metric.note }}</small></button></div>
    <div class="dashboard-columns">
      <section class="surface"><header class="surface-header"><div><h2>{{ member?'近期预约':'设备资源台账' }}</h2><p>{{ member?'当前账号已确认的预约安排':'集中维护服务器、GPU型号与总显存' }}</p></div><button class="text-button" @click="emit('navigate',member?'reservations':'devices')">查看全部<SystemIcon name="chevron" :size="16" /></button></header>
        <div class="table-scroll"><table v-if="member" class="system-table"><thead><tr><th>设备</th><th>预约时段（北京时间）</th><th>状态</th></tr></thead><tbody><tr v-for="item in upcoming.slice(0,5)" :key="item.id"><td><strong>{{ item.gpu_identifier }}</strong><small>{{ item.server }}</small></td><td>{{ format(item.start_at) }} — {{ format(item.end_at) }}</td><td><span class="status-pill">已确认</span></td></tr><tr v-if="!upcoming.length"><td colspan="3"><div class="empty-state"><SystemIcon name="calendar" :size="32" /><h3>{{ loading?'正在读取预约':'暂无有效预约' }}</h3><p>需要使用设备时，从“设备查询与申请”开始。</p><button v-if="!loading" @click="emit('navigate','search')">查询设备</button></div></td></tr></tbody></table>
          <table v-else class="system-table"><thead><tr><th>GPU / 服务器</th><th>型号</th><th>总显存</th></tr></thead><tbody><tr v-for="device in data?.devices.slice(0,6) || []" :key="device.id"><td><strong>{{ device.gpu_identifier }}</strong><small>{{ device.server }}</small></td><td>{{ device.model || '待补填' }}</td><td>{{ device.memory_gb ? device.memory_gb+' GB':'待补填' }}</td></tr><tr v-if="!data?.devices.length"><td colspan="3" class="empty-cell">{{ loading?'正在读取设备…':'尚未登记设备，请进入设备台账登记。' }}</td></tr></tbody></table>
        </div>
      </section>
      <aside class="dashboard-side"><section class="surface"><header class="surface-header"><div><h2>快捷办理</h2><p>从常用业务直接进入</p></div></header><div class="shortcut-list"><button @click="emit('navigate','search')"><span class="shortcut-symbol"><SystemIcon name="search" /></span><span><strong>查询设备与空档</strong><small>按时段、时长和总显存筛选</small></span><SystemIcon name="chevron" :size="17" /></button><button v-if="member" @click="emit('navigate','waiting')"><span class="shortcut-symbol"><SystemIcon name="queue" /></span><span><strong>排队与领取</strong><small>核对顺序、分配与领取截止</small></span><SystemIcon name="chevron" :size="17" /></button><button v-else @click="emit('navigate','preview')"><span class="shortcut-symbol"><SystemIcon name="calendar" /></span><span><strong>维护影响预览</strong><small>先核对影响，再协调安排</small></span><SystemIcon name="chevron" :size="17" /></button><button @click="emit('navigate','coordination')"><span class="shortcut-symbol"><SystemIcon name="team" /></span><span><strong>安排协调</strong><small>查看方案及本人确认状态</small></span><SystemIcon name="chevron" :size="17" /></button></div></section>
      <section class="surface dashboard-notices"><header class="surface-header"><div><h2>最近提醒</h2><p>当前账号可见的交接信息</p></div><button class="text-button" @click="emit('navigate','notifications')">查看<SystemIcon name="chevron" :size="14" /></button></header><div v-if="!data?.notifications.length" class="quiet-empty"><SystemIcon name="bell" :size="21" /><div><strong>{{ loading?'正在读取提醒':'暂无站内提醒' }}</strong><p>有用卡或交接事件时可在这里核对。</p></div></div><div v-for="notice in data?.notifications.slice(0,3) || []" :key="notice.id" class="notice-row"><SystemIcon name="bell" :size="20" /><div><strong>{{ notice.device.gpu_identifier }} · {{ notice.device.server }}</strong><p>{{ notice.message }}</p><time>{{ format(notice.created_at) }}</time></div></div></section></aside>
    </div>
  </section>
</template>
