'use strict'

// Tasks are owned by the native queue. Only its public status is cached by this document.
const dlOrder=['running','queued','pausing','paused','failed','done']
const dlTabs={all:'全部',busy:'进行中',paused:'已暂停',failed:'失败',done:'已完成'}
const dlStatus={running:'下载中',queued:'排队中',pausing:'正在暂停',paused:'已暂停',failed:'下载失败',done:'已完成'}
const dlBusy=t=>['running','queued','pausing'].includes(t.status)
const dlCanPause=t=>t.status==='running'||t.status==='queued'
const dlCanResume=t=>t.status==='failed'||t.status==='paused'
let dlState={items:[],storage:null},dlError='',dlLast=0,dlSequence=0,dlInterval=0,dlPending=false,dlEditing=false
let dlRendered=''
const dlItems=()=>dlState.items
const dlRpc=(method,params={})=>rpc('dl.'+method,{profileId:prefs.profileId||local.active,...params})
const dlUid=uid=>dlItems().find(t=>t.uid===uid)
const dlTitle=t=>t.media.name+(t.media.tv?' · '+fmtEp(t.episode,t.season):'')
const dlArt=t=>episodeInfo(t.media.id,t.episode,t.season)?.still||t.media.still||t.media.bg||t.media.poster
const dlProvider=t=>srcNames[t.provider]||'本机'
const dlSource=t=>({provider:'local',ticket:t.uid,id:t.uid,name:t.filename,size:t.total,resolution:t.resolution,label:t.label})
const dlLayout=()=>JSON.stringify([dlError,dlState.storage?.folder,dlState.storage?.error,...dlItems().map(t=>[t.uid,t.status,t.available,t.error,t.total])])
function dlReady(id,e=1,season=currentSeason(id)){
 return dlItems().filter(t=>t.media.id===id&&t.status==='done'&&t.available&&
  (!t.media.tv||t.episode===+e&&t.season===+season)).map(dlSource)
}
function dlSize(n){
 if(!n)return '0 B'
 if(n<1024)return n+' B'
 const unit=Math.min(4,Math.floor(Math.log(n)/Math.log(1024)))
 return Number((n/1024**unit).toFixed(unit>=3?2:1))+' '+['B','KB','MB','GB','TB'][unit]
}
function dlCapacity(d){
 if(!d||d.error)return '<span class="dl-status">'+icon('circle-alert')+esc(d?.error||'正在检查存储空间…')+'</span>'
 const pct=d.total?100*(1-d.free/d.total):0
 return `<span><strong>可用 ${dlSize(d.free)}</strong> / ${dlSize(d.total)}</span>
  <span class="dl-meter" aria-hidden="true"><b style="width:${pct}%"></b></span>`
}
function dlStorage(origin,d=dlState.storage){
 const folder=esc(d?.folder||'')
 return `<button class="dl-storage" data-act="dl:location:${origin}" title="${folder}" aria-label="切换存储位置，当前为${folder}">
  <span class="dl-drive-icon">${icon('hard-drive')}</span>
  <span class="dl-drive-name"><strong>保存位置</strong><small>${folder||'正在读取…'}</small></span>
  <span class="dl-capacity" data-dl-capacity>${dlCapacity(d)}</span>
  <span class="dl-change">切换位置${icon('chevron-right')}</span>
 </button>`
}
function dlVisible(tab=view.dlTab||'all'){
 return dlItems().filter(t=>tab==='all'||(tab==='busy'?dlBusy(t):t.status===tab))
}
function dlProgress(t){
 const pct=t.total?Math.min(100,Math.floor(100*t.written/t.total)):0
 let reason=t.error
 if(t.status==='running'){
  const left=t.speed?Math.ceil((t.total-t.written)/t.speed):0
  reason=!t.total&&t.provider==='magnet'?'正在连接磁力节点…':
   t.total&&t.written===t.total?'正在保存文件…':
   t.speed?dlSize(t.speed)+'/s'+(left>0?' · 剩余约 '+(left>=60?Math.ceil(left/60)+' 分钟':left+' 秒'):''):
   t.written?'等待更多数据…':'正在连接下载源…'
 }
 if(t.status==='queued')reason='上一项完成后开始'
 if(t.status==='pausing')reason='正在保留进度…'
 if(t.status==='paused'&&!reason)reason='可从当前位置继续'
 const title=t.total?`${pct}% · ${dlSize(t.written)} / ${dlSize(t.total)}`:'已保存 '+dlSize(t.written)
 const waiting=t.status==='running'&&!t.total
 return `<div class="dl-track${waiting?' indeterminate':''}" role="progressbar" aria-label="下载进度" ${t.total?'aria-valuenow="'+pct+'"':''}>
  <i style="${waiting?'':'width:'+pct+'%'}"></i></div>
  <div class="dl-progress-copy"><span>${title}</span><span>${esc(reason||'')}</span></div>`
}
function dlRow(t,choosing,checked){
 const title=dlTitle(t), done=t.status==='done', failed=t.status==='failed', missing=done&&!t.available
 const id=t.uid, action=done?'play':dlBusy(t)?'pause':'resume'
 const label=done?'离线播放':t.status==='pausing'?'正在暂停':dlBusy(t)?'暂停':failed?'重试':'继续下载'
 const thumb=`${img(dlArt(t))}<span>${icon(choosing?(checked?'check':'plus'):done&&!missing?'play':'info')}</span>`
 const extra=t.code==='login'?act('dl:login:'+id,'','重新授权','dl-link'):
  t.code==='p2p_disabled'&&!prefs.p2p?act('src:p2p','','启用 P2P','dl-link'):
  ['changed','p2p_expired','p2p_file'].includes(t.code)?act('dl:version:'+id,'','重新选源','dl-link'):''
 const info=`<div class="dl-info"><div class="dl-name"><h3>${esc(title)}</h3>
  <span class="dl-state">${missing||failed?icon('circle-alert'):done?icon('circle-check'):''}${missing?'文件不可用':dlStatus[t.status]}</span></div>
  <div class="dl-meta">${esc([t.resolution||t.label,dlProvider(t),done?dlSize(t.total):''].filter(Boolean).join(' · '))}</div>
  ${done?(missing?`<div class="dl-status">${esc(t.error)}</div>`:''):
    `<div class="dl-progress" data-dl-progress="${id}">${dlProgress(t)}</div>`}
  ${!choosing&&extra?`<div class="dl-error-actions">${extra}</div>`:''}</div>`
 return `<article class="dl-task ${checked?'dl-checked':''} ${done?'dl-saved':''}" data-dl-id="${id}">
  ${choosing?`<button class="dl-select" data-act="dl:select:${id}" aria-pressed="${checked}" aria-label="选择${esc(title)}"><span>${checked?icon('check'):''}</span></button>`:''}
  ${choosing?`<div class="dl-thumb">${thumb}</div>`:`<button class="dl-thumb" data-act="${done&&!missing?'dl:play:':'dl:info:'}${id}" aria-label="${done&&!missing?'离线播放':'查看任务'}${esc(title)}">${thumb}</button>`}
  ${info}
  ${choosing?'':`<div class="dl-row-tools">${act('dl:'+action+':'+id,failed?'rotate-cw':dlBusy(t)?'pause':'play',label,'minor dl-main-action',label,t.status==='pausing'||missing?'disabled':'')}
   ${act('dl:info:'+id,'ellipsis','','tool','任务详情与更多操作，'+title)}
   ${act('dl:delete:'+id,'trash-2','','tool','删除'+title)}</div>`}
 </article>`
}

