// The active profile owns all saved lists, tracking and watched episode keys.
const libTabs = ['我的片单','追剧','观看历史','已看']
const libSortLabels = ['最近加入','最早加入','片名升序','片名降序']
const libLists = () => [{key:'likes',name:'我的片单',ids:prefs.likes},...prefs.lists]
const libList = (key=view.libList) => libLists().find(l=>l.key===key) || libLists()[0]
const libFollowing = id => (prefs.following || []).includes(id)
const libSeenIds = () => [...new Set((prefs.watched || []).map(key=>key.split(':')[0]))].filter(id=>byId[id])
const libEpisodeKeys=(id,s)=>episodeNumbers(id,s).map(n=>`${id}:${s}:${n}`)
const libEpisodeKey=(id,s,n)=>`${id}:${s}:${n}`

function libAllKeys(id){
 return seasonsFor(id).flatMap(s=>libEpisodeKeys(id,s))
}
function libAllWatched(keys){
 const watched=new Set(prefs.watched)
 return keys.length>0&&keys.every(key=>watched.has(key))
}
function libSeasonWatched(id,season){
 return prefs.watched?.includes(id)||libAllWatched(libEpisodeKeys(id,season))
}
function isWatched(id,ep=0,season=currentSeason(id)){
 if(prefs.watched?.includes(id))return true
 if(!byId[id]?.tv)return false
 if(ep)return !!prefs.watched?.includes(libEpisodeKey(id,season,ep))
 return libAllWatched(libAllKeys(id))
}

// A series may be marked from a card before its episodes are available.
// Expand that whole-series mark when editing one season or episode.
function libSetWatched(id,keys,done){
 const watched=new Set(prefs.watched)
 const entire=keys.includes(id)
 if(byId[id]?.tv){
  if(entire){
   for(const key of watched)if(key.startsWith(id+':'))watched.delete(key)
  }else if(watched.delete(id)){
   for(const key of libAllKeys(id))watched.add(key)
  }
 }
 for(const key of keys)watched.delete(key)
 prefs.watched=done?[...keys,...watched]:[...watched]
 if(done){
  if(entire){
   for(const key in prefs.positions)if(key.startsWith(id+':'))delete prefs.positions[key]
  }else{
   for(const key of keys)delete prefs.positions[key]
  }
  prefs.activity=prefs.activity.filter(([media,ep,,s])=>
   id!==media||(!entire&&!keys.includes(libEpisodeKey(id,s??1,ep))))
 }
 return done
}
function libMarkWatched(id,ep=0,season=currentSeason(id),done=true){
 let keys=[id]
 if(byId[id]?.tv){
  if(ep)keys=[libEpisodeKey(id,season,ep)]
  else if(done){
   const known=libAllKeys(id)
   if(known.length)keys=known
  }
 }
 return libSetWatched(id,keys,done)
}
function toggleWatched(id,ep=0,season=currentSeason(id)){
 return libMarkWatched(id,ep,season,!isWatched(id,ep,season))
}
function libFinish(message='',focus=''){
 const origin=modal?previousFocus:document.activeElement
 persist()
 hideSheet(false)
 if(!playing)redrawAt(origin,focus)
 if(message)note(message)
}
function libBatchWatch(op,id,n,s){
 let keys,done=true
 if(op==='season'){
  keys=libEpisodeKeys(id,n)
  done=!libSeasonWatched(id,n)
 }else if(op==='previous'){
  keys=seasonsFor(id).filter(season=>season>0&&season<n).flatMap(season=>libEpisodeKeys(id,season))
 }else{
  keys=episodeNumbers(id,s).filter(ep=>ep<n).map(ep=>libEpisodeKey(id,s,ep))
 }
 if(!keys.length){note('没有可标记的剧集');return}
 libSetWatched(id,keys,done)
 libFinish(`已将 ${keys.length} 集标记为${done?'已看':'未看'}`)
}

