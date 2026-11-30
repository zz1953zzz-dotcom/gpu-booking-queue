<script setup>
import { computed, ref } from 'vue'
import SystemIcon from './SystemIcon.vue'
const props=defineProps({devices:{type:Array,default:()=>[]},reservations:{type:Array,default:()=>[]}})
const emit=defineEmits(['open','navigate'])
const dayOf=value=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(value))
const today=dayOf(new Date())
const selectedDate=ref(props.reservations.map(x=>dayOf(x.start_at)).find(day=>day>=today)||today)
const mode=ref('timeline')
const validDate=computed(()=>/^\d{4}-\d{2}-\d{2}$/.test(selectedDate.value)&&Number.isFinite(Date.parse(selectedDate.value+'T00:00:00+08:00'))?selectedDate.value:today)
const start=computed(()=>Date.parse(validDate.value+'T00:00:00+08:00'))
const end=computed(()=>start.value+86400000)
const sameDay=computed(()=>props.reservations.filter(x=>Date.parse(x.start_at)<end.value&&Date.parse(x.end_at)>start.value))
const devices=computed(()=>[...props.devices].sort((a,b)=>a.server.localeCompare(b.server,'zh-CN')||a.gpu_identifier.localeCompare(b.gpu_identifier,'en',{numeric:true})))
const dateLabel=computed(()=>new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'long',day:'numeric',weekday:'long'}).format(new Date(start.value)))
const clock=value=>new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(new Date(value))
const records=device=>sameDay.value.filter(x=>x.device_id===device.id)
function move(amount){selectedDate.value=dayOf(start.value+amount*86400000)}
function position(item){
  const left=Math.max(0,Date.parse(item.start_at)-start.value)/86400000*100
  const right=Math.min(100,(Date.parse(item.end_at)-start.value)/86400000*100)
  return {left:left+'%',width:(right-left)+'%'}
}
</script>
<template>
  <section class="schedule-panel surface" aria-label="我的预约排程">
    <header class="surface-header"><div class="panel-title"><span class="panel-icon"><SystemIcon name="calendar" :size="20" /></span><div><h2>我的预约排程</h2><p>按设备查看本人的已确认时段</p></div></div><div class="view-switch" aria-label="排程显示方式"><button :aria-pressed="mode==='timeline'" @click="mode='timeline'"><SystemIcon name="calendar" :size="16" />时间轴</button><button :aria-pressed="mode==='list'" @click="mode='list'"><SystemIcon name="queue" :size="16" />列表</button></div></header>
    <div class="schedule-toolbar"><div class="schedule-date"><button class="icon-button" aria-label="前一天" @click="move(-1)"><SystemIcon name="back" :size="16" /></button><label class="sr-only" for="schedule-date">查看预约日期</label><input id="schedule-date" v-model="selectedDate" type="date" required @change="!selectedDate&&(selectedDate=today)"><button class="icon-button" aria-label="后一天" @click="move(1)"><SystemIcon name="chevron" :size="16" /></button><button class="text-button" @click="selectedDate=today">今天</button></div><span class="schedule-count"><i></i>已确认 {{ sameDay.length }} 条</span></div>
    <div v-if="mode==='timeline'" class="schedule-scroll"><div class="schedule-grid"><div class="schedule-axis"><span>设备 / 服务器</span><div><time v-for="hour in [0,6,12,18,24]" :key="hour" :style="{left:(hour/24*100)+'%'}">{{ String(hour).padStart(2,'0') }}:00</time></div></div>
      <div v-for="device in devices" :key="device.id" class="schedule-row"><div class="schedule-device"><span class="device-symbol"><SystemIcon name="chip" :size="18" /></span><div><strong>{{ device.gpu_identifier }}</strong><small>{{ device.server }}</small></div></div><div class="schedule-track"><span v-if="!records(device).length" class="schedule-idle">本日无本人预约</span><button v-for="item in records(device)" :key="item.id" class="schedule-booking" :style="position(item)" :title="`预约 #${item.id} · ${clock(item.start_at)}–${clock(item.end_at)}`" :aria-label="`打开预约 #${item.id}：${device.gpu_identifier}，${clock(item.start_at)}至${clock(item.end_at)}`" @click="emit('open',item)"><span>{{ clock(item.start_at) }}</span></button></div></div>
    </div></div>
    <div v-else class="table-scroll"><table class="system-table" aria-label="选定日期的预约"><thead><tr><th scope="col">设备</th><th scope="col">已确认时段</th><th scope="col">办理</th></tr></thead><tbody><tr v-for="item in sameDay" :key="item.id"><td><strong>{{ item.gpu_identifier }}</strong><small>{{ item.server }}</small></td><td>{{ clock(item.start_at) }} — {{ clock(item.end_at) }}</td><td><button class="text-button" :aria-label="`打开预约 #${item.id}`" @click="emit('open',item)">查看详情</button></td></tr><tr v-if="!sameDay.length"><td colspan="3" class="empty-cell">所选日期暂无本人已确认预约。</td></tr></tbody></table></div>
    <footer class="schedule-footer"><span><SystemIcon name="info" :size="15" />{{ dateLabel }}，北京时间；仅显示本人预约。</span><button class="text-button" @click="emit('navigate','reservations')">全部预约<SystemIcon name="chevron" :size="14" /></button></footer>
  </section>
</template>
