<script setup>
import { computed, ref, watch } from 'vue'
import SystemIcon from './SystemIcon.vue'
const props=defineProps({
  name:{type:String,required:true},noun:{type:String,required:true},
  rows:{type:Array,required:true},columns:{type:Array,required:true},
  selectedId:Number,busy:Boolean,selectionDisabled:Boolean,
  emptyText:{type:String,default:'暂无记录'},pageSize:{type:Number,default:6},
})
const emit=defineEmits(['select','filter-change'])
const keyword=ref(''),status=ref(''),page=ref(1)
const sortKey=ref('id'),sortDirection=ref('asc')
const collator=new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'})
const statuses=computed(()=>[...new Set(props.rows.map(row=>row.status).filter(Boolean))])
const filtered=computed(()=>props.rows.filter(row=>(!status.value||row.status===status.value)
  &&Object.values(row).some(value=>String(value??'').toLocaleLowerCase().includes(keyword.value.trim().toLocaleLowerCase()))))
const pages=computed(()=>Math.max(1,Math.ceil(filtered.value.length/props.pageSize)))
const ordered=computed(()=>[...filtered.value].sort((a,b)=>(sortDirection.value==='asc'?1:-1)*(typeof a[sortKey.value]==='number'&&typeof b[sortKey.value]==='number'?a[sortKey.value]-b[sortKey.value]:collator.compare(String(a[sortKey.value]??''),String(b[sortKey.value]??'')))))
const shown=computed(()=>ordered.value.slice((page.value-1)*props.pageSize,page.value*props.pageSize))
function sort(key){if(sortKey.value===key)sortDirection.value=sortDirection.value==='asc'?'desc':'asc';else{sortKey.value=key;sortDirection.value='asc'}page.value=1}
function sortState(key){return sortKey.value===key?(sortDirection.value==='asc'?'ascending':'descending'):'none'}
watch([keyword,status],()=>{page.value=1;emit('filter-change')})
watch(pages,value=>{if(page.value>value)page.value=value})
watch(()=>props.selectedId,id=>{const index=ordered.value.findIndex(row=>row.id===id);if(index>=0)page.value=Math.floor(index/props.pageSize)+1})
function tone(value){return /未释放|逾期|受影响|受阻|待补填|处理中/.test(value)?'attention':/已确认|使用中|待领取|资料完整/.test(value)?'positive':/取消|结束|结案|释放/.test(value)?'quiet':'attention'}
</script>
<template>
  <section class="management-records" :aria-label="name+'查询'" :aria-busy="busy">
    <header class="record-caption"><div class="panel-title"><span class="panel-icon"><SystemIcon :name="noun==='预约'?'calendar':noun==='设备'?'server':noun==='等待'?'queue':'activity'" :size="20"/></span><h3>{{ name }}</h3><span class="record-total" aria-live="polite" aria-atomic="true">{{ filtered.length }} 条</span></div><slot name="actions"/></header>
    <div class="record-status-tabs" :aria-label="noun+'状态快捷筛选'"><button :disabled="busy" :aria-pressed="status===''" @click="status=''">全部<span>{{ rows.length }}</span></button><button v-for="value in statuses" :key="value" :disabled="busy" :aria-pressed="status===value" @click="status=value">{{ value }}<span>{{ rows.filter(row=>row.status===value).length }}</span></button></div>
    <div class="record-filterbar">
      <div><label :for="noun+'-keyword'">{{ noun }}关键词</label><div class="record-search-input"><SystemIcon name="search" :size="17"/><input :id="noun+'-keyword'" v-model="keyword" type="search" placeholder="搜索编号、服务器或 GPU" :disabled="busy"></div></div>
      <div><label :for="noun+'-status'">{{ noun }}状态筛选</label><select :id="noun+'-status'" v-model="status" :disabled="busy"><option value="">全部状态</option><option v-for="value in statuses" :key="value" :value="value">{{ value }}</option></select></div>
      <button class="button-secondary" :disabled="busy||(!keyword&&!status)" @click="keyword='';status=''">重置筛选</button>
    </div>
    <div class="record-table-scroll"><table class="management-table" :aria-label="name"><thead><tr><th scope="col" :aria-sort="sortState('id')"><button :aria-label="'按编号排序'" @click="sort('id')">编号<span aria-hidden="true">{{ sortKey==='id'?(sortDirection==='asc'?'↑':'↓'):'↕' }}</span></button></th><th v-for="column in columns" :key="column.key" scope="col" :aria-sort="sortState(column.key)"><button :aria-label="'按'+column.label+'排序'" @click="sort(column.key)">{{ column.label }}<span aria-hidden="true">{{ sortKey===column.key?(sortDirection==='asc'?'↑':'↓'):'↕' }}</span></button></th><th scope="col">操作</th></tr></thead><tbody>
      <tr v-for="row in shown" :key="row.id" :class="{current:selectedId===row.id}" :data-record-id="row.id">
        <td class="record-number">#{{ row.id }}</td><td v-for="column in columns" :key="column.key"><span v-if="column.key==='status'" class="record-state" :data-tone="tone(row.status)">{{ row.status }}</span><span v-else-if="column.key==='device'" class="resource-cell"><span class="device-symbol"><SystemIcon name="chip" :size="19"/></span><span><strong>{{ row.device.split('\n')[0] }}</strong><small>{{ row.device.split('\n').slice(1).join(' ') }}</small></span></span><span v-else class="record-cell">{{ row[column.key] }}</span></td>
        <td><button class="record-open" :aria-label="'查看'+noun+' #'+row.id" :disabled="selectionDisabled||busy" :aria-pressed="selectedId===row.id" @click="emit('select',row.id)">查看详情<SystemIcon name="chevron" :size="14" /></button></td>
      </tr>
      <tr v-if="!shown.length"><td :colspan="columns.length+2" class="record-empty"><SystemIcon :name="busy?'refresh':'search'" :size="28" /><p>{{ busy?'正在读取记录…':keyword||status?'没有符合筛选条件的记录，请调整条件。':emptyText }}</p></td></tr>
    </tbody></table></div>
    <footer class="record-pagination"><span>每页 {{ pageSize }} 条</span><div><button class="button-secondary" aria-label="上一页记录" :disabled="page===1" @click="page--">上一页</button><span aria-live="polite" aria-atomic="true">第 {{ page }} / {{ pages }} 页</span><button class="button-secondary" aria-label="下一页记录" :disabled="page>=pages" @click="page++">下一页</button></div></footer>
  </section>
</template>