function libPosterStack(ids){
 const posters=ids.map(id=>byId[id]?.poster).filter(Boolean).slice(0,3)
 return `<span class="lib-stack">${posters.length?posters.map(url=>img(url)).join(''):icon('list-video')}</span>`
}
function libCollectionStrip(){
 const lists=libLists(),selected=libList()
 if(lists.length<2)return ''
 return `<div class="lib-collections filters" aria-label="切换片单">${lists.map(list=>
  `<button class="lib-collection" data-act="lib:list:${esc(list.key)}" aria-pressed="${list.key===selected.key}" title="${esc(list.name)}">
   ${libPosterStack(list.ids)}<span><b>${esc(list.name)}</b><small>${list.ids.length} 部</small></span>
  </button>`).join('')}</div>`
}
const libGenres=id=>(byId[id]?.genre||'').split(/\s*\/\s*/).filter(Boolean)
function libFiltered(ids,kind=view.libType,filters=view.libFilters||{}){
 return ids.filter(id=>{
  const m=byId[id]
  if(!m||kind==='电影'&&m.tv||kind==='剧集'&&!m.tv)return false
  if(filters.genre&&!libGenres(id).includes(filters.genre))return false
  if(filters.year&&String(m.year)!==filters.year)return false
  if(filters.watched&&isWatched(id)!==(filters.watched==='已看'))return false
  return true
 })
}
function libFilters(){
 const ids=libList().ids, selected=view.libFilters||{}
 const field=(name,label,choices)=>`<section class="lib-field"><h3>${label}</h3><div class="lib-options">
  ${['',...choices].map(value=>`<button class="chip" data-act="lib:filter:${name}" data-value="${esc(value)}" aria-pressed="${(selected[name]||'')===value}">${esc(value||'全部')}</button>`).join('')}
 </div></section>`
 const genre=[...new Set(ids.flatMap(libGenres))]
 const years=[...new Set(ids.map(id=>String(byId[id]?.year||"")).filter(Boolean))].sort((a,b)=>b-a)
 sheet('筛选影片',field('watched','观看状态',['已看','未看'])+field('genre','题材',genre)+field('year','年份',years)+
  libFooter('lib:resetFilter','重置','lib:applyFilter','查看结果'),'lib-modal')
 libRefreshFilter()
}
function libReadFilter(){
 const result={}
 for(const button of $$('.lib-options [aria-pressed=true]',overlay)){
  if(button.dataset.value)result[button.dataset.act.split(':')[2]]=button.dataset.value
 }
 return result
}
function libRefreshFilter(){
 const count=libFiltered(libList().ids,view.libType,libReadFilter()).length
 $('[data-act="lib:applyFilter"]',overlay).textContent=`查看 ${count} 部影片`
}
function libToolbar(tools=''){
 return `<div class="lib-toolbar">${chips(['全部','电影','剧集'],view.libType||'全部','lib:type')}<div class="lib-tools">${tools}</div></div>`
}
function libNoItems(title,hint,action,label,ico='film'){
 return `<div class="lib-empty">${icon(ico)}<h2>${esc(title)}</h2><p>${esc(hint)}</p>${action?act(action,'',label,'minor'):''}</div>`
}
function libSaved(){
 const list=libList(), sort=view.libOrder||0,ids=libFiltered(list.ids)
 if(sort===1)ids.reverse()
 if(sort>=2)ids.sort((a,b)=>(sort===2?1:-1)*byId[a].name.localeCompare(byId[b].name,'zh-CN',{numeric:true}))
 const filters=Object.values(view.libFilters||{})
 let body=libCollectionStrip()
 if(!list.ids.length)return body+libNoItems('这张片单还没有影片','可从影片详情加入，也可以直接挑选。','lib:members:'+list.key,'添加影片','list-plus')
 body+=libToolbar(
  (filters.length?act('lib:clearFilter','x',esc(filters.join(' · ')),'lib-reset','清除筛选'):'')+
  act('lib:filters','sliders-horizontal','筛选','minor')+
  act('lib:sort','arrow-down-wide-narrow',libSortLabels[sort],'minor')
 )
 if(!ids.length)return body+libNoItems('没有符合条件的影片','试试其他类型或年份。','lib:clearFilter','清除筛选','list-filter')
 return body+grid(ids)
}
function libHistoryRows(seen){
 return libFiltered(seen?libSeenIds():prefs.activity.map(r=>r[0]),view.libType,{})
}
function libHistoryCard(id,seen){
 const m=byId[id],record=active(id),ep=record?.[1]||1,season=record?.[3]??1
 const pct=Math.min(100,Math.max(0,Number(record?.[2])||0))
 const elapsed=Number(record?.[4])||0, duration=Number(record?.[5])||0
 const minutes=duration?Math.ceil((duration-elapsed)/60):Math.round((m.duration||0)*(1-pct/100))
 const editing=view.libManaging, selected=(view.libSelected||[]).includes(id)
 const action=editing?'lib:select:'+id:seen?'detail:'+id:`lib:play:${id}:${ep}:${season}`
 const pic=seen?m.poster:m.tv?epPic(id,ep,season):m.still
 const watchedCount=seen&&m.tv?(prefs.watched||[]).filter(k=>k.startsWith(id+':')).length:0
 const watched=watchedCount?'已看 '+watchedCount+' 集':'已看完'
 const subtitle=seen?(m.tv?watched:m.year):m.tv?fmtEp(ep,season):m.year
 const title=`${editing?'选择':seen?'查看':'继续观看'}${m.name} ${subtitle||''}`
 const remain=minutes>0?'剩余 '+remaining(minutes):Math.round(pct)+'%'
 return `<button class="tile lib-history-card" data-act="${action}" ${editing?`aria-pressed="${selected}"`:`data-item="${id}"`} aria-label="${esc(title)}">
  <span class="art">${img(pic||m.bg||m.poster)}
   ${seen||!prefs.showProgress?'':`<span class="remain">${remain}</span><span class="progress"><i style="width:${pct}%"></i></span>`}
   ${editing?`<span class="lib-box">${icon('check')}</span>`:`<span class="tileHover"><span>${icon(seen?'info':'play')}</span></span><span class="tile-tools" data-tools="${id}" title="更多操作">${icon('ellipsis')}</span>`}
  </span>
  <span class="under"><b>${esc(m.name)}</b></span><span class="sub">${esc(subtitle||'')}</span>
 </button>`
}
function libHistory(seen){
 const ids=libHistoryRows(seen)
 const paused=!seen&&!prefs.history?`<div class="lib-paused">${icon('pause')}已暂停记录播放进度${act('lib:enableHistory','','恢复记录','minor')}</div>`:''
 if(!(seen?libSeenIds():prefs.activity).length)return paused+libNoItems(seen?'还没有已看记录':'还没有观看记录',seen?'在影片详情中可以将电影或剧集标为已看。':'观看中的电影和剧集会显示在这里。','discover','去发现',seen?'circle-check':'history')
 const count=(view.libSelected||[]).length
 const controls=view.libManaging?`<div class="lib-toolbar"><div class="lib-tools">${act('lib:all','list-checks',count===ids.length?'取消全选':'全选','minor')}<span class="count">已选 ${count} 项</span></div>${act('lib:removeSelected','trash-2','移除所选','minor lib-danger','移除所选',count?'':'disabled')}</div>`:
  libToolbar(act('lib:clearAll','trash-2',seen?'清空已看':'清空历史','minor'))
 const content=ids.length?`<div class="grid ${seen?'':'landscape'}">${ids.map(id=>libHistoryCard(id,seen)).join('')}</div>`:libNoItems('没有符合条件的影片','','lib:type:全部','查看全部')
 return paused+controls+content
}
function libRemoveConfirm(all){
 const seen=view.tab==='已看'
 const count=all?(seen?libSeenIds():prefs.activity).length:view.libSelected.length
 const title=all?(seen?'清空已看记录':'清空观看历史'):'移除所选记录'
 const text=seen?`将取消 ${count} 部影片的已看标记，包括各集的已看状态。片单和续播进度会保留。`:`将移除 ${count} 条观看记录和对应的续播进度。片单和已看标记会保留。`
 sheet(title,`<p class="hint">${text}</p>`+libFooter('close','取消','lib:confirmRemove:'+(all?'all':'selection'),all?'确认清空':'确认移除',true),'lib-modal')
}
function libRemoveHistory(all){
 const selected=new Set(view.libSelected||[])
 if(view.tab==='已看')prefs.watched=all?[]:(prefs.watched||[]).filter(k=>!selected.has(k.split(':')[0]))
 else{
  prefs.activity=all?[]:prefs.activity.filter(r=>!selected.has(r[0]))
  if(all)prefs.positions={}
  else for(const key in prefs.positions)if(selected.has(key.split(':')[0]))delete prefs.positions[key]
 }
 view.libManaging=false
 view.libSelected=[]
 libFinish(all?'已清空记录':'已移除所选记录','lib:tab:'+view.tab)
}