function downloads(){
 dlRendered=dlLayout()
 const tab=view.dlTab||'all', list=dlVisible(tab).sort((a,b)=>dlOrder.indexOf(a.status)-dlOrder.indexOf(b.status)), picking=Array.isArray(view.dlPick)
 const marked=list.filter(t=>view.dlPick?.includes(t.uid))
 const tools=`<div class="dl-tools">${picking?'':act('dl:open','folder-open','打开本地文件','minor')}
  ${dlItems().length?act('dl:manage',picking?'check':'list-checks',picking?'完成':'管理','minor'):''}
  ${act('dl:settings','settings-2','','tool','下载设置')}</div>`
 const filters=Object.entries(dlTabs).map(([key,label])=>`<button class="chip" data-act="dl:tab:${key}" aria-pressed="${tab===key}">${label}<small>${dlVisible(key).length}</small></button>`).join('')
 const allMarked=list.length&&list.length===marked.length
 const selection=`<div class="dl-batch">
  ${act('dl:all',allMarked?'check':'',allMarked?'取消全选':'全选','minor')}
  <span aria-live="polite">已选 ${marked.length} 项</span>
  ${marked.some(dlCanPause)?act('dl:batch-pause','pause','暂停','minor'):''}
  ${marked.some(t=>['paused','failed'].includes(t.status))?act('dl:batch-resume','play','继续下载','minor'):''}
  ${act('dl:delete:marked','trash-2','删除','minor','删除所选任务',marked.length?'':'disabled')}
 </div>`
 const busy=dlItems().some(dlCanPause)
 const group=!picking&&(tab==='all'||tab==='busy')&&(busy||dlItems().some(t=>t.status==='paused'))?
  act(busy?'dl:pause-all':'dl:resume-all',busy?'pause':'play',busy?'全部暂停':'全部继续','dl-quick'):''
 const body=dlError?`<div class="dl-empty"><p>${esc(dlError)}</p>${act('dl:reload','rotate-cw','重新读取','minor')}</div>`:list.length?list.map(t=>dlRow(t,picking,marked.includes(t))).join(''):
  `<div class="dl-empty">${icon('download')}<h2>${tab==='all'?'暂无下载':'没有'+dlTabs[tab]+'的任务'}</h2>
  <p>${tab==='all'?'在影片详情中选择下载版本，完成后即可离线观看。':''}</p>
  ${tab==='all'?act('dl:discover','compass','发现影片','minor'):act('dl:tab:all','','查看全部','minor')}</div>`
 return head('下载',tools)+`<div class="dl-root">
  ${dlStorage('main')}
  <div class="dl-toolbar"><div class="filters dl-tabs">${filters}</div>${group}</div>
  ${picking&&list.length?selection:''}
  <section aria-label="下载任务">${body}</section>
 </div>`
}
function downloadSettings(){
 dlRendered=dlLayout()
 const list=dlItems(), completed=list.filter(t=>t.status==='done').length
 return `<div class="dl-settings">
 ${dlStorage('settings')}
 <p class="hint">下载将保存在所选文件夹的 CloudTV 目录中，切换位置不会移动已有文件。</p>
 <div class="settingBox">
 ${prefRow('dl:show','download','管理下载','查看进度、继续中断的任务或离线播放',completed+' 项已完成')}
 ${prefRow('dl:open','file-video','打开本地文件','使用播放器打开电脑上的视频文件')}
 </div>
 ${dlError?`<p class="dl-warning">${esc(dlError)}</p>`:''}
 </div>`
}

