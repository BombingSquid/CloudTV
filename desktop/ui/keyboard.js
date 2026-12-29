'use strict'
function available(root){
 return $$('button:not(:disabled),a[href],input:not([type="file"])',root).filter(b=>b.offsetWidth>0&&b.offsetHeight>0&&!b.closest('[hidden]'))
}
function aim(target){
 if(!target)return
 place(target)
 if(target.closest('.top,#rail'))return
 const strip=target.closest('.strip')
 if(strip){
  const rect=target.getBoundingClientRect(),box=strip.getBoundingClientRect()
  if(rect.left<box.left+7||rect.right>box.right-7)strip.scrollLeft+=rect.left<box.left+7?rect.left-box.left-12:rect.right-box.right+12
 }
 target.scrollIntoView({behavior:'instant',block:'nearest',inline:'nearest'})
 const rect=target.getBoundingClientRect()
 if(!modal&&!playing&&rect.bottom>innerHeight-14)window.scrollBy(0,rect.bottom-innerHeight+26)
 if(target.closest('.hero')&&!modal)window.scrollTo(0,0)
}
function move(key){
 const root=modal?overlay:playing?cinema:app
 const all=available(root), cur=document.activeElement
 const horizontal=['ArrowRight','ArrowLeft'].includes(key),direction=['ArrowUp','ArrowLeft'].includes(key)?-1:1
 if(!all.includes(cur)){aim($('.actions button',root)||$('.tile',root)||all[0]);return}
 if(cur.closest('.settingsLayout aside')&&!horizontal){
  const buttons=available($('.settingsLayout aside'));aim(buttons[buttons.indexOf(cur)+direction]||cur);return
 }
 if(cur.closest('.cfgItem')&&key==='ArrowRight'){aim($('.cfgContent button:not(:disabled)'));return}
 if(cur.closest('.cfgContent')&&key==='ArrowLeft'&&!cur.closest('.filters,.cfgPills')){aim($('.cfgItem[aria-current]'));return}
 if(modal&&['ArrowUp','ArrowDown'].includes(key)){aim(all[Math.min(Math.max(0,all.indexOf(cur)+direction),all.length-1)]);return}
 if(cur.closest('#rail')&&!horizontal){
  const nav=available($('#rail')),idx=nav.indexOf(cur)+direction
  aim(idx<0?$('#logo'):nav[idx]||cur);return
 }
 if(cur===query&&key==='ArrowDown'){aim($('.actions button',main)||$('.tile',main)||$('button',main));return}
 if(view.page==='home'&&cur.closest('.hero')&&key==='ArrowDown'&&!cur.closest('.back')){
  const first=$('.strip',main)
  if(first){
   const b=cur.getBoundingClientRect()
   const x=b.left+b.width/2
   const dist=node=>{const r=node.getBoundingClientRect();return Math.abs(r.left+r.width/2-x)}
   const visible=$$('.tile',first).filter(t=>{const b=t.getBoundingClientRect(),s=first.getBoundingClientRect();return b.left>=s.left&&b.right<=s.right})
   aim($('.chosen',first)||visible.sort((a,b)=>dist(a)-dist(b))[0]||$('.tile',first));return
  }
 }
 if(cur.closest('.actions')&&cur===cur.parentNode.firstElementChild&&key==='ArrowLeft'){aim($('#rail .active')||$('#rail button'));return}
 if(cur.closest('#rail')&&key==='ArrowRight'){
  const entry=$('.actions button',main)||$('.filters button[aria-pressed=true]',main)||$('.tile,button',main)
  if(entry)aim(entry)
  return
 }
 if(cur.closest('.strip,.filters')&&horizontal){
  const sibling=direction>0?cur.nextElementSibling:cur.previousElementSibling
  if(sibling){aim(sibling);return}
  if(direction<0){aim($('#rail .active')||$('#rail button'));return}
  return
 }
 if(cur.closest('.pagers')&&horizontal){cycle(direction>0?'next':'prev');place($('.pagers [aria-current=true]'));return}
 const b=cur.getBoundingClientRect(),cx=(b.left+b.right)/2,cy=(b.top+b.bottom)/2
 let best=Infinity,result=null
 for(const other of all){
  if(other===cur)continue
  const r=other.getBoundingClientRect(),x=(r.left+r.right)/2,y=(r.top+r.bottom)/2
  if(other.closest('.strip,.filters')){
   const box=other.closest('.strip,.filters').getBoundingClientRect()
   if(x<box.left||x>box.right)continue
  }
  const front=(horizontal?x-cx:y-cy)*direction, cross=Math.abs(horizontal?y-cy:x-cx)
  if(front<8||(!horizontal&&other.closest('#rail')&&!cur.closest('#rail'))||
    (horizontal&&cross>Math.max(65,b.height*.6)&&!other.closest('#rail')&&!cur.closest('#rail')))continue
  if(!horizontal&&cur.matches('.tile')&&other.closest('.shelfHead'))continue
  if(!horizontal&&cur.closest('.actions')&&other.closest('.heroSwitch'))continue
  const score=front+cross*(horizontal?2:1.6)
  if(score<best){result=other;best=score}
 }
 if(!result&&horizontal&&direction<0&&!modal&&!playing)result=$('#rail .active')||$('#rail button')
 aim(result)
}
const commands=[
 ['search','搜索影片和人物','Mod+K','search',()=>focusSearch()],
 ['quick','快速搜索','/','search',()=>focusSearch()],
 ['history','观看历史','Shift+H','history',()=>go('library',{tab:'观看历史'})],
 ['settings','打开设置','Mod+,','settings',()=>go('settings')],
 ['menu','更多操作','Shift+F10','ellipsis',()=>{const el=document.activeElement;if(el.dataset.item)context(el.dataset.item,+el.dataset.ep||0);else if(view.page==='detail')context(view.id);else note('先选中一部影片或一集剧集')}],
 ['pause','播放 / 暂停','Space','circle-play',()=>pause()],
 ['backward','快退','ArrowLeft','rewind',()=>seek(-pvStep())],
 ['forward','快进','ArrowRight','fast-forward',()=>seek(pvStep())],
 ['volumeUp','增大音量','ArrowUp','volume-2',()=>adjustVolume(5)],
 ['volumeDown','减小音量','ArrowDown','volume-1',()=>adjustVolume(-5)],
 ['mute','静音 / 取消静音','M','volume-x',()=>handle('mute')],
 ['full','切换全屏','F','maximize',()=>fullscreen()],
 ['sub','字幕','S','captions',()=>subtitleMenu()],
 ['tracks','音轨','A','audio-lines',()=>audioMenu()],
 ['speed','播放速度','V','gauge',()=>chooseSpeed()],
 ['next','下一集','N','skip-forward',()=>nextEpisode()],
 ['episode','选集','E','list-video',()=>playing.m.tv?episodeMenu():note('当前播放的是电影')],
 ['source','切换片源','R','layers',()=>pvChange()],
 ['jump','跳转时间','G','clock-3',()=>jumpMenu()],
 ['aspect','画面比例','Z','proportions',()=>aspectMenu()],
 ['chapters','章节','C','list-ordered',()=>chapterMenu()],
 ['more','更多播放设置','P','sliders-horizontal',()=>moreMenu()]
].map(([id,label,initial,ico,run],i)=>({id,label,initial,ico,run,scope:i<5?'browse':'video'}))
const binding=c=>prefs.bindings[c.id]||c.initial
const keyNames={ArrowLeft:'←',ArrowRight:'→',ArrowUp:'↑',ArrowDown:'↓',Space:'空格',Mod:mod,Alt:apple?'⌥':'Alt',Shift:apple?'⇧':'Shift',Escape:'Esc'}
const keyText=seq=>seq.split('+').map(k=>keyNames[k]||k).join(' + ')
const keyCaps=seq=>seq.split('+').map(k=>'<kbd>'+esc(keyNames[k]||k)+'</kbd>').join('')
function shortcutSettings(){
 const filter=view.keys||'all',hasChanges=commands.some(c=>binding(c)!==c.initial)
 const header=`<div class="keyFilter"><div class="filters">${[['all','全部'],['browse','浏览'],['video','播放'],['custom','已修改']].map(([id,n])=>act('kb:filter:'+id,'',n,'chip',n,`aria-pressed="${id===filter}"`)).join('')}</div>
 ${act('kb:all','rotate-ccw','全部恢复默认','minor','全部恢复默认',hasChanges?'':'disabled')}</div>`
 const sections=[['browse','浏览与导航'],['video','播放器']].map(([scope,n])=>{
  const rows=commands.filter(c=>c.scope===scope&&(filter==='all'||filter===scope||filter==='custom'&&binding(c)!==c.initial))
  if(!rows.length)return ''
  return prefGroup(n,rows.map(c=>{
   const changed=binding(c)!==c.initial
   const label=esc(c.label+(['backward','forward'].includes(c.id)?' '+pvStep()+' 秒':''))
   return `<div class="bindRow"><button data-act="kb:edit:${c.id}" aria-label="修改${label}快捷键，当前为${esc(keyText(binding(c)))}">${icon(c.ico)}<span>${label}${changed?'<small>已修改</small>':''}</span><span class="caps">${keyCaps(binding(c))}</span>${icon('pencil')}</button>${changed?act('kb:reset:'+c.id,'rotate-ccw','','tool','恢复'+label+'默认键'):''}</div>`
  }).join(''))
 }).join('')
 const fixed=[['切换焦点','Tab','Shift+Tab'],['移动焦点','ArrowLeft','ArrowUp','ArrowDown','ArrowRight'],['确认','Enter'],['返回或取消','Escape','Backspace']]
 return `<p class="cfgLead">点击操作录入新按键。更改会自动保存到「${esc(activeProfile().name)}」的个人资料。</p>`+header+
 (sections||empty('还没有修改快捷键','在浏览或播放中选择要更改的操作。'))+
 (['all','browse'].includes(filter)?prefGroup('固定导航键',fixed.map(([label,...keys])=>`<div class="bindFixed">${icon('lock-keyhole')}<span>${label}</span>${keys.map(k=>'<span class="caps">'+keyCaps(k)+'</span>').join('')}</div>`).join('')):'')
}
function keySequence(e){
 const k=e.key
 if(['Control','Meta','Alt','Shift','CapsLock','Dead','Unidentified','AltGraph'].includes(k))return ''
 let code=/^Key[A-Z]$/.test(e.code)?e.code.slice(3):/^Digit\d$/.test(e.code)?e.code.slice(5):
 ({Comma:',',Period:'.',Slash:'/',BracketLeft:'[',BracketRight:']',Minus:'-',Equal:'=',Quote:"'",Semicolon:';',Backslash:'\\',Backquote:'\x60',Space:'Space'})[e.code]||(k===' '?'Space':k.length===1?k.toUpperCase():k)
 return [(e.metaKey||e.ctrlKey)&&'Mod',e.altKey&&'Alt',e.shiftKey&&'Shift',code].filter(Boolean).join('+')
}
function recordKey(e){
 const c=modal.command, seq=keySequence(e),field=$('#keyField'),error=$('#keyWarning'),save=$('[data-act="kb:save"]',overlay)
 if(!seq||e.repeat)return
 e.preventDefault()
 modal.nextKey=null;save.disabled=true
 field.innerHTML=keyCaps(seq)
 const conflict=commands.find(t=>t!==c&&binding(t)===seq)
 const reserved=['Tab','Escape','Enter','Backspace','ContextMenu','Delete','PrintScreen','F5','F11','F12','Insert','Home','End','PageUp','PageDown'].includes(e.key)||seq==='Alt+ArrowLeft'||(seq.startsWith('Mod+')&&/^(Mod\+)(Shift\+)?(T|R|W|Q|N|L|F|P|D|J|U|O|S|I|Y|Z|A|V|C|X|[0-9])$/.test(seq))||seq==='Alt+F4'||(e.key.startsWith('Arrow')&&c.scope==='browse')
 error.textContent=conflict?'这个按键已用于「'+conflict.label+'」，请换一组按键。':reserved?'这是系统或导航保留按键，请换一组按键。':seq===binding(c)?'和当前按键相同，请按其他键。':''
 if(!error.textContent){modal.nextKey=seq;save.disabled=false}
}
function handleKeys(action){
 const [,op,id]=action.split(':'),c=commands.find(k=>k.id===id)
 switch(op){
 case 'filter':view.keys=id;redrawAt(document.activeElement);return
 case 'edit':
  sheet('修改「'+c.label+'」',`<p class="hint">当前按键　${esc(keyText(binding(c)))}</p><div id="keyField" aria-live="polite">按下新的快捷键</div><p role="alert" id="keyWarning"></p><div class="askActions">${pill('close','','取消')}${act('kb:save','','保存','pill primary','保存','disabled')}</div>`,'keyEditor')
  modal.command=c;return
 case 'save':if(!modal?.nextKey)return
  prefs.bindings[modal.command.id]=modal.nextKey
  if(modal.nextKey===modal.command.initial)delete prefs.bindings[modal.command.id]
  break
 case 'reset':{
  const conflict=commands.find(t=>t!==c&&binding(t)===c.initial)
  if(conflict){note('默认按键正用于「'+conflict.label+'」，请先修改该操作');return}
  delete prefs.bindings[id];break
 }
 case 'all':sheet('恢复全套默认快捷键',`<p class="hint">「${esc(activeProfile().name)}」修改过的浏览和播放快捷键都会恢复默认。</p><div class="askActions">${pill('close','','取消')}${pill('kb:confirm','','恢复默认',true)}</div>`);return
 case 'confirm':prefs.bindings={};view.keys='all';break
 }
 persist();hideSheet();redrawAt(document.activeElement);note(op==='save'?'快捷键已保存':'已恢复默认快捷键')
}
document.addEventListener('keydown',e=>{
 if(!local||e.defaultPrevented||e.isComposing||e.key==='Process')return
 const k=e.key,target=e.target,text=target.matches('input:not([type=range]),textarea,select,[contenteditable=true]'),range=target.matches('input[type=range]')
 if(modal?.command){
  if(k==='Escape'){e.preventDefault();hideSheet();return}
  if(k==='Enter'){e.preventDefault();if(!e.repeat&&modal.nextKey)handleKeys('kb:save');return}
  if(k!=='Tab'){recordKey(e);return}
 }
 if(k==='Escape'||(e.altKey&&k==='ArrowLeft')||(!text&&k==='Backspace')){
  e.preventDefault()
  if(!modal&&playing&&playing?.fullscreen){fullscreen();return}
  if(!modal&&view.page==='search'&&text)query.blur()
  back();return
 }
 if(target===query&&k==='Enter'){
  e.preventDefault();document.body.classList.add('byKey')
  if(view.page==='search'){saveSearch();aim($('.tile:not(.dc-person)',main)||$('.tile',main))}
  else focusSearch()
  return
 }
 if(text&&k!=='Tab'&&!(target===query&&k==='ArrowDown'))return
 if(target.closest('video')||range&&k.startsWith('Arrow'))return
 if(k==='Tab'||k.startsWith('Arrow'))document.body.classList.add('byKey')
 if(k==='Tab'&&(modal||playing)){
  const buttons=available(modal?overlay:cinema),n=buttons.indexOf(document.activeElement)
  if(n===-1||n===0&&e.shiftKey||n===buttons.length-1&&!e.shiftKey){e.preventDefault();aim(e.shiftKey?buttons.at(-1):buttons[0])}
  if(playing)wake()
  return
 }
 if(!modal){
  const seq=keySequence(e),cmd=commands.find(c=>c.scope===(playing?'video':'browse')&&binding(c)===seq)
  if(cmd&&playing&&(playing.loading||playing.error||playing.ended)){
   if(playing.ended&&cmd.id==='pause'){e.preventDefault();pause()}
   return
  }
  if(cmd){
   e.preventDefault()
   if(e.repeat&&!['volumeUp','volumeDown','backward','forward'].includes(cmd.id))return
   if(playing)wake()
   cmd.run()
   return
  }
  if(k==='ContextMenu'&&target.dataset.item){e.preventDefault();context(target.dataset.item,+target.dataset.ep||0);return}
 }
 if(!e.ctrlKey&&!e.metaKey&&!e.altKey&&k.startsWith('Arrow')){e.preventDefault();move(k)}
})