// The first special is not normally the first playable episode.
function libTrackingState(id){
 if(!byId[id]?.tv)return null
 const record=active(id), current=record&&libEpisodeKey(id,record[3]??1,record[1])
 const seasons=seasonsFor(id).filter(s=>s>0)
 if(!seasons.length||record?.[3]===0)seasons.push(0)
 const all=seasons.flatMap(s=>libEpisodeKeys(id,s)),watched=new Set(prefs.watched)
 if(!all.length)return {id,missing:true,complete:watched.has(id)}
 const unseen=watched.has(id)?[]:all.filter(k=>!watched.has(k))
 const resume=current&&unseen.includes(current)
 const last=all.findLastIndex(k=>watched.has(k))
 const next=unseen.length?(all[last+1]||unseen[0]):all.at(-1)
 const target=resume?current:next
 const [season,ep]=target.split(':').slice(1).map(Number)
 return {id,ep,season,done:all.length-unseen.length,total:all.length,resume:resume?Math.min(100,Math.max(0,Number(record[2])||0)):0,complete:!unseen.length}
}
function libTrackingCard({id,ep,season,done,total,resume,complete,missing}){
 if(missing){
  return `<article class="lib-show" data-series-id="${id}">${tile(id)}
   <div class="lib-show-tools"><span>正在读取剧集…</span>
    ${act('lib:follow:'+id,'bookmark-check','','tool','取消追剧')}
   </div></article>`
 }
 const m=byId[id], episode=fmtEp(ep,season),key=`${id}:${ep}:${season}`
 const status=complete?'已追完':resume?`继续观看 · ${Math.round(resume)}%`:done?'下一集':'开始观看'
 const hidden=prefs.hideSpoilers&&!resume&&!complete
 const name=hidden?'':episodesFor(id,season)[ep-1]||''
 return `<article class="lib-show" data-series-id="${id}">
  <button class="tile lib-feature" data-item="${id}" data-act="${complete?'detail:'+id:'lib:play:'+key}" aria-label="${esc(status+' '+m.name+' '+episode)}">
   <span class="art ${hidden?'spoiler':''}">${img(epPic(id,ep,season))}
    <span class="lib-caption"><small>${status}</small><b>${esc(m.name)}</b><span>${episode}${name&&!/^第\s*\d+\s*集$/.test(name)?'　'+esc(name):''}</span></span>
    <span class="lib-launch">${icon(complete?'info':'play')}</span>
    <span class="tile-tools" data-tools="${id}" title="更多操作">${icon('ellipsis')}</span>
    ${resume&&prefs.showProgress?`<span class="progress"><i style="width:${resume}%"></i></span>`:''}
   </span>
  </button>
  <div class="lib-show-tools"><span>已看 ${done} / ${total} 集</span>
   ${act('lib:episodes:'+id+':'+season,'list-video','选集','lib-text')}
   ${complete?'':act('lib:watch:'+key,'circle-check','','tool','标记本集已看')+act('lib:source:'+key,'layers','','tool','选择片源')}
   ${act('lib:follow:'+id,'bookmark-check','','tool','取消追剧')}
  </div>
 </article>`
}
function libMatchesStatus(show){
 const status=view.libStatus||'全部'
 return status==='全部'||(status==='已追完')===show.complete
}
function libTracking(){
 const shows=(prefs.following||[]).map(libTrackingState).filter(Boolean)
 if(!shows.length)return libNoItems('还没有正在追的剧集','选择感兴趣的剧集，就能从这里接着看。','lib:members:follow','添加追剧','monitor-play')
 const status=view.libStatus||'全部'
 const list=shows.filter(libMatchesStatus)
 return `<div class="lib-toolbar">${chips(['全部','在追','已追完'],status,'lib:status')}<span class="count">${list.length} 部剧集</span></div>`+
  (list.length?`<div class="lib-shows">${list.map(libTrackingCard).join('')}</div>`:libNoItems('没有符合条件的剧集','','lib:status:全部','查看全部'))
}
async function libLoadSeries(retryId){
 const section=$('.lib-tracking',main),profile=prefs.profileId
 const pending=retryId?[retryId]:prefs.following.filter(id=>byId[id]?.tv)
 if(!section)return
 const valid=()=>section.isConnected&&prefs.profileId===profile
 const failed=new Set()
 let changed=false,refilter=false
 async function worker(){
  while(pending.length&&valid()){
   const id=pending.shift(),before=byId[id]
   const item=$('[data-series-id="'+id+'"]',section)
   try{
    const media=await ensureDetails(id,!!retryId)
    if(!valid())return
    if(before===media&&seasonsFor(id).length)continue
    if(before!==media)changed=true
    const updated=libTrackingState(id)
    if(!updated)continue
    if(!!item!==libMatchesStatus(updated)){
     refilter=true
    }else if(item&&!updated.missing){
     const focused=item.contains(document.activeElement)
     item.outerHTML=libTrackingCard(updated)
     if(focused)place($('[data-series-id="'+id+'"] .tile',section))
    }
   }catch{
    failed.add(id)
   }
  }
 }
 await Promise.all(Array.from({length:Math.min(3,pending.length)},worker))
 if(!valid())return
 if(changed)persist()
 if(refilter)section.innerHTML=libTracking()
 for(const item of $$('.lib-show[data-series-id]',section)){
  if($('.lib-feature',item))continue
  const id=item.dataset.seriesId,status=$('.lib-show-tools>span',item)
  if(!retryId||retryId===id)status.innerHTML=failed.has(id)?act('lib:retrySeries:'+id,'rotate-cw','重试','lib-text'):'尚无分集信息'
 }
}

