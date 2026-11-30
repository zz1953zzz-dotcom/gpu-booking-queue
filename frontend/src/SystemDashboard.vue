<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isDeviceList, listNotifications, listReservations, listUses, listWaits, request } from './api.js'
import SystemIcon from './SystemIcon.vue'
import ReservationSchedule from './ReservationSchedule.vue'
const props = defineProps({ account: Object, sessionPending: Boolean, revision: Number, active: Boolean })
const emit = defineEmits(['navigate', 'session-changed', 'open-record'])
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
const serverGroups=computed(()=>[...new Set((data.value?.devices||[]).map(x=>x.server))].map(server=>({server,devices:data.value.devices.filter(x=>x.server===server)})))
const nextReservations=computed(()=>upcoming.value.slice(0,2))
function openReservation(item){emit('open-record',{record:{type:'reservation',id:item.id}})}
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
    <div class="dashboard-context"><span class="workspace-identity"><SystemIcon :name="member?'calendar':'server'" :size="17" />{{ member?'我的资源安排':'课题组资源台账' }}</span><div class="dashboard-update"><span v-if="refreshed">更新于 {{ refreshed }}</span><button class="button-secondary" :disabled="loading||sessionPending" @click="refresh"><SystemIcon name="refresh" :size="16" />{{ loading?'正在更新':'刷新概览' }}</button><button @click="emit('navigate',member?'search':'devices')"><SystemIcon name="plus" :size="17" />{{ member?'预约设备':'登记与维护设备' }}</button></div></div>
    <p v-if="error" class="error" role="alert">{{ error }}。请点击“刷新概览”重试，旧数据仅供参考。</p>
    <div class="metric-grid"><button v-for="metric in metrics" :key="metric.title" class="metric" @click="emit('navigate',metric.view)"><span class="metric-icon"><SystemIcon :name="metric.icon" :size="22" /></span><div><span class="metric-label">{{ metric.title }}</span><strong>{{ data?metric.value:'—' }}</strong></div><SystemIcon class="metric-arrow" name="chevron" :size="15" /></button></div>
    <div class="workbench-grid"><div class="workbench-primary">
      <ReservationSchedule v-if="member&&data" :devices="data.devices" :reservations="upcoming" @open="openReservation" @navigate="emit('navigate',$event)" />
      <section v-else-if="member" class="surface workbench-loading" role="status">正在读取预约排程…</section>
      <section v-else class="surface server-inventory" aria-label="服务器分组台账"><header class="surface-header"><div class="panel-title"><span class="panel-icon"><SystemIcon name="server" /></span><div><h2>服务器与 GPU</h2><p>按服务器集中查看硬件资料</p></div></div><button class="text-button" @click="emit('navigate','devices')">管理台账<SystemIcon name="chevron" :size="14" /></button></header><div v-if="loading&&!data" class="empty-cell">正在读取设备台账…</div><section v-for="group in serverGroups" :key="group.server" class="server-group"><header><strong><SystemIcon name="server" :size="17" />{{ group.server }}</strong><span>{{ group.devices.length }} 张 GPU</span></header><div v-for="device in group.devices" :key="device.id" class="inventory-device"><span class="device-symbol"><SystemIcon name="chip" /></span><div><strong>{{ device.gpu_identifier }}</strong><small>{{ device.model||'型号待补填' }}</small></div><span class="inventory-memory"><strong>{{ device.memory_gb??'—' }}</strong><small>GB 总显存</small></span><span class="record-state" :data-tone="device.model&&device.memory_gb?'positive':'attention'">{{ device.model&&device.memory_gb?'资料完整':'待补填' }}</span><button class="icon-button" :aria-label="`查看${group.server}的${device.gpu_identifier}台账`" @click="emit('navigate','devices')"><SystemIcon name="chevron" :size="17" /></button></div></section><p v-if="data&&!data.devices.length" class="empty-cell">暂无设备，请进入设备台账登记。</p><footer class="inventory-footer"><SystemIcon name="info" :size="15" />这里展示登记资料；用卡与冲突请按时段查询。</footer></section>
    </div><aside class="workbench-side">
      <section v-if="member" class="surface next-arrangements"><header class="surface-header"><div class="panel-title"><span class="panel-icon"><SystemIcon name="activity" :size="19" /></span><h2>{{ activeUses.length?'当前用卡':'接下来的预约' }}</h2></div><button class="text-button" @click="emit('navigate',activeUses.length?'usage':'reservations')">全部</button></header><template v-if="activeUses.length"><div v-for="use in activeUses.slice(0,2)" :key="use.id" class="arrangement-row"><span class="status-dot"></span><div><strong>{{ use.gpu_identifier }}</strong><p>{{ use.server }}</p><small>确认至 {{ format(use.end_at) }}</small></div><button class="text-button" @click="emit('navigate','usage')">办理</button></div></template><template v-else><button v-for="item in nextReservations" :key="item.id" class="arrangement-row" @click="openReservation(item)"><span class="agenda-date"><strong>{{ new Date(item.start_at).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',day:'2-digit'}) }}</strong><small>{{ new Date(item.start_at).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',month:'short'}) }}</small></span><span><strong>{{ item.gpu_identifier }}</strong><small>{{ item.server }}</small><time>{{ format(item.start_at) }}</time></span><SystemIcon name="chevron" :size="15" /></button><p v-if="data&&!nextReservations.length" class="small-empty">暂无已确认预约，可从设备查询开始。</p></template></section>
      <section class="surface quick-service"><header class="surface-header"><div><h2>快捷办理</h2><p>{{ member?'从查询到交接，按需要办理':'设备与安排的常用管理入口' }}</p></div></header><div class="service-grid"><button @click="emit('navigate','search')"><SystemIcon name="search" :size="22" /><strong>查询设备</strong></button><button @click="emit('navigate',member?'waiting':'preview')"><SystemIcon :name="member?'queue':'calendar'" :size="22" /><strong>{{ member?'排队领取':'维护预览' }}</strong></button><button @click="emit('navigate','coordination')"><SystemIcon name="team" :size="22" /><strong>安排协调</strong></button><button @click="emit('navigate',member?'recovery':'faults')"><SystemIcon :name="member?'history':'tool'" :size="22" /><strong>{{ member?'申请恢复':'故障恢复' }}</strong></button></div></section>
      <section class="surface dashboard-notices"><header class="surface-header"><div class="panel-title"><SystemIcon name="bell" :size="19" /><h2>站内提醒</h2></div><button class="text-button" @click="emit('navigate','notifications')">消息中心</button></header><div v-if="!data?.notifications.length" class="quiet-empty"><span class="notice-empty-icon"><SystemIcon name="check" :size="20" /></span><div><strong>{{ loading?'正在读取':'暂无新的提醒' }}</strong><p>交接和安排变动将在这里显示</p></div></div><div v-for="notice in data?.notifications.slice(0,2)||[]" :key="notice.id" class="notice-row"><div><strong>{{ notice.device.gpu_identifier }}</strong><p>{{ notice.message }}</p><time>{{ format(notice.created_at) }}</time></div></div></section>
    </aside></div>
  </section>
</template>
