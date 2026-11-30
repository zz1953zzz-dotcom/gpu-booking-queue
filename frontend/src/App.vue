<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { auth } from './auth.js'
import SystemIcon from './SystemIcon.vue'
import ModuleFinder from './ModuleFinder.vue'
import SystemDashboard from './SystemDashboard.vue'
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
const passwordVisible = ref(false)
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
  navigate(item.entry?.type === 'handoff_review' && account.value?.roles.includes('admin') ? 'verification' : item.record.type === 'reservation' ? 'reservations' : 'usage')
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

const activeView = ref('dashboard'), mobileNav = ref(false), routeWarning = ref('')
const visitedViews=ref(['dashboard'])
const contentArea = ref(null)
const workspaceTop = ref(108)
let workspaceObserver=null
watch(() => !!account.value,async active=>{
  workspaceObserver?.disconnect()
  if(!active)return
  await nextTick()
  if(!account.value||!contentArea.value)return
  workspaceObserver=new ResizeObserver(()=>{workspaceTop.value=contentArea.value?.getBoundingClientRect().top||108})
  workspaceObserver.observe(contentArea.value)
},{flush:'post'})
onUnmounted(()=>workspaceObserver?.disconnect())
const sidebar = ref(null), mobileToggle = ref(null)
watch(mobileNav, async open => {
  const restore = !open && sidebar.value?.contains(document.activeElement)
  await nextTick()
  if (open) sidebar.value?.querySelector('a[aria-current="page"]')?.focus()
  else if (restore) mobileToggle.value?.focus()
})
function navigationKeydown(event) {
  if (!mobileNav.value) return
  if (event.key === 'Escape') {event.preventDefault();mobileNav.value=false;return}
  if (event.key !== 'Tab') return
  const links = [...sidebar.value.querySelectorAll('a[href]')]
  const first = links[0], last = links.at(-1)
  if (event.shiftKey && document.activeElement === first) {event.preventDefault();last?.focus()}
  else if (!event.shiftKey && document.activeElement === last) {event.preventDefault();first?.focus()}
}
watch(account, () => {passwordVisible.value=false})
const pageDefinitions = [
  { id:'dashboard', label:'工作台', icon:'home', group:'总览', description:'集中查看设备、个人安排和待处理事项。' },
  { id:'search', label:'设备查询与申请', icon:'search', group:'资源使用', description:'按时段、时长和总显存筛选设备，核对后发起申请。' },
  { id:'reservations', label:'我的预约', icon:'calendar', group:'资源使用', role:'member', description:'查看确认时段，修改预约、取消或登记开始。' },
  { id:'usage', label:'我的用卡', icon:'activity', group:'资源使用', role:'member', description:'管理当前用卡、预计结束、续用与实际释放。' },
  { id:'waiting', label:'排队与领取', icon:'queue', group:'资源使用', role:'member', description:'查看等待顺序、领取分配与超时处理结果。' },
  { id:'notifications', label:'消息中心', icon:'bell', group:'协作与消息', description:'核对站内提醒和关联业务记录。' },
  { id:'coordination', label:'安排协调', icon:'team', group:'协作与消息', description:'查看安排调整方案和本人确认进度。' },
  { id:'confirmations', label:'维护调整确认', icon:'check', group:'协作与消息', role:'member', description:'逐版核对涉及本人的维护调整，表达或撤回意见。' },
  { id:'recovery', label:'原申请恢复', icon:'history', group:'协作与消息', role:'member', description:'结果不确定时，按原请求编号查询和重试。' },
  { id:'devices', label:'设备台账', icon:'server', group:'管理员', role:'admin', description:'登记服务器与GPU，补填型号、显存等基础资料。' },
  { id:'preview', label:'维护影响预览', icon:'search', group:'管理员', role:'admin', description:'只读核对维护与预约、用卡、领取和等待的交集。' },
  { id:'maintenance', label:'维护计划', icon:'calendar', group:'管理员', role:'admin', description:'保存挂起方案、收集意见并执行最终复检。' },
  { id:'faults', label:'故障与恢复', icon:'tool', group:'管理员', role:'admin', description:'登记设备故障、维护到点和修复恢复事实。' },
  { id:'verification', label:'释放核实', icon:'shield', group:'管理员', role:'admin', description:'核对交接障碍，保存依据与代登记记录。' },
  { id:'account', label:'账号信息', icon:'shield', group:'个人', description:'查看当前身份与权限；离开时请退出登录。' },
]
const pages = computed(() => pageDefinitions.filter(page => !page.role || account.value?.roles.includes(page.role)))
const groups = computed(() => [...new Set(pages.value.map(page => page.group))].map(name => ({name,pages:pages.value.filter(page => page.group === name)})))
const currentPage = computed(() => pages.value.find(page => page.id === activeView.value) || pageDefinitions[0])
const openPages=computed(()=>visitedViews.value.map(id=>pages.value.find(page=>page.id===id)).filter(Boolean))
function closePage(id){
  const index=visitedViews.value.indexOf(id)
  visitedViews.value=visitedViews.value.filter(view=>view!==id)
  if(activeView.value===id)navigate(visitedViews.value[Math.max(0,index-1)]||'dashboard')
}
const revision = computed(() => reservationRevision.value + usageRevision.value + waitRevision.value)
const todayLabel = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'long',day:'numeric',weekday:'long'}).format(new Date())
function navigate(id, replace = false) {
  if(!account.value) return
  if(!pages.value.some(page => page.id === id)) {
    routeWarning.value = '该页面不可用或当前账号没有访问权限，已返回工作台。'
    id = 'dashboard'
  } else routeWarning.value = ''
  activeView.value=id; mobileNav.value=false
  if(!visitedViews.value.includes(id))visitedViews.value.push(id)
  const hash='#/'+id
  if(window.location.hash !== hash) {
    if(replace) window.history.replaceState(null,'',hash)
    else window.location.hash=hash
  }
  document.title=currentPage.value.label+' · 课题组GPU资源管理系统'
  nextTick(() => {if(contentArea.value) contentArea.value.scrollTop=0})
}
function readRoute() {
  const id=window.location.hash.replace(/^#\/?/,'') || 'dashboard'
  if(account.value) navigate(id,true)
}
watch(() => account.value ? `${account.value.id}:${account.value.roles.join(',')}` : '', () => {
  visitedViews.value=['dashboard']
  if(account.value) readRoute()
  else {activeView.value='dashboard';mobileNav.value=false;document.title='登录 · 课题组GPU资源管理系统'}
})
onMounted(() => {window.addEventListener('hashchange',readRoute);readRoute()})
onUnmounted(() => window.removeEventListener('hashchange',readRoute))
</script>
<template>
  <main v-if="!account" class="login-screen">
    <header class="portal-header"><span class="brand-mark"><SystemIcon name="chip" :size="25" /></span><div><strong>课题组 GPU 资源管理系统</strong><small>设备预约、用卡与交接管理</small></div></header>
    <section class="login-form-area"><section class="login-service-guide" aria-label="系统服务与预约流程"><span class="portal-service-symbol"><SystemIcon name="chip" :size="42"/></span><h1>GPU 预约管理平台</h1><p>设备预约、用卡登记与课题组资源交接</p><div class="portal-resource-drawing" aria-hidden="true"><span><SystemIcon name="server" :size="35"/>设备资源</span><i></i><span><SystemIcon name="calendar" :size="35"/>预约安排</span><i></i><span><SystemIcon name="team" :size="35"/>课题组协作</span></div><ol class="portal-steps"><li><strong>查找设备</strong><span>按时段、时长和总显存筛选</span></li><li><strong>核对并申请</strong><span>查看冲突、风险与确认结果</span></li><li><strong>使用与交接</strong><span>登记开始、续用、释放与领取</span></li></ol></section><section class="login-card" aria-labelledby="account-title"><template v-if="!checked"><span class="login-form-tag">身份验证</span><h2 id="account-title">账号状态</h2><p v-if="pending" role="status">正在读取登录状态…</p><template v-else><p v-if="error" class="error" role="alert">{{ error }}</p><button @click="checkSession">重新查询登录状态</button></template></template><template v-else><span class="login-form-tag">欢迎使用</span><h2 id="account-title">账号登录</h2><p class="description">使用负责人预配的课题组账号登录。</p><form novalidate @submit.prevent="login"><label for="username">账号</label><input id="username" v-model="username" name="username" autocomplete="username" placeholder="请输入课题组账号" required><label for="password">密码</label><div class="password-control"><input id="password" v-model="password" name="password" :type="passwordVisible?'text':'password'" autocomplete="current-password" placeholder="请输入密码" required><button type="button" class="password-toggle" :aria-label="passwordVisible?'隐藏密码':'显示密码'" :aria-pressed="passwordVisible" aria-controls="password" @click="passwordVisible=!passwordVisible"><SystemIcon :name="passwordVisible?'eyeOff':'eye'" :size="20" /></button></div><p v-if="error" class="error" role="alert">{{ error }}</p><button class="login-submit" type="submit" :disabled="!!pending">{{ pending==='login'?'正在登录…':'登录' }}</button></form><p class="login-help"><SystemIcon name="info" :size="16" />如需开通账号，请联系课题组负责人。</p></template></section><p class="login-page-foot">预约、用卡、交接信息以系统确认记录为准。</p></section>
  </main>
  <div v-else class="system-layout" :style="{'--workspace-top':workspaceTop+'px'}"><a class="skip-link" href="#main-content" @click.prevent="contentArea?.focus()">跳转到主要内容</a>
    <button v-if="mobileNav" class="nav-backdrop" aria-label="收起导航" @click="mobileNav=false"></button>
    <aside ref="sidebar" class="system-sidebar" :class="{open:mobileNav}" :role="mobileNav?'dialog':undefined" :aria-modal="mobileNav?true:undefined" aria-label="主菜单" @keydown="navigationKeydown"><a class="sidebar-brand" href="#/dashboard" @click.prevent="navigate('dashboard')"><span class="brand-mark"><SystemIcon name="chip" :size="24" /></span><span><strong>课题组资源中心</strong><small>GPU 预约管理平台</small></span></a><nav class="system-navigation" aria-label="系统主导航"><section v-for="group in groups" :key="group.name" class="nav-group"><h2>{{ group.name }}</h2><a v-for="page in group.pages" :key="page.id" :href="`#/${page.id}`" :class="{selected:activeView===page.id}" :aria-current="activeView===page.id?'page':undefined" @click.prevent="navigate(page.id)"><SystemIcon :name="page.icon" :size="19" /><span>{{ page.label }}</span></a></section></nav><div class="sidebar-footer"><span class="sidebar-identity"><SystemIcon name="shield" :size="19" /></span><div><small>当前身份</small><strong>{{ account.roles.map(role=>roleLabels[role]).join(' / ') }}</strong></div></div></aside>
    <div class="system-main" :inert="mobileNav"><header class="system-topbar"><div class="topbar-location"><button ref="mobileToggle" class="mobile-toggle icon-button" :aria-expanded="mobileNav" aria-label="展开导航" @click="mobileNav=!mobileNav"><SystemIcon name="menu" /></button><span class="topbar-product">课题组工作空间</span><SystemIcon name="chevron" :size="15" /><span>{{ currentPage.label }}</span></div><ModuleFinder :pages="pages" @navigate="navigate"/><button class="topbar-notifications icon-button" aria-label="打开消息中心" @click="navigate('notifications')"><SystemIcon name="bell" :size="21"/></button><section class="topbar-account" aria-labelledby="current-account-title"><h2 id="current-account-title" class="sr-only">当前账号</h2><span class="topbar-avatar">{{ account.username.slice(0,1).toUpperCase() }}</span><span class="topbar-user"><strong>{{ account.username }}</strong><small>{{ account.roles.map(role=>roleLabels[role]).join(' / ') }}</small></span><button class="topbar-logout" :disabled="!!pending" @click="logout"><SystemIcon name="logout" :size="17" />{{ pending==='logout'?'正在退出…':'退出登录' }}</button></section></header>
    <nav class="system-tabs" aria-label="已打开页面"><div v-for="page in openPages" :key="page.id" class="system-tab" :class="{active:activeView===page.id}"><a :href="`#/${page.id}`" :aria-current="activeView===page.id?'page':undefined" @click.prevent="navigate(page.id)">{{ page.label }}</a><button v-if="page.id!=='dashboard'" :aria-label="'关闭'+page.label+'标签'" @click="closePage(page.id)">×</button></div></nav>
    <main ref="contentArea" class="system-workspace" id="main-content" tabindex="-1"><header class="page-heading"><div><h1>{{ currentPage.label }}</h1><p>{{ currentPage.description }}</p></div><time>{{ todayLabel }}</time></header>
      <p v-if="routeWarning" class="route-warning" role="alert">{{ routeWarning }}</p>
      <div v-if="!checked || error || retryLogoutFor===account.id" class="session-notice" role="status"><span>{{ error || (retryLogoutFor===account.id?'当前仍处于登录状态，请重试退出。':'正在核对登录状态，暂不能提交操作。') }}</span><button v-if="!pending" class="button-secondary" @click="checkSession">重新核对身份</button></div>

      <div v-show="activeView==='dashboard'" class="module-page" data-view="dashboard"><SystemDashboard v-if="account" :key="`dashboard-${account.id}-${account.roles.join('-')}`" :account="account" :session-pending="!!pending || !checked" :revision="revision" :active="activeView==='dashboard'" @navigate="navigate" @open-record="openNotificationRecord" @session-changed="checkSession" /></div>
      <div v-show="activeView==='search'" class="module-page" data-view="search">
        <DeviceSearch :key="`search-${account.deviceSession ?? account.id}`" :account="account" :recovered-application="recoveredApplication" :wait-revision="waitRevision" :session-pending="!!pending || !checked" @session-changed="recheckReservationSession" @reservation-confirmed="reservationRevision++" @usage-confirmed="usageRevision++" />
      </div>
      <div v-show="activeView==='notifications'" class="module-page" data-view="notifications"><NotificationPanel :key="`notifications-${account.id}-${account.roles.join('-')}`" :account-id="account.id" :session-pending="!!pending || !checked" @session-changed="recheckReservationSession" @open-record="openNotificationRecord" /></div>
      <div v-if="account.roles.includes('member')" v-show="activeView==='recovery'" class="module-page" data-view="recovery"><ApplicationRecovery :key="`recovery-${account.id}`" :account-id="account.id" :session-pending="!!pending || !checked" @session-changed="recheckReservationSession" @settled="recoveredOriginal" /></div>
      <div v-if="account.roles.includes('member')" v-show="activeView==='waiting'" class="module-page" data-view="waiting"><WaitPanel :key="`waits-${account.id}`" :account-id="account.id" :session-pending="!!pending || !checked" @session-changed="recheckReservationSession" @settled="waitRevision++" @claimed="usageRevision++;reservationRevision++;waitRevision++" /></div>
      <div v-if="account.roles.includes('member')" v-show="activeView==='reservations'" class="module-page" data-view="reservations"><ReservationPanel :key="`reservations-${account.deviceSession ?? account.id}`" :account-id="account.id" :revision="reservationRevision" :notification-target="notificationTarget" :session-pending="!!pending || !checked" @session-changed="recheckReservationSession" @usage-changed="usageRevision++" /></div>
      <div v-if="account.roles.includes('member')" v-show="activeView==='usage'" class="module-page" data-view="usage"><UsagePanel :key="`uses-${account.deviceSession ?? account.id}`" :account-id="account.id" :revision="usageRevision" :notification-target="notificationTarget" :session-pending="!!pending || !checked" @session-changed="recheckReservationSession" @usage-changed="reservationRevision++" /></div>
      <div v-show="activeView==='coordination'" class="module-page" data-view="coordination"><CoordinationPanel :key="`coordination-${account.deviceSession ?? account.id}`" :account="account" :session-pending="!checked || !!pending" @session-changed="checkSession" @changed="reservationRevision++;usageRevision++;waitRevision++" /></div>
      <div v-if="account.roles.includes('member')" v-show="activeView==='confirmations'" class="module-page" data-view="confirmations"><MaintenanceConfirmations :key="`confirmations-${account.deviceSession ?? account.id}`" :account-id="account.id" :session-pending="!checked || !!pending" @session-changed="checkSession" /></div>
      <template v-if="account.roles.includes('admin') && account.deviceSession">
        <div v-show="activeView==='verification'" class="module-page" data-view="verification"><ReleaseVerificationPanel :key="`verification-${account.deviceSession}`" :account-id="account.id" :device-session="account.deviceSession" :notification-target="notificationTarget" :session-pending="!checked || !!pending" @session-changed="checkSession" @changed="reservationRevision++;usageRevision++;waitRevision++" /></div>
        <div v-show="activeView==='faults'" class="module-page" data-view="faults"><FaultPanel :key="`faults-${account.deviceSession}`" :account-id="account.id" :device-session="account.deviceSession" :session-pending="!checked || !!pending" @session-changed="checkSession" @changed="reservationRevision++;usageRevision++;waitRevision++" /></div>
        <div v-show="activeView==='maintenance'" class="module-page" data-view="maintenance"><MaintenancePlans :key="`maintenance-${account.deviceSession}`" :account-id="account.id" :device-session="account.deviceSession" :session-pending="!checked || !!pending" :session-unverified="!checked" @session-changed="checkSession" @activated="reservationRevision++;usageRevision++;waitRevision++" /></div>
        <div v-show="activeView==='preview'" class="module-page" data-view="preview"><MaintenancePreview :key="`preview-${account.deviceSession}`" :device-session="account.deviceSession" :session-pending="!checked || !!pending" :session-unverified="!checked" @session-changed="checkSession" /></div>
        <div v-show="activeView==='devices'" class="module-page" data-view="devices"><DevicePanel :key="`devices-${account.deviceSession}`" :device-session="account.deviceSession" :session-pending="!!pending || !checked" :session-unverified="!checked" @session-changed="checkSession" /></div>
      </template>
      <div v-show="activeView==='account'" class="module-page" data-view="account"><section class="surface account-information" aria-label="账号信息"><div class="profile-avatar">{{ account.username.slice(0,1).toUpperCase() }}</div><h2>{{ account.username }}</h2><p>当前账号由课题组负责人预配</p><dl class="profile-details"><div><dt>账号编号</dt><dd>{{ account.id }}</dd></div><div><dt>当前角色</dt><dd>{{ account.roles.map(role => roleLabels[role]).join('、') }}</dd></div><div><dt>权限范围</dt><dd>{{ account.roles.includes('admin')?'含设备与维护管理权限':'本人预约、用卡与等待记录' }}</dd></div></dl><button :disabled="!!pending" @click="logout">退出登录</button></section></div>
<footer class="workspace-footer"><span>课题组 GPU 资源管理系统</span><span>时间显示为北京时间</span></footer></main></div>
  </div>
</template>