const libTracker=()=>svcConnected(svcTrackers).find(id=>svcTrackers[id]===svcState().library)
function libEnabledServers(){
 const state=svcState()
 return svcConnected(svcServers).filter(id=>state[id+'On']!==false&&state['device'+id]!==false)
}
function libServiceSignature(){
 const state=svcState()
 return JSON.stringify([libEnabledServers(),svcConnected(svcDebrid),svcConnected(svcTrackers),state.library,state.cloudLibrary,state.lists])
}
function library(){
 const servers=libEnabledServers(),source=libTracker()
 const available=[...libTabs,'云端',...(servers.length?['服务器']:[])]
 const tab=available.includes(view.tab)?view.tab:libTabs[0]
 let tools='',content=''
 if(tab===libTabs[0]){
  if(svcConnected(svcTrackers).length)tools=act('svc:pick:library','layers',source?svcTrackers[source]:'本机媒体库','minor')
  if(!source)tools+=act('lib:new','plus','新建片单','minor')+act('lib:manage','settings-2','管理片单','minor')
  if(source==='mdblist')tools+=act('svc:open:lists','list-checks','选择片单','minor')
  content=source?libRemote([source],'tracker'):libSaved()
 }else if(tab==='追剧'){
  tools=act('lib:members:follow','list-checks','管理追剧','minor')
  content='<section class="lib-tracking">'+libTracking()+'</section>'
 }else if(tab==='云端'){
  const providers=svcConnected(svcDebrid)
  tools=act('svc:open:debrid','settings-2','云账户','minor')
  if(!providers.length)content=libNoItems('尚未连接云账户','连接 Torbox 或 Premiumize 后，即可在这里浏览云端文件。','svc:open:debrid','连接账户','cloud')
  else if(!svcState().cloudLibrary)content=libNoItems('云媒体库已关闭','在已连接的服务中开启云媒体库后，即可查看文件。','svc:open:debrid','管理云媒体库','cloud')
  else content=libRemote(providers,'cloud')
 }else if(tab==='服务器'){
  tools=act('svc:open:servers','settings-2','管理服务器','minor')
  content=libRemote(servers,'server')
 }else{
  const seen=tab==='已看'
  if(libHistoryRows(seen).length)tools=act('lib:manageHistory',view.libManaging?'x':'list-checks',view.libManaging?'取消':'管理记录','minor')
  if(!seen)tools+=serviceHistoryButton()
  content=libHistory(seen)
 }
 const tabs=`<div class="lib-tabs filters" aria-label="媒体库视图">${available.map(name=>`<button data-act="lib:tab:${name}" aria-pressed="${name===tab}" title="${name===libTabs[0]?'已保存的片单':name}">${name==='云端'?icon('cloud'):name==='服务器'?icon('server'):''}${name}</button>`).join('')}</div>`
 return `<div class="lib-header"><h1>媒体库</h1>${tabs}<div class="lib-tools">${tools}</div></div>`+content
}
async function mountLibrary(){
 const header=$('.lib-header',main)
 if(!header)return
 const before=libServiceSignature()
 if(view.tab==='追剧')libLoadSeries()
 try{
  await loadServices()
  if(!header.isConnected)return
  if(before!==libServiceSignature()){redrawAt(document.activeElement);return}
  const section=$('.lib-remote',main)
  if(section)libBindRemote(section)
 }catch{
  if(header.isConnected)note('未能载入媒体库连接，请重试')
 }
}
function libFooter(cancel,left,ok,right,danger=false){
 return `<div class="lib-footer">${act(cancel,'',left,'minor')}${act(ok,'',right,danger?'minor lib-danger':'minor lib-primary')}</div>`
}
function libInput(value=''){
 return `<label class="lib-name"><span>片单名称</span><input id="libName" maxlength="24" value="${esc(value)}" placeholder="例如 周末影院" autocomplete="off"></label>
  <p class="lib-error" role="alert" hidden></p>`
}
function libBindInput(field,submit){
 field.onkeydown=e=>{
  if(e.isComposing)return
  if(e.key==='Enter'){e.preventDefault();submit()}
  else if(e.key==='ArrowDown'){
   e.preventDefault()
   aim(field.id==='libFind'?$('.lib-picker button:not([hidden])',overlay):$('.lib-footer .lib-primary',overlay))
  }
 }
}
function libNameValue(key){
 const input=$('#libName',overlay), error=$('.lib-error',overlay)
 const name=input.value.trim()
 if(name&&!libLists().some(list=>list.key!==key&&list.name.toLowerCase()===name.toLowerCase()))return name
 error.textContent=name?'片单名称已存在，请换一个名称。':'请填写片单名称。'
 error.hidden=false
 place(input)
 return ''
}
function libCreate(name,ids=[]){
 const list={key:'l'+Date.now().toString(36),name,ids}
 prefs.lists??=[]
 prefs.lists.unshift(list)
 return list
}
function libEditName(key){
 const editing=!!key
 const list=editing?libList(key):null
 const save='lib:saveName:'+(key||'')
 sheet(editing?'重命名片单':'新建片单',libInput(list?.name)+libFooter('close','取消',save,editing?'保存':'创建'),'lib-modal','#libName')
 const field=$('#libName',overlay)
 field.select()
 libBindInput(field,()=>handleLibrary(save,field))
}
function libManage(){
 const list=libList()
 const title=`<div class="lib-listInfo">${libPosterStack(list.ids)}<span><b>${esc(list.name)}</b><small>${list.ids.length} 部影片</small></span></div>`
 sheet('管理片单',title+row('lib:members:'+list.key,'list-checks','添加或移除影片')+
  (list.key==='likes'?'':row('lib:rename:'+list.key,'pencil-line','重命名片单')+
  row('lib:delete:'+list.key,'trash-2','删除片单')),'lib-modal')
}
function libCheck(action,value,label,checked,art='',info=''){
 return `<button class="lib-choice" role="checkbox" aria-checked="${checked}" data-act="lib:${action}" data-value="${esc(value)}">
  ${art}<span><b>${esc(label)}</b>${info?`<small>${esc(info)}</small>`:''}</span><span class="lib-box">${icon('check')}</span>
 </button>`
}
function libMembers(key){
 const following=key==='follow', list=following?null:libList(key)
 const current=following?(prefs.following||[]):list.ids
 const selected=new Set(current)
 const title=following?'管理追剧':'整理「'+list.name+'」'
 sheet(title,`<label class="lib-search">${icon('search')}<input id="libFind" type="search" maxlength="80" aria-label="筛选可选影片" placeholder="${following?'搜索剧集':'搜索片名'}" autocomplete="off"></label>
  <p class="hint" id="libMatch" aria-live="polite"></p><div class="lib-picker"></div>`+
  libFooter('close','取消','lib:saveMembers:'+key,'完成'),'side lib-modal lib-members','#libFind')
 modal.libSelection=selected
 const field=$('#libFind',overlay),picker=$('.lib-picker',overlay),status=$('#libMatch',overlay)
 const profile=prefs.profileId
 const knownIds=Object.keys(byId).reverse()
 let timer,request=0
 function render(q,remote=[]){
  const matches=knownIds.filter(id=>{
   const m=byId[id]
   return !m.serviceId&&(!following||m.tv)&&[m.name,m.en,m.year].some(v=>String(v||'').toLowerCase().includes(q))
  })
  const options=[...new Set([...(q?[]:selected),...remote,...matches.slice(0,80)])].filter(id=>byId[id]&&(!following||byId[id].tv))
  picker.innerHTML=options.map(id=>{
   const m=byId[id],info=[m.year,m.tv?'剧集':m.type==='local'?'本地文件':'电影'].filter(Boolean).join(' · ')
   return libCheck('selectMember',id,m.name,selected.has(id),img(m.poster),info)
  }).join('')
  picker.scrollTop=0
  status.textContent=options.length?'':q?'没有匹配的影片':'输入至少两个字符搜索片库'
 }
 function find(){
  clearTimeout(timer)
  const q=field.value.trim(), currentRequest=++request
  const valid=()=>field.isConnected&&currentRequest===request&&profile===prefs.profileId
  render(q.toLowerCase())
  if(q.length<2)return
  status.textContent='正在搜索片库…'
  timer=setTimeout(async()=>{
   if(!valid())return
   try{
    const {items,failed}=await rpc('catalog.search',{query:q})
    if(!valid())return
    render(q.toLowerCase(),register(items))
    if(failed.includes('series')||(!following&&failed.includes('movie')))status.textContent='部分结果暂时无法载入'
   }catch{if(valid())status.textContent='搜索失败，请检查网络后重试'}
  },320)
 }
 libBindInput(field,()=>$('.lib-picker button',overlay)?.click())
 field.oninput=e=>{if(!e.isComposing)find()}
 field.oncompositionend=find
 render('')
 libSelectionCount()
}
function libSelectionCount(){
 $('.lib-footer .lib-primary',overlay).textContent=`完成 · ${modal.libSelection.size} 部`
}
function listMenu(id){
 const m=byId[id]
 const lists=libLists().map(list=>libCheck('checkList',list.key,list.name,list.ids.includes(id),libPosterStack(list.ids),`${list.ids.length} 部`)).join('')
 sheet(libTracker()?'管理本机片单':'管理片单',`<div class="listTitle">${img(m.poster)}<div><h3>${esc(m.name)}</h3><p>${esc([m.year,m.tv?'剧集':'电影'].filter(Boolean).join(' · '))}</p></div></div>
  ${m.tv?libCheck('trackInMenu','follow','加入追剧',libFollowing(id),icon('monitor-play'),'在媒体库中接着看'):''}
  <div class="lib-picker">${lists}</div>
  ${act('lib:inlineNew','plus','新建片单','lib-text')}
  <div id="libInline" hidden>${libInput()}</div>`+
  libFooter('close','取消','lib:saveLists:'+id,'完成'),'lib-modal')
 libBindInput($('#libName',overlay),()=>handleLibrary('lib:saveLists:'+id))
}
function libMembership(ids,id,checked){
 const index=ids.indexOf(id)
 if(checked&&index<0)ids.unshift(id)
 else if(!checked&&index>=0)ids.splice(index,1)
}
function libSaveLists(id){
 const creating=!$('#libInline',overlay).hidden
 const name=creating?libNameValue():''
 if(creating&&!name)return
 for(const opt of $$('.lib-picker .lib-choice',overlay)){
  libMembership(libList(opt.dataset.value).ids,id,opt.getAttribute('aria-checked')==='true')
 }
 const track=$('[data-act="lib:trackInMenu"]',overlay)
 if(track)libMembership(prefs.following??=[],id,track.getAttribute('aria-checked')==='true')
 if(creating)libCreate(name,[id])
 libFinish('已保存')
}

