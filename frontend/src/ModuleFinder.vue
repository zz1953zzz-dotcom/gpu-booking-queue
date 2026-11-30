<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import SystemIcon from './SystemIcon.vue'
const props=defineProps({pages:{type:Array,required:true}})
const emit=defineEmits(['navigate'])
const query=ref(''),open=ref(false),root=ref(null),input=ref(null)
const matches=computed(()=>props.pages.filter(page=>page.label.includes(query.value.trim())||page.group.includes(query.value.trim())))
function select(page){emit('navigate',page.id);query.value='';open.value=false;input.value?.blur()}
function outside(event){if(!root.value?.contains(event.target))open.value=false}
async function first(){open.value=true;await nextTick();root.value?.querySelector('.module-search-results button')?.focus()}
function move(event,index){const buttons=[...root.value.querySelectorAll('.module-search-results button')];if(event.key==='ArrowDown'){event.preventDefault();buttons[Math.min(index+1,buttons.length-1)]?.focus()}if(event.key==='ArrowUp'){event.preventDefault();if(index===0)input.value?.focus();else buttons[index-1]?.focus()}if(event.key==='Escape'){event.preventDefault();input.value?.focus();open.value=false}}
onMounted(()=>document.addEventListener('pointerdown',outside))
onBeforeUnmount(()=>document.removeEventListener('pointerdown',outside))
</script>
<template>
  <div ref="root" class="module-finder" @focusout="!root?.contains($event.relatedTarget)&&(open=false)">
    <form role="search" aria-label="查找系统功能" @submit.prevent="matches[0]&&select(matches[0])"><SystemIcon name="search" :size="17"/><label class="sr-only" for="module-search">查找功能</label><input id="module-search" ref="input" v-model="query" type="search" placeholder="查找功能" autocomplete="off" :aria-expanded="open" aria-controls="module-search-results" @focus="open=true" @click="open=true" @input="open=true" @keydown.down.prevent="first" @keydown.esc.prevent.stop="open=false"/></form>
    <section v-if="open" id="module-search-results" class="module-search-results" aria-label="功能搜索结果"><p>当前身份可用的功能</p><button v-for="(page,index) in matches" :key="page.id" @click="select(page)" @keydown="move($event,index)"><SystemIcon :name="page.icon" :size="18"/><span>{{ page.label }}<small>{{ page.group }}</small></span><SystemIcon name="chevron" :size="14"/></button><p v-if="!matches.length" role="status">没有匹配的功能，请换一个关键词。</p></section>
  </div>
</template>