function dlAbout(t){
 return `<div class="dl-about"><div class="dl-mini">${img(dlArt(t))}</div>
  <div><h3>${esc(dlTitle(t))}</h3><p>${esc([dlProvider(t),t.resolution||t.label,t.total?dlSize(t.total):'大小未知'].filter(Boolean).join(' · '))}</p></div></div>`
}
function dlWarning(message){
 return message?`<p class="dl-warning" role="alert">${icon('circle-alert')}${esc(message)}</p>`:''
}
function dlRepaint(){
 if(modal||playing||!$('.dl-root,.dl-settings',main))return
 if(dlRendered!==dlLayout()){
  redrawAt(document.activeElement)
  return
 }
 if(dlState.storage)for(const el of $$('[data-dl-capacity]',main))el.innerHTML=dlCapacity(dlState.storage)
 for(const t of dlItems().filter(dlBusy)){
  const progress=$('[data-dl-progress="'+t.uid+'"]',main)
  if(progress)progress.innerHTML=dlProgress(t)
 }
}
async function dlRefresh(render=true){
 const seq=++dlSequence,profile=prefs.profileId||local.active
 dlPending=true
 try{
  const data=await dlRpc('list')
  if(seq!==dlSequence||profile!==(prefs.profileId||local.active))return
  dlState=data
  dlError=''
  register(data.items.map(t=>t.media).filter(m=>!byId[m.id]))
 }catch(e){
  if(seq!==dlSequence||e.code==='cancelled')return
  dlError=e.message||'无法读取下载记录，请检查存储空间'
 }finally{
  if(seq===dlSequence){dlLast=Date.now();dlPending=false}
 }
 syncChrome()
 if(render)dlRepaint()
}
function dlPoll(){
 if(document.hidden||dlPending||dlEditing)return
 const active=dlItems().some(dlBusy), visible=view.page==='downloads'||!!$('.dl-settings',main)
 if(!active&&!visible)return
 if(visible&&!modal&&!playing&&dlRendered!==dlLayout())dlRepaint()
 if(Date.now()-dlLast>=(active?750:4000))dlRefresh()
}
async function initDownloads(){
 clearInterval(dlInterval)
 dlState={items:[],storage:null}
 await dlRefresh(false)
 dlInterval=setInterval(dlPoll,1000)
}
function mountDownloads(){
 if(!dlPending&&Date.now()-dlLast>1000)dlRefresh()
}
function onDownloadClose(){
 if(modal?.preparing)cancelRpc('dl.prepare')
 const token=modal?.draft?.token||modal?.removal?.token
 if(token&&!modal?.committing)dlRpc('cancel',{token}).catch(()=>{})
}
function dlConfirm(t,message=''){
 const d=t.storage
 const low=t.total>d.available
 const warning=message||d.error||(t.duplicate?'该版本已在此位置的下载列表中。':low?
  '空间不足，还需释放 '+dlSize(t.total-d.available)+'。请选择其他位置或较小的版本。':'')
 const review=t.requiresTransfer&&!t.duplicate
 const label=review?'转存并下载':'开始下载'
 const submit=t.duplicate?act('dl:show:'+t.duplicate,'list-video','查看任务','pill primary'):
  act('dl:start','download',label,'pill primary',label,d.error||low?'disabled':'')
 sheet('下载到本机',dlAbout(t)+`<div class="dl-subtitle">保存位置</div>${dlStorage('confirm',d)}
  <div class="dl-summary">
   <div><span>预计下载</span><b>${t.total?dlSize(t.total):'大小未知'}</b></div>
   ${d.reserved?`<div><span>其他任务待写入</span><b>${dlSize(d.reserved)}</b></div>`:''}
   ${!t.duplicate&&!d.error&&!low&&t.total?`<div><span>全部下载后可用</span><b>${dlSize(d.available-t.total)}</b></div>`:''}
  </div>
  ${dlWarning(warning)}
  ${warning&&!t.duplicate?act('dl:recheck','refresh-cw','重新检查','minor'):''}
  ${review?`<p class="dl-local-warning">将先把分享文件转存至你的${esc(dlProvider(t))}，占用网盘空间，再下载到本机。删除本机文件不会删除网盘原件。</p>`:''}
  ${t.provider==='magnet'?'<p class="footnote">下载时会连接 P2P 节点，并可能上传已获取的分片。</p>':''}
  <div class="dl-buttons">${act('close','','取消','minor')}${act('dl:source','layers','更换版本','minor')}${submit}</div>`,
  'dl-sheet',d.error||low||review?'.dl-storage':'.primary')
 modal.draft=t
}
async function enlist(id,episode,source,season=currentSeason(id)){
 if(modal?.preparing||modal?.committing)return
 if(modal?.kind?.startsWith('src-'))onSourceClose()
 const media=byId[id]
 if(!media||!source?.ticket){note('片源已失效，请重新选源');return}
 const t={media,episode:+episode||1,season:+season,provider:source.provider,total:Number(source.size)||0,
  label:source.label,resolution:source.resolution}
 sheet('正在准备下载…',dlAbout(t)+`<div class="dl-prepare" role="status">${icon('loader-circle')}正在检查片源与本机存储…</div>`+
  row('close','x','取消'),'dl-sheet')
 const page=modal
 page.preparing=true
 try{
  const {id,key,type,name,en,year,genre,poster,bg}=media
  const result=await dlRpc('prepare',{source,episode:t.episode,season:t.season,media:{id,key,type,name,en,year,genre,poster,bg,still:dlArt(t)}})
  if(modal!==page){dlRpc('cancel',{token:result.token}).catch(()=>{});return}
  dlConfirm({...t,...result})
 }catch(e){
  if(page!==modal||e.code==='cancelled')return
  sheet('无法准备下载',dlAbout(t)+dlWarning(e.message)+row('dl:retry','rotate-cw','重试')+
   row('dl:source','layers','重新选择片源')+row('close','x','取消'),'dl-sheet')
  modal.draft=t
  modal.retry=()=>enlist(id,episode,source,season)
 }
}
async function dlLocation(origin,el,recheck=false){
 if(dlEditing||modal?.committing)return
 const page=modal,t=page?.draft
 dlEditing=true
 el.disabled=true
 try{
  const folder=recheck?t.storage.folder:await rpc('system.folder')
  if(!folder||page!==modal)return
  if(t){
   const d=await dlRpc('storage',{folder,token:t.token})
   if(page===modal)dlConfirm({...t,storage:d,duplicate:d.duplicate})
  }else{
   await dlRpc('setFolder',{folder})
   await dlRefresh()
   note('新任务将保存到所选位置')
  }
 }catch(e){
  if(t&&page===modal)dlConfirm(t,e.message)
  else if(!t)note(e.message)
 }finally{
  dlEditing=false
  if(el.isConnected)el.disabled=false
  if(page===modal&&!playing)place(t?el:$('[data-act="dl:location:'+origin+'"]',main))
 }
}
async function dlStart(t){
 const page=modal
 if(!t?.token||page.committing||dlEditing)return
 page.committing=true
 for(const b of $$('button',overlay))b.disabled=true
 const submit=$('[data-act="dl:start"]',overlay)
 if(submit)submit.textContent='正在加入队列…'
 try{
  const result=await dlRpc('start',{token:t.token,folder:t.storage.folder,confirmed:!!t.requiresTransfer})
  await dlRefresh(false)
  if(page!==modal){note('已加入下载');return}
  if(view.page==='downloads'){dlShow(result.uid);return}
  sheet(result.duplicate?'该版本已在下载列表':'已加入下载',dlAbout(t)+
   `<p class="hint">可在下载页查看进度，任务完成后即可离线观看。</p>
   <div class="dl-buttons">${act('close','','继续浏览','minor')}${act('dl:show:'+result.uid,'download','查看下载','pill primary')}</div>`,
   'dl-sheet','.primary')
 }catch(e){
  if(page===modal)dlConfirm(t,e.message)
  else note(e.message)
 }
}
function dlInfo(t){
 const action=t.available?row('dl:play:'+t.uid,'play','离线播放'):dlCanPause(t)?row('dl:pause:'+t.uid,'pause','暂停下载'):
  dlCanResume(t)?row('dl:resume:'+t.uid,'rotate-cw',t.status==='failed'?'重试下载':'继续下载'):''
 sheet('任务详情',dlAbout(t)+`<div class="dl-summary">
  <div><span>任务状态</span><b>${dlStatus[t.status]}</b></div>
  <div><span>已保存</span><b>${dlSize(t.written)} / ${t.total?dlSize(t.total):'大小未知'}</b></div>
  <div><span>保存位置</span><b>${esc(t.folder)}</b></div>
  <div><span>文件名</span><b>${esc(t.filename)}</b></div>
 </div>`+dlWarning(t.error)+action+
  row('dl:detail:'+t.uid,'info','查看影片详情')+row('dl:version:'+t.uid,'layers','选择其他下载版本')+
  row('dl:delete:'+t.uid,'trash-2','删除任务和文件'),'dl-sheet')
}
function dlShow(uid){
 if(playing){hideSheet(false);exitPlayer()}
 const t=dlUid(uid)
 go('downloads',t?{dlTab:t.status==='done'?'done':'all'}:{})
 if(t)aim($('[data-dl-id="'+uid+'"] button:not(:disabled)',main))
}
async function dlChange(list,resume,el){
 if(dlEditing||!list.length)return
 if(modal){hideSheet();el=document.activeElement}
 dlEditing=true
 try{
  await dlRpc(resume?'resume':'pause',{uids:list.map(t=>t.uid)})
  if(view.dlPick)view.dlPick=[]
  await dlRefresh(false)
  if(view.page!=='downloads'||modal||playing)return
  const t=list.length===1&&dlUid(list[0].uid)
  const focus=t&&dlVisible().includes(t)&&t.status!=='pausing'?'dl:'+(resume?'pause':'resume')+':'+t.uid:
   'dl:tab:'+(view.dlTab||'all')
  redrawAt(el,focus)
  if(!resume)note('已保留下载进度')
  else if(t?.status==='queued')note('已加入下载队列')
 }catch(e){note(e.message)}
 finally{dlEditing=false}
}
async function dlAskDelete(list){
 if(!list.length||dlEditing)return
 const page=modal
 dlEditing=true
 try{
  const removal=await dlRpc('requestDelete',{uids:list.map(t=>t.uid)})
  if(modal!==page||view.page!=='downloads'){
   await dlRpc('cancel',{token:removal.token})
   return
  }
  const title=list.length===1?'《'+esc(dlTitle(list[0]))+'》':'选中的 '+removal.count+' 个任务'
  sheet('删除下载任务和文件？',
   `<p class="dl-explain">将停止并删除${title}，预计释放 ${dlSize(removal.written)}。本机文件删除后无法撤销，网盘原件不受影响。</p>
   <div class="dl-buttons">${act('close','','取消','minor')}${act('dl:forget','','仅移除记录','minor')}${act('dl:remove','trash-2','确认删除','pill primary')}</div>`,
   'dl-sheet','[data-act="close"].minor')
  modal.removal=removal
 }catch(e){note(e.message)}
 finally{dlEditing=false}
}
async function dlRemove(keepFiles){
 const page=modal, removal=modal?.removal
 if(!removal||page.committing)return
 page.committing=true
 for(const b of $$('button',overlay))b.disabled=true
 try{
  await dlRpc('delete',{token:removal.token,keepFiles})
  await dlRefresh(false)
  if(page===modal)hideSheet()
  if(view.page==='downloads'&&!modal&&!playing){
   delete view.dlPick
   if(!dlVisible().length)view.dlTab='all'
   redrawAt(document.activeElement,dlItems().length?'dl:tab:'+(view.dlTab||'all'):'dl:open')
  }
  note(keepFiles?'已移除记录，文件已保留':'已删除 '+removal.count+' 项下载')
 }catch(e){
  if(page===modal)sheet('未能删除',dlWarning(e.message)+'<p class="hint">若原文件已更改或设备已断开，可重新选择任务并仅移除记录。</p>'+row('close','x','关闭'),'dl-sheet')
  await dlRefresh()
 }
}