function handleLibrary(action,el){
 if(!action.startsWith('lib:'))return false
 const [,op,x,y,z]=action.split(':')
 switch(op){
  case 'tab':go('library',{tab:x},el);aim($('[data-act="lib:tab:'+x+'"]',main));break
  case 'list':view.libList=x;view.libFilters={};view.libType='全部';redrawAt(el);aim($('[data-act="lib:list:'+x+'"]',main));break
  case 'type':view.libType=x;redrawAt(el);break
  case 'status':view.libStatus=x;redrawAt(el);break
  case 'sort':
   sheet('片单排序',libSortLabels.map((s,i)=>row('lib:order:'+i,'',s,i===(view.libOrder||0))).join(''),'small','.active')
   break
  case 'order':view.libOrder=+x;hideSheet();redrawAt(document.activeElement);break
  case 'filters':libFilters();break
  case 'filter':
   for(const btn of $$('button',el.parentNode))btn.setAttribute('aria-pressed',String(btn===el))
   libRefreshFilter()
   break
  case 'resetFilter':
   for(const btn of $$('.lib-options button',overlay))btn.setAttribute('aria-pressed',String(!btn.dataset.value))
   libRefreshFilter()
   break
  case 'applyFilter':view.libFilters=libReadFilter();hideSheet();redrawAt(document.activeElement);break
  case 'clearFilter':view.libFilters={};view.libType='全部';redrawAt(el,'lib:filters');break
  case 'new':libEditName();break
  case 'manage':libManage();break
  case 'rename':libEditName(x);break
  case 'saveName':{
   const name=libNameValue(x)
   if(!name)break
   if(x)libList(x).name=name
   else{
    view.libList=libCreate(name).key
    view.libFilters={}
    view.libType='全部'
   }
   libFinish(x?'已重命名':'已创建片单','lib:list:'+view.libList)
   aim($('[data-act="lib:list:'+view.libList+'"]',main))
   break
  }
  case 'delete':
   sheet('删除片单',`<p class="hint">删除「${esc(libList(x).name)}」后，其他片单和观看记录会保留。</p>`+
    libFooter('close','取消','lib:confirmDelete:'+x,'确认删除',true),'lib-modal')
   break
  case 'confirmDelete':
   prefs.lists=prefs.lists.filter(list=>list.key!==x)
   view.libList='likes'
   view.libFilters={}
   view.libType='全部'
   libFinish('已删除片单','lib:manage')
   break
  case 'members':libMembers(x);break
  case 'checkList':case 'trackInMenu':case 'selectMember':
   el.setAttribute('aria-checked',String(el.getAttribute('aria-checked')!=='true'))
   if(op==='selectMember'){
    const id=el.dataset.value
    if(el.getAttribute('aria-checked')==='true')modal.libSelection.add(id)
    else modal.libSelection.delete(id)
    libSelectionCount()
   }
   break
  case 'saveMembers':{
   const selected=[...modal.libSelection]
   const list=x==='follow'?(prefs.following??=[]):libList(x).ids
   const prior=new Set(list)
   const added=selected.filter(id=>!prior.has(id))
   list.splice(0,list.length,...added,...selected.filter(id=>prior.has(id)))
   view.libStatus='全部'
   view.libFilters={}
   view.libType='全部'
   libFinish(x==='follow'?'已更新追剧':'已更新片单')
   break
  }
  case 'inlineNew':{
   const field=$('#libInline',overlay)
   field.hidden=!field.hidden
   el.innerHTML=field.hidden?icon('plus')+'新建片单':icon('x')+'取消新建'
   if(!field.hidden){place($('#libName',overlay));field.scrollIntoView({block:'nearest'})}
   break
  }
  case 'saveLists':libSaveLists(x);break
  case 'follow':
   libMembership(prefs.following??=[],x,!libFollowing(x))
   libFinish(libFollowing(x)?'已加入追剧':'已取消追剧')
   break
  case 'manageHistory':
   view.libManaging=!view.libManaging
   view.libSelected=[]
   redrawAt(el)
   break
  case 'select':
   libMembership(view.libSelected,x,!view.libSelected.includes(x))
   redrawAt(el)
   break
  case 'all':{
   const ids=libHistoryRows(view.tab==='已看')
   view.libSelected=view.libSelected.length===ids.length?[]:ids
   redrawAt(el)
   break
  }
  case 'removeSelected':libRemoveConfirm(false);break
  case 'clearAll':libRemoveConfirm(true);break
  case 'confirmRemove':libRemoveHistory(x==='all');break
  case 'enableHistory':prefs.history=true;libFinish('已恢复记录播放进度');break
  case 'season':case 'before':case 'previous':libBatchWatch(op,x,+y,+z);break
  case 'watch':libFinish(toggleWatched(x,+y,+z)?'本集已看':'已改为未看');break
  case 'source':chooseSource(x,'play',+y,+z);break
  case 'episodes':selectSeason(x,+y);persist();go('detail',{id:x},el);break
  case 'play':runTitle(x,+y,+z,prefs.autoResume,view.tab==='观看历史'||!!active(x));break
  case 'retrySeries':el.disabled=true;libLoadSeries(x);break
  case 'remoteProvider':
   view.libProvider=x
   view.libType='全部'
   view.libTerm=''
   redrawAt(el)
   break
  case 'remoteList':view.libListNo=Number(x);redrawAt(el);break
  case 'remoteClear':view.libTerm='';view.libType='全部';redrawAt(el);break
  case 'remoteRefresh':el.closest('.lib-remote').refresh?.();break
  case 'remoteMore':el.closest('.lib-remote').refresh?.(true);break
  case 'remoteOpen':{
   const media=el.closest('.lib-remote').items[+x]
   if(media)servicePlay(media)
   break
  }
  default:return false
 }
 return true
}

