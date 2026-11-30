import { nextTick, onBeforeUnmount, onMounted, watch } from 'vue'

// Non-modal record workspaces keep navigation reachable and preserve business drafts.
export function useRecordWorkspace(root, selected, canClose, close) {
  let opener=null
  watch(selected,async (value,previous)=>{
    if(value && !previous)opener=document.activeElement
    await nextTick()
    const element=root.value
    if(!element?.isConnected || !element.getClientRects().length)return
    if(value){
      const pane=[...element.querySelectorAll('.record-detail-workspace')].find(item=>item.getClientRects().length)
      const heading=pane?.querySelector('.record-detail-title h3')
      if(heading){heading.tabIndex=-1;heading.focus({preventScroll:true})}
    } else if(previous){
      const row=element.querySelector(`[data-record-id="${previous}"] .record-open`)
      const target=row || opener
      if(target?.isConnected && !target.closest('[inert]') && target.getClientRects().length)target.focus({preventScroll:true})
    }
  },{flush:'post'})
  function escape(event){
    if(event.key!=='Escape' || event.defaultPrevented || !selected.value || !event.target.closest('.record-detail-workspace'))return
    event.preventDefault();event.stopPropagation()
    if(canClose())close()
  }
  onMounted(()=>root.value?.addEventListener('keydown',escape))
  onBeforeUnmount(()=>root.value?.removeEventListener('keydown',escape))
}
