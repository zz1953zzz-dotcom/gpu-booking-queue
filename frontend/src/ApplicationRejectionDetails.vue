<script setup>
import { computed, ref } from 'vue'
import { handoffContact } from './api.js'
import WaitPanel from './WaitPanel.vue'
const props = defineProps({ result: Object, formatPeriod: Function, deviceLabel: String, duration: String,
  deviceId: Number, accountId: Number, sessionPending: Boolean })
const emit = defineEmits(['session-changed'])
const waitingOpen = ref(false)
const contact = computed(() => props.result ? handoffContact({ code: props.result.code, payload: props.result }) : undefined)
</script>

<template>
  <template v-if="result">
    <ul v-if="result.conflicts?.length" class="error" aria-label="重叠时段（北京时间）">
      <li v-for="(conflict, index) in result.conflicts" :key="index">
        {{ conflict.message }} · {{ formatPeriod(conflict.overlap) }}
      </li>
    </ul>
    <p v-if="contact !== undefined">交接联系人
      <template v-if="contact?.name">{{ contact.name }} · </template>{{ contact?.value ?? '待确认' }}
    </p>
    <button v-if="result.waiting_option" type="button" class="close-button" :aria-expanded="waitingOpen"
      @click="waitingOpen = !waitingOpen">查看等待选项</button>
    <section v-if="waitingOpen" aria-label="核对等待申请">
      <h6>核对等待申请</h6>
      <WaitPanel v-if="deviceId && accountId" compact :account-id="accountId" :session-pending="sessionPending"
        :target="{ device_id: deviceId, label: deviceLabel, duration_minutes: duration }"
        @session-changed="(callback) => emit('session-changed', callback)" />
    </section>
  </template>
</template>
