'use strict';
const $=(s,p=document)=>p.querySelector(s), $$=(s,p=document)=>[...p.querySelectorAll(s)]
const main=$('#main'), app=$('#app'), overlay=$('#overlay'), cinema=$('#cinema'), query=$('#query')
const apple=/Mac|iPhone|iPad/.test(navigator.platform), mod=apple?'⌘':'Ctrl'
const icon=s=>`<svg class="ic ${s}" aria-hidden="true"><use href="#i-${s}"/></svg>`
const esc=x=>String(x).replace(/[&<>"']/g,v=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[v]))
function img(url,name=''){
 if(!/^https:\/\/image\.tmdb\.org\/t\/p\//.test(url)&&!/^data:image\/(jpeg|png);base64,/.test(url))return '<span class="noArt">'+icon('film')+'</span>'
 return '<img alt="'+esc(name)+'" draggable="false" decoding="async" loading="lazy" src="'+esc(url)+'">'
}
document.addEventListener('error',e=>{
 if(e.target.matches?.('img'))e.target.outerHTML=img('')
},true)
const act=(action,ico,label='',cls='tool',a11y=label,attrs='')=>`<button class="${cls}" data-act="${esc(action)}" aria-label="${esc(a11y)}"${label?'':' title="'+esc(a11y)+'"'} ${attrs}>${ico?icon(ico):''}${label}</button>`
const pill=(action,ico,label,primary=false)=>act(action,ico,label,'pill '+(primary?'primary':'glass'))
const round=(action,ico,title)=>act(action,ico,'','circle glass',title)
const mark=s=>String(s).padStart(2,'0')
const hms=secs=>[Math.floor(secs/3600)||null,mark(Math.floor(secs/60)%60),mark(Math.floor(secs%60))].filter(v=>v!==null).join(':')
const remaining=min=>min<60?min+' 分钟':Math.floor(min/60)+' 小时'+(min%60?' '+min%60+' 分':'')
const runtime=m=>m.tv?'剧集':m.duration?remaining(m.duration):'电影'
let view={page:'home'}, heroNo=0, stack=[], modal=null,previousFocus=null,playing=null,noticeTimer

const navs=[['home','house','首页'],['discover','compass','发现'],['search','search','搜索'],['library','library-big','媒体库'],['downloads','download','下载'],['settings','settings','设置','bottom']]
$('#rail').innerHTML=navs.map(([id,s,label,other])=>`<button data-act="${id}" aria-label="${label}" title="${label}" class="${other||''}"><span class="nav-icon">${icon(s)}${id==='downloads'?'<i id="dlNumber" hidden></i>':''}</span><span>${label}</span></button>`).join('')
$$('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon))
function syncChrome(){
 const av=$('.top .avatar'),me=activeProfile()
 av.title=me.name
 av.setAttribute('aria-label','切换个人资料 · '+me.name)
 av.style.filter='hue-rotate('+me.color*61+'deg)'
 Object.assign(document.body.dataset,{oled:!!prefs.oled,radius:prefs.radius||'normal',skin:prefs.skin||'cards',font:prefs.font||'normal',theme:prefs.theme,density:prefs.density,layout:prefs.layout,poster:prefs.poster,detail:prefs.details})
 $('#topClock').hidden=!prefs.showClock
 const counts=dlItems().filter(dlBusy).length
 $('#dlNumber').hidden=!counts
 $('#dlNumber').textContent=counts
}
function updateClock(){$('#topClock').textContent=new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})}
updateClock();setInterval(updateClock,15000)

function note(message){
 clearTimeout(noticeTimer);const n=$('#note');n.textContent=message;n.hidden=false
 noticeTimer=setTimeout(()=>n.hidden=true,2000)
}
function refresh(){
 document.body.classList.toggle('still',!prefs.motion)
 document.body.classList.toggle('raised',scrollY>26||!['home','detail'].includes(view.page))
}
window.addEventListener('scroll',refresh,{passive:true})
function shelf(label,items,mode,go,inner){
 if(!items.length&&!inner)return ''
 const cards=inner||items.map((id,i)=>tile(id,mode,i)).join('')
 const title=go?`<button data-act="${go}" title="查看全部">${label}${icon('chevron-right')}</button>`:label
 return `<section class="shelf"><div class="shelfHead"><h2>${title}</h2><div class="navi">${act('slide:-1','chevron-left','','','向左浏览'+label)}${act('slide:1','chevron-right','','','向右浏览'+label)}</div></div><div class="strip ${mode==='continue'?'landscape':mode==='episodes'?'landscape episodes':''}">${cards}</div></section>`
}
const empty=(title,hint='')=>`<div class="empty">${icon('film')}<h2>${title}</h2>${hint}</div>`
const grid=(arr,mode='',hint='暂无影片')=>arr.length?`<div class="grid ${mode==='continue'?'landscape':''}">${arr.map((id,i)=>tile(id,mode,i)).join('')}</div>`:empty(hint)
function chips(items,selected,action){
 return `<div class="filters">${items.map(t=>`<button class="chip" data-act="${action}:${t}" aria-pressed="${t===selected}">${t}</button>`).join('')}</div>`
}
const head=(str,right='')=>`<div class="pageHead"><h1>${str}</h1>${right}</div>`
function place(el){if(el&&!(el.disabled||el.hidden)){el.focus({preventScroll:true});return true}return false}
const selectors=()=>$$('#main [data-act]')
function locate(s){
 if(!s)return null
 return selectors().filter(b=>b.dataset.act===s.act)[s.index||0]||$$('[data-act]',app).find(b=>b.dataset.act===s.act)||$$('.actions button',main)[s.cta]||(s.item&&selectors().find(b=>b.dataset.item===s.item))
}
function capture(target=document.activeElement){
 const a=target?.dataset?.act
 return {...view,y:scrollY,scrolls:$$('.strip').map(el=>el.scrollLeft),focus:{act:a,item:target?.dataset?.item,cta:target?.closest?.(".actions")?$$(".actions button",main).indexOf(target):-1,index:selectors().filter(b=>b.dataset.act===a).indexOf(target)},q:query.value}
}
function display(restore=false){
 const page=view.page
 main.className=['home','detail'].includes(page)?page:'secondary '+page
 document.body.dataset.page=page
 if(page!=='search')query.value=''
 $('#clear').hidden=page!=='search'
 $$('#rail button').forEach(b=>{
   const owner=[view,...stack.slice().reverse()].find(v=>navs.some(n=>n[0]===v.page));const on=b.dataset.act===(owner?.page||'home')
   b.classList.toggle('active',on)
   if(on)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')
 })
 const renderers={home,detail:()=>details(view.id),discover,featured,library,search,downloads,settings,person,browse}
 syncChrome()
 main.innerHTML=renderers[page]()
 const mount={home:mountHome,detail:mountDetails,person:mountPerson,browse:mountBrowse,library:mountLibrary,search:mountDiscover,discover:mountDiscover,featured:mountDiscover,downloads:mountDownloads,settings:mountSettings}
 mount[page]?.()
 if(restore&&view.scrolls)$$('.strip').forEach((s,i)=>s.scrollLeft=view.scrolls[i]||0)
 if(!restore&&page==='detail'){
  const current=$('.episodes .chosen')
  if(current)current.parentNode.scrollLeft=current.offsetLeft-current.parentNode.offsetLeft-12
 }
 wireStrips()
 window.scrollTo(0,restore?view.y||0:0)
 refresh()
 const target=restore&&locate(view.focus)
 if(page==='search'&&!restore)place(query)
 else if(target){if(target.matches('.tile'))aim(target);else place(target)}
 else if(document.body.classList.contains('byKey'))place($('.actions button',main)||$('button',main))
 else place(main)

}
function go(page,params={},target){
 if(modal){target=previousFocus;hideSheet(false)}
 if(view.page!==page||page==='detail')stack.push(capture(target))
 if(stack.length>26)stack.shift()
 if(page==='home')stack=[]
 view={page,...params};display()
}
function back(){
 if(modal){if(playerBack())return;hideSheet();return}
 if(playing){pvDismiss();return}
 if(view.page==='home'){window.scrollTo(0,0);place($('.actions button'));return}
 view=stack.pop()||{page:'home'}
 if(view.page==='search')query.value=view.q||''
 display(true)
}
function wireStrips(){
 $$('.strip').forEach(s=>{
  if(s.dataset.bound)return;s.dataset.bound='1'
  const [prev,next]=$$('.navi button',s.parentNode)
  if(!prev||!next)return
  function check(){
   const end=s.scrollWidth-s.clientWidth
   prev.parentNode.hidden=end<2
   prev.disabled=s.scrollLeft<2;next.disabled=s.scrollLeft>end-2
  }
  s.addEventListener('scroll',check,{passive:true});check()
  let drag=null
  s.addEventListener('pointerdown',e=>{if(e.pointerType==='mouse'&&e.button===0)drag=[e.clientX,s.scrollLeft]})
  s.addEventListener('pointermove',e=>{
    if(!drag||!e.buttons)return
    if(Math.abs(e.clientX-drag[0])>6||s.classList.contains('moving')){
      s.setPointerCapture(e.pointerId);s.classList.add('moving')
      s.scrollLeft=drag[1]-(e.clientX-drag[0])
    }
  })
  function stop(){drag=null;if(s.classList.contains('moving')){s.dataset.dragged=1;s.classList.remove('moving');setTimeout(()=>delete s.dataset.dragged,80)}}
  s.addEventListener('pointerup',stop);s.addEventListener('pointercancel',stop)
  s.addEventListener('click',e=>{if(s.dataset.dragged)e.stopPropagation()},true)
 })
}
window.addEventListener('resize',()=>$$('.strip').forEach(s=>s.dispatchEvent(new Event('scroll'))))
function setLock(){
 const opened=!!modal
 overlay.hidden=!opened
 app.inert=!!(opened||playing)
 cinema.inert=opened
 document.body.classList.toggle('lock',!!(opened||playing))
}
function sheet(title,content,kind='',focusSelector=''){
 if(!modal)previousFocus=document.activeElement
 modal={title,kind}
 overlay.className=kind
 overlay.innerHTML=`<section class="panel" role="dialog" aria-modal="true" aria-labelledby="sheetTitle">
 <div class="panelHead"><h2 id="sheetTitle">${esc(title)}</h2>${act('close','x','','tool','关闭')}</div><div class="panelBody">${content}</div></section>`
 setLock()
 const first=(focusSelector&&$(focusSelector,overlay))||$('.panelBody button',overlay)||$('.panelHead button',overlay)
 place(first);first.scrollIntoView({block:'nearest',inline:'nearest'})
 if(playing)wake()
}
function hideSheet(restore=true){
 if(!modal)return
 if(modal.kind.startsWith('diag-network'))cancelRpc('system.measure')
 if(modal.kind.startsWith('src-'))onSourceClose()
 if(modal.kind.startsWith('dl-'))onDownloadClose()
 if(modal.kind==='svc-sheet')onServiceClose()
 onPlayerMenuClose()
 const lastModal=modal;modal=null;overlay.innerHTML='';setLock()
 if(lastModal?.title==='首页栏目'&&view.page==='settings')redrawAt(previousFocus)
 if(restore&&previousFocus?.isConnected)place(previousFocus)
 if(playing)wake()
}
function row(action,ico,label,on=false){
 return `<button data-act="${esc(action)}" class="modal-row ${on?'active':''}">${ico?icon(ico):''}<span class="flex">${esc(label)}</span>${on?icon('check'):''}</button>`
}
function toggleLike(id){
 if(liked(id))prefs.likes=prefs.likes.filter(v=>v!==id)
 else prefs.likes.unshift(id)
 persist()
 const state=capture(modal?previousFocus:document.activeElement)
 hideSheet()
 if(!playing){
  view=state
  display(true)
 }
 note(liked(id)?'已加入我的片单':'已从片单移除')
}
function focusSearch(){
 if(playing||modal)return
 if(view.page!=='search')go('search')
 place(query);query.select()
}
function searchInput(){
 if(view.page!=='search')go('search')
 main.innerHTML=search();mountDiscover();window.scrollTo(0,0)
}
query.addEventListener('click',()=>{if(local&&view.page!=='search')go('search')})
query.addEventListener('input',e=>{if(!e.isComposing)searchInput()})
query.addEventListener('compositionend',searchInput)
function redrawAt(el,action){
 const state=capture(el)
 view={...view,...state}
 if(action)view.focus={act:action,index:0}
 display(true)
}
function cycle(direction){
 if(view.page!=='home')return
 const el=document.activeElement,spot=$('[data-hero]'),old=el?.dataset.act
 if(!spot||!heroes.length)return
 const index=$$('.actions button',spot).indexOf(el)
 heroNo=(direction==='next'?heroNo+1:direction==='prev'?heroNo-1:+direction)
 heroNo=(heroNo+heroes.length)%heroes.length
 spot.innerHTML=spotlight(byId[heroes[heroNo]],false)
 if(index!==-1)place($$('.actions button',spot)[index])
 else if(old?.startsWith('hero:'))place($('[data-act="'+old+'"]',spot))
}