// Account libraries stay in this view. Their results do not replace local lists.
function libRemote(providers,kind){
 const state=svcState()
 const cloud=kind==='cloud'
 if(cloud&&providers.length>1)providers=['all',...providers]
 const provider=providers.includes(view.libProvider)?view.libProvider:providers[0]
 const names={...svcTrackers,...svcDebrid,...svcServers,all:'全部账户'}
 const lists=provider==='mdblist'?state.lists||[]:[]
 const listNo=lists[view.libListNo]?view.libListNo:0
 if(provider==='mdblist'&&!lists.length)return libNoItems('尚未选择 MDBList 片单','选择要在媒体库显示的片单。','svc:open:lists','选择片单','list-checks')
 const categories=['全部']
 if(cloud){
  if(provider!=='premiumize')categories.push('BT','Usenet','Web')
  if(provider==='all')categories.push('文件')
 }else{
  if(kind!=='server'||state[provider+'Films']!==false)categories.push('电影')
  if(kind!=='server'||state[provider+'Shows']!==false)categories.push('剧集')
  if(categories.length===2)categories.shift()
 }
 const selected=categories.includes(view.libType)?view.libType:categories[0]
 const type=selected==='剧集'?'series':selected==='电影'?'movie':'all'
 const category=cloud&&selected!=='全部'?(selected==='文件'?'Premiumize':selected):''
 const chipsFor=(items,selectedId,command)=>`<div class="filters">${items.map(([id,name])=>
  act(command+':'+id,'',esc(name),'chip',name,`aria-pressed="${id===selectedId}"`)).join('')}</div>`
 const providerChips=providers.length>1?chipsFor(providers.map(p=>[p,names[p]]),provider,'lib:remoteProvider'):''
 if(kind==='server'&&selected==='全部'&&categories.length===1)return providerChips+libNoItems('没有启用的媒体库','在服务器设置中开启电影或剧集。','svc:open:servers','管理服务器','server')
 const searchLabel=kind==='cloud'?'搜索云端文件':kind==='server'?'搜索服务器':'搜索片单'
 return `<section class="lib-remote" data-provider="${provider}" data-type="${type}" data-list="${esc(lists[listNo]?.id??'')}" data-kind="${kind}" data-category="${category}">
  ${providerChips}
  ${lists.length?chipsFor(lists.map((l,i)=>[i,l.name]),listNo,'lib:remoteList'):''}
  <div class="lib-cloud-filters">
   ${cloud&&categories.length===1?`<h2>${esc(names[provider])}</h2>`:chips(categories,selected,'lib:type')}
   <div class="lib-tools"><label class="lib-search">${icon('search')}<input id="libCloudFind" type="search" maxlength="80" value="${esc(view.libTerm||'')}" placeholder="${searchLabel}" aria-label="${searchLabel}"></label>
    ${act('lib:remoteRefresh','rotate-cw','','tool','刷新')}</div>
  </div>
  <p class="lib-caption-note" role="status">正在载入…</p>
  <div class="lib-results"></div>
 </section>`
}
function libCloudCard(media,index){
 const kind=media.provider==='premiumize'?'Premiumize · 文件':[svcDebrid[media.provider],media.serviceType].filter(Boolean).join(' · ')
 const label=media.tv?'选择剧集':'播放'
 const size=Number(media.size)>0?(Number(media.size)/1073741824).toFixed(2)+' GB':''
 return `<button class="lib-cloud-row" data-act="lib:remoteOpen:${index}" title="${esc(media.name)}">
  ${media.poster?img(media.poster):icon('file-video')}<span class="lib-cloud-title"><b>${esc(media.name)}</b><small>${esc(media.year||'')}</small></span>
  <span class="lib-cloud-label">${esc(kind)}</span><span class="lib-cloud-size">${size}</span>
  <span class="lib-cloud-status">${label}${icon(media.tv?'chevron-right':'play')}</span>
 </button>`
}
function libServerCard(media,index){
 return `<button class="tile" data-act="lib:remoteOpen:${index}" aria-label="播放${esc(media.name)}">
  <span class="art">${img(media.poster||media.still||media.bg||'')}<span class="tileHover"><span>${icon('play')}</span></span></span>
  <span class="under"><b>${esc(media.name)}</b><span class="sub">${esc(media.year||'')}</span></span>
 </button>`
}
function libBindRemote(section){
 const {provider,type,list,kind,category}=section.dataset,profile=prefs.profileId
 const providers=provider==='all'?svcConnected(svcDebrid).filter(id=>!category||(category==='Premiumize')===(id==='premiumize')):[provider]
 const field=$('#libCloudFind',section),results=$('.lib-results',section),status=$('[role="status"]',section)
 let request=0,timer
 // Keep a separate cursor per account when displaying a combined cloud library.
 const pages=new Map()
 section.items=[]
 section.refresh=async(append=false)=>{
  clearTimeout(timer)
  const revision=++request
  const valid=()=>section.isConnected&&profile===prefs.profileId&&revision===request
  if(!valid())return
  const query=field.value.trim(), offset=append?section.items.length:0
  view.libTerm=field.value
  if(!append){section.items=[];results.replaceChildren();pages.clear()}
  $('.lib-more',results)?.remove()
  status.textContent='正在载入…'
  try{
   const pending=providers.filter(id=>!pages.get(id)?.done)
   const responses=await Promise.allSettled(pending.map(id=>rpc('svc.library',{
    provider:id,type,query,limit:48,offset:pages.get(id)?.next||0,...(list?{list}:{}),...(category&&id==='torbox'?{category}:{})
   })))
   if(!valid())return
   if(responses.every(r=>r.status==='rejected'))throw responses[0].reason
   const errors=[]
   responses.forEach((response,i)=>{
    const id=pending[i]
    if(response.status==='rejected'){errors.push(svcDebrid[id]);return}
    const page=response.value,next=(pages.get(id)?.next||0)+page.items.length
    const total=page.total??next
    pages.set(id,{next,total,done:!page.items.length||next>=total})
    section.items.push(...page.items)
   })
   const items=section.items
   const total=[...pages.values()].reduce((count,page)=>count+page.total,0)
   status.textContent=[items.length?`共 ${total} 项`:'',errors.length?errors.join('、')+' 暂时无法载入，请刷新重试':''].filter(Boolean).join(' · ')
   if(!items.length){
    results.innerHTML=query?libNoItems('没有匹配的结果','试试其他关键词。','lib:remoteClear','清除筛选','search'):
     libNoItems('没有可显示的项目','检查所选账户或媒体库。','lib:remoteRefresh','重新加载','cloud')
    return
   }
   if(kind==='tracker'){
    const ids=register(items)
    results.innerHTML=grid(ids)
   }else if(kind==='cloud')results.innerHTML=items.map(libCloudCard).join('')
   else{
    results.innerHTML=`<div class="grid">${items.map(libServerCard).join('')}</div>`
    loadServicePosters(results,items)
   }
   if([...pages.values()].some(page=>!page.done)){
    results.insertAdjacentHTML('beforeend',act('lib:remoteMore','chevron-down','加载更多','minor lib-more'))
   }
   if(append)aim($$('.tile,.lib-cloud-row',results)[offset])
  }catch{
   if(!valid())return
   status.textContent='无法载入媒体库，请检查连接或重新登录。'
   results.insertAdjacentHTML('beforeend',act(append?'lib:remoteMore':'lib:remoteRefresh','rotate-cw','重试','minor lib-more'))
  }
 }
 function searchNow(){
  clearTimeout(timer)
  request++
  timer=setTimeout(()=>section.refresh(),350)
 }
 field.oninput=e=>{if(!e.isComposing)searchNow()}
 field.oncompositionend=searchNow
 field.onkeydown=e=>{
  if(e.isComposing)return
  if(e.key==='Enter'){e.preventDefault();section.refresh()}
  if(e.key==='ArrowDown'){e.preventDefault();aim($('button',results))}
 }
 section.refresh()
}