function handleDownloads(action,el){
 if(!action.startsWith('dl:'))return false
 const [,cmd,x]=action.split(':'), item=dlUid(x), list=dlItems(), draft=modal?.draft
 const selected=()=>dlVisible().filter(t=>view.dlPick?.includes(t.uid))
 switch(cmd){
 case 'open':openLocalFile();break
 case 'settings':go('settings',{section:'downloads'},el);break
 case 'reload':dlRefresh();break
 case 'show':dlShow(x);break
 case 'discover':go('discover',{},el);break
 case 'location':dlLocation(x,el);break
 case 'recheck':dlLocation('confirm',el,true);break
 case 'retry':modal?.retry?.();break
 case 'source':
  if(draft){
   onDownloadClose()
   chooseSource(draft.media.id,'download',draft.episode,draft.season)
  }
  break
 case 'start':dlStart(draft);break
 case 'tab':
  view.dlTab=x
  if(view.dlPick)view.dlPick=[]
  redrawAt(el)
  aim($('[data-act="dl:tab:'+x+'"]',main))
  break
 case 'manage':
  if(view.dlPick)delete view.dlPick
  else view.dlPick=[]
  redrawAt(el)
  break
 case 'select':
  if(item&&view.dlPick){
   view.dlPick=view.dlPick.includes(x)?view.dlPick.filter(uid=>uid!==x):[...view.dlPick,x]
   redrawAt(el)
  }
  break
 case 'all':
  view.dlPick=selected().length===dlVisible().length?[]:dlVisible().map(t=>t.uid)
  redrawAt(el)
  break
 case 'pause':case 'resume':if(item)dlChange([item],cmd==='resume',el);break
 case 'pause-all':dlChange(list.filter(dlCanPause),false,el);break
 case 'resume-all':dlChange(list.filter(t=>t.status==='paused'),true,el);break
 case 'batch-pause':case 'batch-resume':
  dlChange(selected().filter(cmd==='batch-resume'?dlCanResume:dlCanPause),cmd==='batch-resume',el)
  break
 case 'login':if(item)openDrive(item.provider);break
 case 'info':if(item)dlInfo(item);break
 case 'detail':if(item)go('detail',{id:item.media.id},el);break
 case 'version':if(item)chooseSource(item.media.id,'download',item.episode,item.season);break
 case 'play':
  if(item?.available)startPlayback({media:byId[item.media.id]||item.media,season:item.season,episode:item.episode,source:dlSource(item),resume:true})
  break
 case 'delete':dlAskDelete(x==='marked'?selected():item?[item]:[]);break
 case 'remove':case 'forget':dlRemove(cmd==='forget');break
 default:return false
 }
 return true
}
main.addEventListener('keydown',e=>{
 if(view.page!=='downloads'||modal||playing||!view.dlPick)return
 const action=e.key==='Escape'?'manage':(e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='a'?'all':
  e.key==='Delete'&&view.dlPick.length?'delete:marked':''
 if(!action)return
 e.preventDefault()
 e.stopPropagation()
 const target=$('[data-act="dl:'+action+'"]',main)
 if(target&&!target.disabled)handleDownloads('dl:'+action,target)
})
