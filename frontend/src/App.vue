<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { auth } from './auth.js'
import DevicePanel from './DevicePanel.vue'
import DeviceSearch from './DeviceSearch.vue'
import ReservationPanel from './ReservationPanel.vue'
import UsagePanel from './UsagePanel.vue'
import NotificationPanel from './NotificationPanel.vue'
import ApplicationRecovery from './ApplicationRecovery.vue'
import WaitPanel from './WaitPanel.vue'
import MaintenancePreview from './MaintenancePreview.vue'
import MaintenancePlans from './MaintenancePlans.vue'
import MaintenanceConfirmations from './MaintenanceConfirmations.vue'
import FaultPanel from './FaultPanel.vue'
import ReleaseVerificationPanel from './ReleaseVerificationPanel.vue'
import CoordinationPanel from './CoordinationPanel.vue'

const roleLabels = { member: '组员', admin: 'GPU 管理员' }
const account = ref(null)
const username = ref('')
const password = ref('')
const error = ref('')
const checked = ref(false)
const pending = ref(null)
const retryLogoutFor = ref(null)
const reservationRevision = ref(0)
const usageRevision = ref(0)
const waitRevision = ref(0)
const notificationTarget = ref(null)
const recoveredApplication = ref(null)

function recoveredOriginal(receipt) {
  recoveredApplication.value = receipt
  reservationRevision.value++
  usageRevision.value++
}

function openNotificationRecord(item) {
  notificationTarget.value = { ...item.record, nonce: crypto.randomUUID() }
  if (item.record.type === 'use') usageRevision.value++
  if (item.record.type === 'reservation') reservationRevision.value++
}
let refreshQueued = false
const sessionVerifications = new Set()

async function readSession() {
  try {
    const current = await auth.current()
    if (!Number.isSafeInteger(current?.id) || current.id <= 0 || typeof current.username !== 'string'
      || !current.username || !Array.isArray(current.roles) || current.roles.length === 0
      || !current.roles.every((role) => Object.hasOwn(roleLabels, role))
      || (current.roles.includes('admin') && !current.deviceSession)) {
      throw new Error('无法确认登录状态，请重试')
    }
    return { account: current, message: '' }
  } catch (failure) {
    if (failure.code === 'AUTH_REQUIRED') return { account: null, message: '' }
    if (failure.code === 'SESSION_EXPIRED') return { account: null, message: failure.message }
    throw failure
  }
}

function finishOperation() {
  pending.value = null
  if (!refreshQueued) return
  refreshQueued = false
  void checkSession()
}

function updateAccount(current) {
  if (current?.id !== account.value?.id) recoveredApplication.value = null
  account.value = current
  if (current?.id !== retryLogoutFor.value) retryLogoutFor.value = null
}

async function checkSession() {
  if (pending.value) {
    refreshQueued = true
    return
  }

  pending.value = 'checking'
  error.value = ''
  const verifications = [...sessionVerifications]
  try {
    const session = await readSession()
    // 切回页面后需要新查询，避免先展示较早发出的查询结果。
    if (refreshQueued) return
    updateAccount(session.account)
    if (session.account) password.value = ''
    checked.value = true
    error.value = session.message
    for (const verify of verifications) {
      sessionVerifications.delete(verify)
      verify(session.account?.id)
    }
  } catch (failure) {
    if (refreshQueued) return
    // Keep the last session's panel mounted until we can verify the session again.
    checked.value = false
    error.value = failure.message
  } finally {
    finishOperation()
  }
}

function recheckReservationSession(onVerified) {
  if (typeof onVerified === 'function') sessionVerifications.add(onVerified)
  void checkSession()
}

async function login() {
  if (pending.value) return
  pending.value = 'login'
  error.value = ''
  try {
    account.value = await auth.login(username.value, password.value)
    retryLogoutFor.value = null
    password.value = ''
  } catch (failure) {
    error.value = failure.message
  } finally {
    finishOperation()
  }
}

async function logout() {
  if (pending.value) return
  const exitingAccountId = account.value.id
  pending.value = 'logout'
  error.value = ''
  retryLogoutFor.value = null
  try {
    await auth.logout()
    account.value = null
    username.value = ''
  } catch (failure) {
    if (failure.code === 'CSRF_FAILED') {
      error.value = failure.message
      return
    }
    // 写入结果不确定时，只读取当前状态，不自动重发退出请求。
    retryLogoutFor.value = exitingAccountId
    try {
      const session = await readSession()
      if (refreshQueued) return
      updateAccount(session.account)
      if (!session.account) username.value = ''
    } catch {
      if (refreshQueued) return
      // Preserve the session-keyed panel and its write lock until identity is verified.
      checked.value = false
      error.value = '无法确认是否已退出，请重试查询。'
    }
  } finally {
    finishOperation()
  }
}

function checkVisibleSession() {
  if (document.visibilityState === 'visible') checkSession()
}

onMounted(() => {
  document.addEventListener('visibilitychange', checkVisibleSession)
  checkSession()
})
onUnmounted(() => document.removeEventListener('visibilitychange', checkVisibleSession))
</script>

<template>
  <header class="site-header">课题组 GPU 预约与排队系统</header>
  <main>
    <section class="account-card" aria-labelledby="account-title">
      <template v-if="!checked">
        <h1 id="account-title">账号状态</h1>
        <p v-if="pending" role="status">正在读取登录状态…</p>
        <template v-else>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <button type="button" @click="checkSession">重试</button>
        </template>
      </template>

      <template v-else-if="account">
        <h1 id="account-title">当前账号</h1>
        <dl class="identity">
          <div>
            <dt>账号</dt>
            <dd>{{ account.username }}</dd>
          </div>
          <div>
            <dt>角色</dt>
            <dd>{{ account.roles.map((role) => roleLabels[role] ?? role).join('、') }}</dd>
          </div>
        </dl>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <p v-else-if="!pending && retryLogoutFor === account.id" class="error" role="alert">当前仍处于登录状态，请重试退出。</p>
        <button type="button" :disabled="!!pending" @click="logout">{{ pending === 'logout' ? '正在退出…' : '退出登录' }}</button>
      </template>

      <template v-else>
        <h1 id="account-title">账号登录</h1>
        <p class="description">使用负责人预配的课题组账号登录。</p>
        <form novalidate @submit.prevent="login">
          <label for="username">账号</label>
          <input id="username" v-model="username" name="username" autocomplete="username" required>
          <label for="password">密码</label>
          <input id="password" v-model="password" name="password" type="password" autocomplete="current-password" required>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <button type="submit" :disabled="!!pending">{{ pending === 'login' ? '正在登录…' : '登录' }}</button>
        </form>
      </template>
    </section>
    <DeviceSearch
      v-if="account"
      :key="`search-${account.deviceSession ?? account.id}`"
      :account="account"
      :recovered-application="recoveredApplication"
      :wait-revision="waitRevision"
      :session-pending="!!pending || !checked"
      @session-changed="recheckReservationSession"
      @reservation-confirmed="reservationRevision++"
      @usage-confirmed="usageRevision++"
    />
    <NotificationPanel
      v-if="account"
      :key="`notifications-${account.id}-${account.roles.join('-')}`"
      :account-id="account.id"
      :session-pending="!!pending || !checked"
      @session-changed="recheckReservationSession"
      @open-record="openNotificationRecord"
    />
    <ApplicationRecovery v-if="account?.roles.includes('member')"
      :key="`application-recovery-${account.id}`" :account-id="account.id"
      :session-pending="!!pending || !checked" @session-changed="recheckReservationSession"
      @settled="recoveredOriginal" />
    <WaitPanel v-if="account?.roles.includes('member')"
      :key="`waits-${account.id}`" :account-id="account.id" :session-pending="!!pending || !checked"
      @session-changed="recheckReservationSession" @settled="waitRevision++"
      @claimed="usageRevision++; reservationRevision++; waitRevision++" />
    <ReservationPanel
      v-if="account?.roles.includes('member')"
      :key="`reservations-${account.deviceSession ?? account.id}`"
      :account-id="account.id"
      :revision="reservationRevision"
      :notification-target="notificationTarget"
      :session-pending="!!pending || !checked"
      @session-changed="recheckReservationSession"
      @usage-changed="usageRevision++"
    />
    <UsagePanel
      v-if="account?.roles.includes('member')"
      :key="`usage-${account.deviceSession ?? account.id}`"
      :account-id="account.id"
      :revision="usageRevision"
      :notification-target="notificationTarget"
      :session-pending="!!pending || !checked"
      @session-changed="recheckReservationSession"
      @usage-changed="reservationRevision++"
    />
    <CoordinationPanel v-if="account"
      :key="`coordination-${account.deviceSession ?? account.id}`" :account="account"
      :session-pending="!checked || !!pending" @session-changed="checkSession"
      @changed="reservationRevision++; usageRevision++; waitRevision++" />
    <MaintenanceConfirmations v-if="account?.roles.includes('member')"
      :key="`maintenance-confirmations-${account.deviceSession ?? account.id}`"
      :account-id="account.id" :session-pending="!checked || !!pending"
      @session-changed="checkSession" />
    <ReleaseVerificationPanel v-if="account?.roles.includes('admin') && account.deviceSession"
      :key="`release-verifications-${account.deviceSession}`" :account-id="account.id" :device-session="account.deviceSession"
      :notification-target="notificationTarget" :session-pending="!checked || !!pending" @session-changed="checkSession"
      @changed="reservationRevision++; usageRevision++; waitRevision++" />
    <FaultPanel v-if="account?.roles.includes('admin') && account.deviceSession"
      :key="`faults-${account.deviceSession}`" :account-id="account.id" :device-session="account.deviceSession"
      :session-pending="!checked || !!pending" @session-changed="checkSession"
      @changed="reservationRevision++; usageRevision++; waitRevision++" />
    <MaintenancePlans v-if="account?.roles.includes('admin') && account.deviceSession"
      :key="`maintenance-plans-${account.deviceSession}`"
      :account-id="account.id" :device-session="account.deviceSession" :session-pending="!checked || !!pending" :session-unverified="!checked"
      @session-changed="checkSession" @activated="reservationRevision++; usageRevision++; waitRevision++" />
    <MaintenancePreview
      v-if="account?.roles.includes('admin') && account.deviceSession"
      :key="`maintenance-${account.deviceSession}`"
      :device-session="account.deviceSession"
      :session-pending="!checked || !!pending"
      :session-unverified="!checked"
      @session-changed="checkSession"
    />
    <DevicePanel
      v-if="account?.roles.includes('admin') && account.deviceSession"
      :key="account.deviceSession"
      :device-session="account.deviceSession"
      :session-pending="!checked || !!pending"
      :session-unverified="!checked"
      @session-changed="checkSession"
    />
  </main>
</template>
