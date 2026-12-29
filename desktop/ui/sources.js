'use strict'

const srcNames={all:'全部片源',local:'本机下载',quark:'夸克网盘',aliyun:'阿里云盘',magnet:'免费磁力',extension:'扩展来源',share:'导入的分享'}
const srcIcons={all:'layers',local:'hard-drive',quark:'cloud',aliyun:'cloud',magnet:'magnet',extension:'puzzle',share:'folder-open'}
const srcOrders={smart:'推荐排序',quality:'清晰度优先',small:'体积从小到大',large:'体积从大到小'}
const srcCloud=p=>p==='quark'||p==='aliyun'
const srcDefault=()=>srcCloud(prefs.drive)?prefs.drive:'auto'
const srcOnly=()=>prefs.only&&srcCloud(prefs.drive)?prefs.drive:null
const srcScope=()=>srcSession?.showOthers?null:srcOnly()
const srcConnected=p=>p==='quark'?!!srcAccounts?.quark:p==='aliyun'&&!!srcAccounts?.aliyun&&!!srcAccounts?.aliTv
const srcTransfer=r=>srcCloud(r.provider)&&(r.requiresTransfer??!r.owned)
const srcAction=(id,label,ico='',type='',attrs='')=>act('src:'+id,ico,label,'src-action '+type,label,attrs)
const srcTool=(id,ico,label)=>act('src:'+id,ico,'','src-tool',label)
const srcMark=p=>`<span class="src-mark src-${p}">${icon(srcIcons[p])}</span>`
const srcChip=(label,style='')=>`<span class="src-tag ${style}">${esc(label)}</span>`

// Tickets and manually imported file names are scoped to the open picker.
let srcSession=null,srcPages=[],srcAccounts=null,srcAccountError='',srcStatusGeneration=0
const srcPage=()=>srcPages.at(-1)
const srcOpen=page=>srcPage()===page&&!!modal?.kind?.startsWith('src-')
function srcError(error,fallback){
 const text=String(error?.message||'').trim()
 return text&&text.length<=160&&!/(?:https?:|Traceback|[\\\/][^ ]+[\\\/]|cookie|token|password|authorization)/i.test(text)?text:fallback
}
function srcSize(bytes){
 const size=Number(bytes)
 if(!Number.isFinite(size)||size<=0)return '大小未知'
 if(size<1048576)return Math.max(1,Math.round(size/1024))+' KB'
 if(size<1073741824)return Math.round(size/1048576)+' MB'
 return Number((size/1073741824).toFixed(2))+' GB'
}
function srcPixels(label){
 const value=String(label||'')
 if(/8k|4320/i.test(value))return 4320
 if(/4k|2160|uhd/i.test(value))return 2160
 return Number(value.match(/1440|1080|720|576|480|360/)?.[0]||0)
}
function srcCurrent(){
 const {media,episode,season}=srcSession
 return playing?.m.id===media.id&&Number(playing.e)===episode&&(!media.tv||Number(playing.season??1)===season)
}
function srcPlaying(r){
 const current=srcCurrent()&&!playing.error&&!playing.ended&&playing.source
 return current&&current.provider===r.provider&&!!r.id&&r.id===current.id
}
function srcRemembered(r){
 return prefs.history!==false&&prefs.rememberSource!==false&&!!r.wasLastWatched
}
function srcEpisode(){
 const {media,season,episode}=srcSession
 return media.tv?fmtEp(episode,season):[media.year,media.genre].filter(Boolean).join(' · ')
}
function srcIndex(session,type,rows){
 if(!Array.isArray(rows))throw new Error('片源列表格式错误，请重新查找')
 for(const r of rows){
  if(!r||!r.ticket||!r.provider)continue
  if(type==='drive'&&(!srcCloud(r.provider)||(srcScope()&&r.provider!==srcScope())))continue
  if(type==='share'&&r.provider!=='quark')continue
  if(!['drive','share'].includes(type)&&type!==r.provider)continue
  session.entries.push({row:r,group:type==='share'?'share':r.provider})
 }
}
function srcGroups(){
 const s=srcSession
 const groups=srcScope()?[srcScope()]:srcDefault()==='aliyun'?['aliyun','quark']:['quark','aliyun']
 groups.push('magnet')
 if(s.mode!=='download')groups.push('extension')
 if(srcDefault()==='auto'){
  const pinned=s.entries.find(({row})=>srcPlaying(row))||s.entries.find(({row})=>srcRemembered(row))
  if(pinned&&groups.includes(pinned.group)){
   groups.splice(groups.indexOf(pinned.group),1)
   groups.unshift(pinned.group)
  }
 }
 if(srcScope()!=='aliyun'&&s.entries.some(x=>x.group==='share'))groups.unshift('share')
 if(s.entries.some(x=>x.group==='local'))groups.unshift('local')
 return groups
}
function srcVisible(p){
 const s=srcSession
 const words=s.query.toLowerCase().trim().split(/\s+/).filter(Boolean)
 const ids=[]
 s.entries.forEach(({row:r,group},index)=>{
  if(group!==p)return
  if(words.length){
   const text=[srcNames[r.provider],r.name,r.label,r.resolution,r.addonName,srcSize(r.size),r.owned?'网盘已有文件':''].join(' ').toLowerCase()
   if(!words.every(word=>text.includes(word)))return
  }
  ids.push(index)
 })
 const preferred=srcPixels(prefs.preferredQuality)
 const rank=r=>srcPlaying(r)?3:srcRemembered(r)?2:preferred&&preferred===srcPixels(r.resolution)?1:0
 return ids.sort((i,j)=>{
  const a=s.entries[i].row,b=s.entries[j].row
  if(s.sort==='quality')return srcPixels(b.resolution)-srcPixels(a.resolution)
  if(s.sort==='small'||s.sort==='large'){
   if(!a.size||!b.size)return Number(!!b.size)-Number(!!a.size)
   return (a.size-b.size)*(s.sort==='small'?1:-1)
  }
  return rank(b)-rank(a)
 })
}
function srcCancelSearch(){
 for(const method of ['drive.sources','drive.share','p2p.sources','svc.sources'])cancelRpc(method)
}
function srcStopAuth(page){
 if(!page||page.type!=='auth')return
 clearTimeout(page.poll)
 if(page.authorizing){
  page.authorizing=false
  cancelRpc('drive.aliStart');cancelRpc('drive.aliPoll')
  rpc('drive.aliCancel',{}).catch(()=>{})
 }
 if(page.login)cancelRpc('drive.login')
}
function onSourceClose(){
 if(!srcSession&&!srcPages.length)return
 srcStopAuth(srcPage())
 srcSession=null
 srcPages=[]
 srcCancelSearch()
}
function chooseSource(id,mode='play',ep=0,season=currentSeason(id),resume=true,auto=false){
 const media=byId[id]
 if(!media){note('影片信息已失效，请重新打开影片');return}
 onSourceClose()
 season=media.tv?Number(season??1):1
 const record=active(id)
 const sameSeason=record&&(!media.tv||Number(record[3]??1)===season)
 const here=playing?.m.id===id&&(!media.tv||Number(playing.season??1)===season)
 const episode=media.tv?Number(ep||(here?playing.e:0)||(sameSeason?record[1]:0)||episodeNumbers(id,season)[0]||1):1
 // A downloaded episode must be able to resume before any online index responds.
 if(mode==='play'&&(auto||playing?.m.id===id&&playing.source.provider==='local'&&
    (playing.e!==episode||playing.season!==season))){
  const copies=dlReady(id,episode,season)
  const last=prefs.rememberSource&&prefs.history&&prefs.positions[[id,season,episode].join(':')]?.download
  const sameShow=playing?.m.id===id&&playing.source.provider==='local'
  const copy=copies.find(r=>r.ticket===last)||(sameShow||prefs.autoSource?copies[0]:null)
  if(copy)return startPlayback({media,season,episode,source:copy,resume,external:prefs.player==='external'})
 }
 srcSession={media,season,episode,mode,resume,auto:mode==='play'&&!!auto,filter:'all',sort:'smart',query:'',
  progress:sameSeason&&Number(record[1])===episode?record[2]:0,showOthers:false,expanded:new Set(),entries:[],y:0,
  revision:0,pending:new Set(),errors:{}}
 srcPages=[{type:'picker'}]
 srcSearch(false)
}
function srcSearch(refresh,keepShares=false){
 const s=srcSession
 if(!s)return
 srcCancelSearch()
 const revision=++s.revision,provider=srcScope()||'all'
 const current=()=>s===srcSession&&s.revision===revision&&provider===(srcScope()||'all')
 const params={media:s.media,season:s.season,episode:s.episode,refresh}
 const jobs={
  drive:()=>rpc('drive.sources',{...params,provider}),
  magnet:()=>rpc('p2p.sources',params)
 }
 if(s.mode!=='download')jobs.extension=()=>window.extensionSources(s.media,s.season,s.episode,refresh)
 s.pending=new Set(Object.keys(jobs))
 s.pending.add('account')
 s.errors={};s.y=0
 s.entries=keepShares&&provider!=='aliyun'?s.entries.filter(x=>x.group==='share'):[]
 if(s.mode!=='download')srcIndex(s,'local',dlReady(s.media.id,s.episode,s.season))
 if(!srcGroups().includes(s.filter))s.filter='all'
 if(srcPage()?.type==='picker')srcPicker()
 function update(type){
  if(!current())return
  s.pending.delete(type)
  if(srcPage()?.type!=='picker'||!srcOpen(srcPage()))return
  srcResults()
  // Extensions require a manual pick. Only wait for a magnet if it may be resumed.
  const waitForMagnet=prefs.p2p&&prefs.history&&prefs.rememberSource&&s.pending.has('magnet')
  if(s.auto&&!s.pending.has('drive')&&!s.pending.has('account')&&!waitForMagnet)srcAutoPlay(s)
 }
 srcReadAccounts().finally(()=>update('account'))
 for(const [type,lookup] of Object.entries(jobs)){
  Promise.resolve().then(()=>current()?lookup():[]).then(rows=>{
   if(current())srcIndex(s,type,rows)
  }).catch(error=>{
   if(current())s.errors[type]=srcError(error,'暂时无法获取片源，请重试。')
  }).finally(()=>update(type))
 }
}
function srcAutoPlay(s){
 s.auto=false
 const ordered=srcGroups().flatMap(p=>srcVisible(p).map(i=>s.entries[i].row))
 const canPlay=r=>r.provider==='local'||(srcCloud(r.provider)?srcConnected(r.provider):r.provider==='magnet'?prefs.p2p:false)
 let found=ordered.find(r=>srcRemembered(r)&&canPlay(r))
 if(!found&&prefs.autoSource){
  const quality=srcPixels(prefs.preferredQuality)
  found=ordered.find(r=>canPlay(r)&&(r.provider==='local'||srcCloud(r.provider)&&(srcDefault()==='auto'||srcDefault()===r.provider))&&
    (!quality||srcPixels(r.resolution)===quality))
 }
 if(found)srcRequest(found,prefs.player==='external'?'external':'play')
}


function srcSide(){
 const s=srcSession,m=s.media
 const info=s.mode==='download'?'保存到本机':srcCurrent()?'保留当前进度':s.resume&&s.progress?`上次看到 ${Math.round(s.progress)}%`:'从头播放'
 return `<aside class="src-side">
  <div class="src-movie">${img(m.poster,m.name)}<div><h3>${esc(m.name)}</h3><small>${esc(srcEpisode())}</small><small>${info}</small></div></div>
  <nav class="src-nav" aria-label="片源筛选">${['all',...srcGroups()].map(p=>
   `<button data-act="src:filter:${p}" aria-pressed="${p===s.filter}">${srcMark(p)}<span>${srcNames[p]}</span>
    ${p===srcDefault()?'<span class="src-default" title="默认网盘" aria-label="默认网盘"></span>':''}
    <span class="src-total" data-src-total="${p}"></span></button>`).join('')}</nav>
  <div class="src-side-end">
   ${srcOnly()?srcAction('scope',s.showOthers?'仅看'+srcNames[srcOnly()]:'临时查看其他网盘',s.showOthers?'lock-keyhole':'plus','src-scope'):''}
   ${srcScope()!=='aliyun'?srcAction('import','粘贴夸克分享','folder-open','src-quiet'):''}
   ${srcAction('settings','片源与网盘设置','settings-2','src-quiet')}
  </div></aside>`
}
function srcPicker(){
 const s=srcSession
 if(!srcGroups().includes(s.filter))s.filter='all'
 const title=s.mode==='download'?'选择下载版本':srcCurrent()?'切换片源':'选择片源'
 const hint=s.mode==='download'?'选择版本后可指定本机存储位置。':'选择版本即可播放，更多操作可在版本详情中查看。'
 const content=`<div class="src-layout">${srcSide()}<section class="src-pane">
  <div class="src-toolbar">
   <label class="src-find">${icon('search')}<input type="search" maxlength="100" autocomplete="off" value="${esc(s.query)}" aria-label="在片源中搜索" placeholder="搜索文件名、画质或字幕">
   <button aria-label="清空筛选" class="src-tool" data-act="src:clear" ${s.query?'':'hidden'}>${icon('x')}</button></label>
   ${srcAction('sort',srcOrders[s.sort],'arrow-up-down','src-sort')}${srcTool('refresh','refresh-cw','重新查找片源')}
  </div>
  <div class="src-results" aria-label="版本列表"></div>
  <div class="src-foot">${icon(s.mode==='download'?'hard-drive':'info')}<span>${hint}</span></div>
 </section></div>`
 if(modal?.kind==='src-picker'){
  $('#sheetTitle',overlay).textContent=title
  $('.panelBody',overlay).innerHTML=content
 }else sheet(title,content,'src-picker','[aria-pressed=true]')
 const list=$('.src-results',overlay)
 list.onscroll=()=>{if(list.isConnected)s.y=list.scrollTop}
 list.onwheel=()=>{s.auto=false}
 srcResults()
 const input=$('.src-find input',overlay)
 input.onfocus=()=>{s.auto=false}
 input.oninput=()=>{s.query=input.value;s.y=0;srcResults()}
 input.onkeydown=e=>{
  if(e.key==='Tab'||e.isComposing)return
  if(e.key==='Escape'&&!input.value)return
  e.stopPropagation()
  if(e.key==='Escape'){e.preventDefault();input.value='';input.oninput()}
  if(e.key==='ArrowDown'||e.key==='Enter'){e.preventDefault();aim($('.src-select',overlay))}
 }
 const focus=srcPage().focus
 const target=focus&&$(`[data-act="${focus}"]`,overlay)
 if(focus==='search')place(input)
 else if(target)place(target)
 else if(document.body.classList.contains('byKey'))place($('.src-nav [aria-pressed=true]',overlay))
}
function srcConnectionLabel(p){
 if(!srcAccounts)return srcAccountError?'检查连接':'正在检查'
 if(srcConnected(p))return '已连接'
 return p==='aliyun'&&srcAccounts.aliyun?'授权原画':'连接网盘'
}
function srcVersion(i){
 const {row:r}=srcSession.entries[i],p=r.provider
 const now=srcPlaying(r),dl=srcSession.mode==='download'
 const badge=now?srcChip('正在播放','src-live'):srcRemembered(r)?srcChip('上次观看','src-live'):''
 const saved=p==='local'?srcChip('已下载','src-ok'):srcCloud(p)&&r.owned?srcChip('网盘已有','src-ok'):''
 const title=r.resolution||r.name||srcNames[p]
 const subtitle=[p==='magnet'&&Number.isFinite(r.seeders)?r.seeders+' 人做种':r.addonName,r.label,r.resolution?r.name:''].filter(Boolean).join(' · ')
 const size=srcSize(r.size)
 const locked=srcCloud(p)&&!srcConnected(p)
 const action=locked?'lock-keyhole':dl?'download':now?'check':'play'
 const intent=dl?'下载':now?'返回播放':srcCurrent()?'切换到':'播放'
 const label=`${srcNames[p]} ${title} ${size}`
 return `<div class="src-version ${now||srcRemembered(r)?'src-highlight':''}">
 <button class="src-select" data-act="src:pick:${i}" title="${esc(r.name||title)}" aria-label="${esc((locked?'连接后':'')+intent+' '+label)}">
 <span class="src-description"><span><strong>${esc(title)}</strong>${badge}${saved}</span>
 ${subtitle?`<small>${esc(subtitle)}</small>`:''}</span>
 <span class="src-size">${size}</span><span class="src-play">${icon(action)}</span></button>
 ${srcTool('detail:'+i,'ellipsis','版本详情 · '+label)}</div>`
}
function srcListGroup(group,ids){
 const s=srcSession,provider=group==='share'?'quark':group
 const key=srcCloud(group)?'drive':group
 const loading=s.pending.has(key),error=s.errors[key]
 const connected=srcConnected(provider)
 let action=''
 if(srcCloud(provider))action=srcAction('account:'+provider,srcConnectionLabel(provider),connected?'circle-check':'lock-keyhole','src-state '+(connected?'src-positive':''))
 if(group==='magnet')action=srcAction('p2p',prefs.p2p?'P2P 已启用':'使用前确认','chevron-right','src-state')
 if(group==='extension')action=srcAction('extensions','管理扩展','chevron-right','src-state')
 const expanded=s.expanded.has(group)
 const limited=(srcCloud(provider)||group==='extension')&&ids.length>5
 const header=`<div class="src-group-head">${srcMark(group)}<h3>${srcNames[group]}</h3>
  <span>${loading?'正在查找…':ids.length+' 个版本'}</span>${action}</div>`
 let hint=''
 if(error)hint=`<div class="src-retry" role="status"><span>${esc(error)}</span>${srcAction('refresh','重试','refresh-cw')}</div>`
 else if(!loading&&!ids.length){
  const msg=s.query?'没有匹配的版本':group==='extension'?'未找到已启用的扩展片源。':'暂未找到可用版本。'
  hint=`<div class="src-retry"><span>${msg}</span>${s.query?srcAction('clear','清空筛选','x'):srcAction('refresh','重试','refresh-cw')}</div>`
 }else if(ids.length){
  if(provider==='magnet'&&!prefs.p2p)hint='<p class="src-explain">使用前会请你确认启用 P2P。浏览列表不会连接其他节点。</p>'
  if(group==='share')hint='<p class="src-explain">请核对文件名和季集。选中的文件将用于当前影片。</p>'
  else if(srcCloud(provider)&&!connected)hint=`<p class="src-explain">连接${srcNames[provider]}后即可${s.mode==='download'?'下载':'播放'}。</p>`
 }
 return `<section class="src-group">${header}${hint}${(limited&&!expanded?ids.slice(0,5):ids).map(srcVersion).join('')}
 ${limited?srcAction('more:'+group,expanded?'收起多余版本':`展开其余 ${ids.length-5} 个版本`,expanded?'chevron-up':'chevron-down','src-more',`aria-expanded="${expanded}"`):''}</section>`
}
function srcResults(focus=''){
 const s=srcSession,list=$('.src-results',overlay)
 if(!s||!list)return
 const oldFocus=focus||(list.contains(document.activeElement)?document.activeElement.dataset.act:'')
 const groups=srcGroups()
 const data=groups.map(p=>[p,srcVisible(p)])
 for(const total of $$('[data-src-total]',overlay)){
  const p=total.dataset.srcTotal
  const count=data.reduce((n,[key,rows])=>n+(p==='all'||p===key?rows.length:0),0)
  const waiting=p==='all'?Array.from(s.pending).some(k=>k!=='account'):s.pending.has(srcCloud(p)?'drive':p)
  total.textContent=waiting&&!count?'…':String(count)
 }
 const visible=data.filter(([p])=>s.filter==='all'||s.filter===p)
 const hasContent=visible.some(([,ids])=>ids.length)
 list.innerHTML=visible.filter(([p,rows])=>{
  if(s.filter!=='all'||rows.length||s.pending.has(p)||s.errors[p])return true
  if(srcCloud(p))return !!(srcScope()||s.pending.has('drive')||s.errors.drive||!hasContent||!srcConnected(p))
  return !hasContent&&p!=='local'&&p!=='share'
 }).map(([p,rows])=>srcListGroup(p,rows)).join('')
 list.scrollTop=s.y
 $('.src-find [data-act="src:clear"]',overlay).hidden=!s.query
 if(oldFocus){
  const target=$(`[data-act="${oldFocus}"]`,overlay)||$('.src-nav [aria-pressed=true]',overlay)
  if(target)focus?aim(target):place(target)
 }
}


function srcSetting(id,ico,name,hint,value,disabled=false){
 const toggle=typeof value==='boolean'
 return `<button class="setting" data-act="src:${id}" ${toggle?`role="switch" aria-checked="${value}"`:''} ${disabled?'disabled':''}>
  ${icon(ico)}<span class="settingMain"><b>${name}</b><small>${hint}</small></span>
  ${toggle?'<span class="toggle"><i></i></span>':`<span class="value">${value}${icon('chevron-right')}</span>`}
 </button>`
}
function driveSettings(){
 const auto=srcDefault()==='auto'
 return `<div class="src-settings" data-src-drives><h2>网盘连接</h2><div class="settingBox">
 ${['aliyun','quark'].map(p=>{
  const ready=srcConnected(p)
  const hint=ready?'管理授权或断开此设备的连接':p==='quark'?'登录后可转存、播放和下载':
   srcAccounts?.aliyun?'账号已登录，原画播放还需授权':'登录账号后，再授权原画播放'
  const value=ready?'<span class="src-positive">已连接</span>':srcConnectionLabel(p)
  return srcSetting('account:'+p,'cloud',srcNames[p],hint,value)
 }).join('')}</div>
 ${srcAccountError?`<div class="src-retry" role="status"><span>${esc(srcAccountError)}</span>${srcAction('status','重试','refresh-cw')}</div>`:''}
 <h2>片源偏好</h2><div class="settingBox">
 ${srcSetting('default','layers','默认网盘','自动时沿用观看记录和推荐排序。指定网盘后优先显示该盘的版本。',srcNames[srcDefault()]||'自动')}
 ${srcSetting('only','list-filter','只显示默认网盘',auto?'请先指定默认网盘。':'选源、续播和下一集只搜索此网盘。保留其他网盘的授权、历史和下载。',!!srcOnly(),auto)}
 ${srcSetting('p2p','magnet','免费磁力播放','启用 P2P 后，播放和下载会连接其他节点并使用上传带宽。',!!prefs.p2p)}
 </div><p class="hint">网盘偏好不影响本机文件、磁力和扩展来源。临时查看其他网盘仅对当前选源生效。</p></div>`
}
function srcSyncSettings(){
 for(const block of $$('[data-src-drives]')){
  const focused=block.contains(document.activeElement)?document.activeElement.dataset.act:''
  const prior=block.contains(previousFocus)?previousFocus.dataset.act:''
  const root=block.parentElement
  block.outerHTML=driveSettings()
  if(focused)place($(`[data-act="${focused}"]`,root))
  if(prior)previousFocus=$(`[data-act="${prior}"]`,root)
 }
 for(const button of $$('[data-act="src:p2p"][role="switch"]'))button.setAttribute('aria-checked',String(!!prefs.p2p))
}
async function srcReadAccounts(){
 const generation=++srcStatusGeneration
 try{
  const status=await rpc('drive.status',{})
  if(generation!==srcStatusGeneration)return
  srcAccounts=status
  srcAccountError=''
 }catch(error){
  if(generation!==srcStatusGeneration)return
  srcAccounts=null
  srcAccountError=srcError(error,'暂时无法检查网盘连接状态。')
 }
 srcSyncSettings()
}
function mountDrives(){
 return srcReadAccounts()
}
async function srcSave(values){
 const target=prefs
 const old=Object.fromEntries(Object.keys(values).map(k=>[k,target[k]]))
 Object.assign(target,values)
 try{if(await persist()===false)throw new Error('设置保存失败，请重试。')}
 catch(error){
  Object.assign(target,old)
  note(srcError(error,'设置保存失败，请重试。'))
  srcSyncSettings()
  return false
 }
 if(target!==prefs)return false
 srcSyncSettings()
 return true
}
async function srcSetDrive(drive,only){
 const s=srcSession,page=srcPage()
 if(s){
  s.auto=false;s.revision++
  s.showOthers=false;s.filter='all';s.expanded.clear()
  s.entries=s.entries.filter(({row})=>!srcCloud(row.provider))
  s.pending=new Set(['drive']);s.errors={}
  srcCancelSearch()
 }
 const saved=await srcSave({drive,only:srcCloud(drive)&&!!only})
 if(s&&srcSession===s)srcSearch(false)
 if(page&&srcOpen(page)&&saved){
  if(page.type==='default')srcPop()
  else if(page.type==='account')srcRender()
 }
}
function srcPush(type,options={}){
 srcPages.push({type,...options})
 srcRender()
}
function srcPop(){
 if(srcPage()?.type==='import')cancelRpc('drive.share')
 srcStopAuth(srcPage())
 srcPages.pop()
 if(srcPages.length)srcRender()
 else hideSheet()
}
function openDrive(provider){
 if(!srcCloud(provider))return
 onSourceClose()
 srcAccounts=null
 srcBeginAccount(provider)
}
async function srcBeginAccount(p,after=null){
 if(!srcCloud(p))return
 if(!srcAccounts){
  srcPush('checking',{p})
  const page=srcPage()
  await srcReadAccounts()
  if(!srcOpen(page))return
  srcPages.pop()
  if(after&&srcConnected(p)){srcRequest(after.row,after.operation);return}
 }
 if(srcAccounts&&(srcConnected(p)||srcAccounts[p]&&!after))srcPush('account',{p})
 else srcPush('auth',{p,after})
}
function srcAccount(page){
 const p=page.p,label=srcNames[p],ready=srcConnected(p)
 return `<div class="src-account">${srcMark(p)}<div><h3>${label}</h3><small class="src-positive">${icon('circle-check')} ${ready?'已连接':'账号已登录'}</small></div></div>
 <p class="hint">${ready?'本设备已获得播放授权。':'原画播放还需要阿里 TV 授权。'}</p>
 ${row('src:make-default:'+p,'layers',p===srcDefault()?'已设为默认网盘':'设为默认网盘',p===srcDefault())}
 ${row('src:reauth:'+p,'refresh-cw',ready?'重新登录':'授权原画播放')}
 ${row('src:disconnect:'+p,'unlink','断开连接')}
 ${srcPageError(page)}`
}
function srcPageError(page){
 return page.error?`<p class="src-error" role="alert">${esc(page.error)}</p>`:''
}
function srcAuth(page){
 const {p,after}=page,ali=p==='aliyun'
 const step2=ali&&srcAccounts?.aliyun&&!page.relogin
 const heading=step2?'授权原画播放':'登录'+srcNames[p]
 const step=ali?`第 ${step2?2:1} 步，共 2 步`:'夸克网盘网页授权'
 const resume=after?`<p class="src-resume">授权后继续${after.operation==='download'?'下载':'选择播放版本'}。</p>`:''
 const detail=step2?`<div class="src-warning">${icon('shield-check')}<p>原画播放通过第三方 api.extscreen.com 申请二维码。扫码后该服务会收到授权码，续期时会收到刷新令牌，可获取账号基本信息及读取全部文件。断开阿里云盘连接将停止本机续期。</p></div>`:
  `<p>将在独立窗口打开${srcNames[p]}官方登录页。请在该窗口中完成登录。</p>`
 const qr=page.qr?`<div class="src-qr"><img src="${esc(page.qr)}" alt="阿里云盘原画播放授权二维码"></div>
  <p class="src-qr-status" role="status">${esc(page.status)}</p>`:''
 const action=page.busy?(step2?'正在申请二维码…':'等待登录完成…'):
  step2?(page.error?'同意并重试':'同意并申请二维码'):(page.error?'重新登录':'打开登录页')
 return `<div class="src-auth">
  <div class="src-steps">${step}</div><h3>${heading}</h3>
  ${qr||detail}
 </div>${resume}${srcPageError(page)}
 <div class="src-actions">
 ${!page.qr?srcAction(step2?'approve-original':'approve',action,step2?'qr-code':'square-arrow-out-up-right','src-primary',page.busy?'disabled':''):''}
 ${srcAction('back','取消')}</div>`
}


function srcLoginDone(page,status){
 if(!srcOpen(page))return
 srcStatusGeneration++
 srcAccounts=status;srcAccountError=''
 srcSyncSettings()
 page.login=false;page.busy=false;page.authorizing=false;page.relogin=false
 if(!srcConnected(page.p)){
  if(page.p!=='aliyun'||!status?.aliyun)page.error='未完成登录，请重试。'
  srcRender()
  return
 }
 note(srcNames[page.p]+'已连接')
 if(page.after){
  srcPages.pop()
  srcRequest(page.after.row,page.after.operation)
 }else{
  srcPop()
  if(srcSession)srcSearch(false,true)
 }
}
async function srcPoll(page){
 if(!srcOpen(page)||!page.authorizing)return
 try{
  if(Date.now()>=page.deadline)throw new Error('二维码已失效，请重新申请。')
  const result=await rpc('drive.aliPoll',{scope:'original'})
  if(!srcOpen(page)||!page.authorizing)return
  if(result.status==='success'){srcLoginDone(page,result);return}
  if(result.status==='expired'||result.status==='cancelled'){
   throw new Error(result.status==='expired'?'二维码已失效，请重新申请。':'授权已取消。')
  }
  page.status=result.status==='scanned'?'已扫码，请在手机上确认授权。':'请使用同一账号的阿里云盘 App 扫码。'
  const label=$('.src-qr-status',overlay)
  if(label)label.textContent=page.status
  page.poll=setTimeout(()=>srcPoll(page),2000)
 }catch(error){
  if(!srcOpen(page))return
  srcStopAuth(page)
  page.qr='';page.error=srcError(error,'无法完成原画授权，请重试。')
  srcRender()
 }
}
async function srcAuthorize(page,consent){
 if(page.busy||page.authorizing)return
 const second=page.p==='aliyun'&&!!srcAccounts?.aliyun&&!page.relogin
 if(second!==consent){srcRender();return}
 page.busy=true;page.error=''
 srcRender()
 try{
  if(!second){
   page.login=true
   const status=await rpc('drive.login',{provider:page.p})
   if(srcOpen(page))srcLoginDone(page,status)
   return
  }
  page.authorizing=true
  const result=await rpc('drive.aliStart',{scope:'original',consent:true})
  if(!srcOpen(page))return
  if(!String(result.qr).startsWith('data:image/png;base64,'))throw new Error('授权二维码不可用，请重试。')
  page.qr=result.qr
  page.deadline=Date.now()+Number(result.expiry)*1000
  page.status='请使用同一账号的阿里云盘 App 扫码。'
  page.busy=false
  srcRender()
  page.poll=setTimeout(()=>srcPoll(page),2000)
 }catch(error){
  if(!srcOpen(page))return
  srcStopAuth(page)
  page.busy=false;page.login=false
  page.error=srcError(error,second?'暂时无法申请二维码，请重试。':'登录未完成，请重试。')
  srcRender()
 }
}
async function srcLogout(page){
 if(page.busy)return
 page.busy=true
 try{
  await rpc('drive.logout',{provider:page.p})
  await srcReadAccounts()
  if(!srcOpen(page))return
  srcPages.pop()
  srcPop()
  if(srcSession)srcSearch(false)
  note('已断开'+srcNames[page.p]+'连接')
 }catch(error){
  if(!srcOpen(page))return
  page.busy=false;page.error=srcError(error,'暂时无法断开连接，请重试。')
  srcRender()
 }
}


function srcParseShare(text,password){
 const link=text.match(/https?:[^\s，。；）]+/i)?.[0]?.replace(/[),;]+$/,'')
 let url
 try{url=new URL(link)}catch{return null}
 if(url.origin!=='https://pan.quark.cn'||url.username||url.password||!new RegExp('^/s/[a-zA-Z0-9_-]{1,128}/?$').test(url.pathname))return null
 const code=password.trim()||url.searchParams.get('pwd')||url.searchParams.get('passcode')||
   text.match(/(?:提取码|密码|访问码)\s*[:：=]?\s*([A-Za-z0-9]{4,8})(?![A-Za-z0-9])/)?.[1]||''
 return {url:url.origin+url.pathname,password:code}
}
function srcImportForm(){
 return `<p class="hint">导入夸克网盘分享，手动选择《${esc(srcSession.media.name)}》${srcSession.media.tv?' '+srcEpisode():''} 对应的文件。</p>
 <label class="src-input">夸克分享链接<input id="srcLink" autocomplete="off" spellcheck="false" maxlength="4096" placeholder="https://pan.quark.cn/s/…"></label>
 <label class="src-input">提取码（可选）<input id="srcPassword" type="password" maxlength="32" autocomplete="off" placeholder="可自动识别链接中包含的提取码"></label>
 <p class="src-error" role="alert" hidden></p>
 <div class="src-actions">${srcAction('parse','查看文件','folder-open','src-primary')}${srcAction('back','取消')}</div>`
}
async function srcImport(page){
 const s=srcSession
 if(!s||page.busy||srcScope()==='aliyun')return
 const input=$('#srcLink',overlay),password=$('#srcPassword',overlay)
 const button=$('[data-act="src:parse"]',overlay),message=$('.src-error',overlay)
 const params=srcParseShare(input.value,password.value)
 if(!params){
  message.hidden=false;message.textContent='请粘贴有效的夸克网盘 HTTPS 分享链接。'
  place(input);return
 }
 message.hidden=true
 input.disabled=password.disabled=button.disabled=page.busy=true
 button.textContent='正在读取文件…'
 try{
  const rows=await rpc('drive.share',{...params,media:s.media,season:s.season,episode:s.episode})
  if(s!==srcSession||!srcOpen(page)||srcScope()==='aliyun')return
  if(!Array.isArray(rows)||!rows.some(r=>r.provider==='quark'&&r.ticket))throw new Error('分享中未找到视频文件，请检查链接和提取码。')
  s.entries=s.entries.filter(x=>x.group!=='share')
  srcIndex(s,'share',rows)
  s.filter='share';s.y=0;s.query=''
  srcPop()
 }catch(error){
  if(!srcOpen(page))return
  message.hidden=false;message.textContent=srcError(error,'读取失败，请检查分享链接和提取码。')
  input.disabled=password.disabled=button.disabled=page.busy=false
  button.textContent='重试'
  place(input)
 }
}
function srcDetails(r){
 const s=srcSession,p=r.provider,m=s.media,dl=s.mode==='download'
 const facts=[
  ['来源',r.addonName||r.providerName||srcNames[p]],['文件大小',srcSize(r.size)],
  ['画质',r.resolution],['版本信息',r.label]
 ]
 if(srcCloud(p))facts.push(['网盘状态',srcConnected(p)?'已连接':'未连接'],['播放方式',srcTransfer(r)?'需要转存到个人网盘':'网盘已有文件'])
 if(p==='magnet'&&Number.isFinite(r.seeders))facts.push(['做种人数',r.seeders+' 人'])
 return `<div class="src-detail-title">${img(m.poster,m.name)}<div><h3>${esc(m.name)}</h3><p>${esc(srcEpisode())}</p>
 <span>${r.resolution?srcChip(r.resolution):''}${srcRemembered(r)?srcChip('上次观看','src-live'):''}</span></div></div>
 ${r.name?`<div class="src-file">${icon('file-video')}<span>${esc(r.name)}</span></div>`:''}
 <dl class="src-facts">${facts.filter(([,v])=>v).map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
 ${srcCloud(p)&&!srcConnected(p)?`<p class="hint">连接${srcNames[p]}后可继续操作。</p>`:''}
 <div class="src-actions">
 ${srcAction(dl?'perform:download':'perform:play',dl?'下载到本机':srcCurrent()?'切换到此版本':'内置播放',dl?'download':'play','src-primary')}
 ${!dl&&(srcCloud(p)||p==='magnet')?srcAction('perform:download','下载','download'):''}
 ${!dl&&pvCanExternal(r)?srcAction('perform:external','外部播放器','square-arrow-out-up-right'):''}
 </div>`
}
function srcRequest(r,operation){
 const s=srcSession
 if(!s||!s.entries.some(x=>x.row===r))return
 const p=r.provider
 if(srcCloud(p)&&srcScope()&&p!==srcScope())return
 if(srcCloud(p)&&!srcConnected(p)){srcBeginAccount(p,{row:r,operation});return}
 if(p==='magnet'&&!prefs.p2p){srcPush('p2p',{after:{row:r,operation}});return}
 if(operation==='download'){
  if(!srcCloud(p)&&p!=='magnet'){note('该来源不支持下载到本机');return}
  // Download confirmation includes any transfer that the selected file needs.
  enlist(s.media.id,s.episode,r,s.season)
  return
 }
 const external=operation==='external'&&pvCanExternal(r)
 if(srcTransfer(r)||external)srcPush('confirm',{row:r,external})
 else srcLaunch(r,false)
}
function srcConfirm(page){
 const r=page.row,transfer=srcTransfer(r)
 const transferText=transfer?`将所选文件保存到你的${srcNames[r.provider]}，占用网盘空间。`:''
 const externalText=page.external?(r.provider==='local'?'将使用系统默认播放器打开该本机文件。':
  '播放地址仅交给本机 mpv，用于读取并播放所选视频。请确保信任本机安装的 mpv。外部播放的进度和字幕设置可能无法同步。'):''
 const action=transfer?(page.external?'转存并在外部播放':'转存并播放'):'打开外部播放器'
 return `<div class="src-file">${icon('file-video')}<span>${esc(r.name||srcSession.media.name)} · ${srcSize(r.size)}</span></div>
 <p class="hint">${transferText}${externalText}请只播放有权使用的内容。</p>
 <div class="src-actions">${srcAction('confirm',action,page.external?'square-arrow-out-up-right':'play','src-primary')}${srcAction('back','取消')}</div>
 ${page.external?row('src:perform:play','monitor-play','改用内置播放器'):''}`
}
function srcLaunch(r,external){
 const s=srcSession
 if(!s||s.starting)return
 if(srcCloud(r.provider)&&srcScope()&&r.provider!==srcScope())return
 s.starting=true
 const source=srcTransfer(r)?{...r,transferConfirmed:true}:r
 startPlayback({media:s.media,season:s.season,episode:s.episode,source,resume:s.resume,external})
}
async function srcToggleP2P(page){
 if(page.busy)return
 page.busy=true
 const enabled=!prefs.p2p
 const saved=await srcSave({p2p:enabled})
 if(!srcOpen(page))return
 page.busy=false
 if(!saved)return
 if(page.after&&enabled){
  srcPages.pop()
  srcRequest(page.after.row,page.after.operation)
 }else srcPop()
}
function srcRender(){
 const page=srcPage()
 if(!page){hideSheet();return}
 if(page.type==='picker'){srcPicker();return}
 let title='',body='',focus=page.focus?'[data-act="'+page.focus+'"]':'',kind='src-dialog'
 switch(page.type){
  case 'sort':
   title='版本排序'
   body=Object.entries(srcOrders).map(([k,v])=>row('src:order:'+k,'',v,srcSession.sort===k)).join('')
   focus='.active';break
  case 'detail':
   title='版本详情';body=srcDetails(page.row);break
  case 'settings':
   title='片源与网盘';body=driveSettings();kind+=' src-wide';break
  case 'default':
   title='默认网盘'
   body=['auto','aliyun','quark'].map(p=>row('src:set:'+p,p==='auto'?'layers':'cloud',srcNames[p]||'自动',srcDefault()===p)).join('')
   focus='.active';break
  case 'account':
   title='管理网盘';body=srcAccount(page);break
  case 'checking':
   title=srcNames[page.p];body='<p class="hint" role="status">正在检查网盘连接…</p>';break
  case 'auth':
   title='连接'+srcNames[page.p];body=srcAuth(page)
   if(page.busy||page.qr)focus='[data-act="src:back"]'
   break
  case 'import':
   title='粘贴夸克分享';body=srcImportForm();focus='#srcLink';break
  case 'disconnect':
   title='断开'+srcNames[page.p]+'连接？'
   body=`<p class="hint">断开后需要重新授权才能播放该网盘片源。已下载的本机文件和观看记录会保留。</p>${srcPageError(page)}
   <div class="src-actions">${srcAction('back','取消')}${srcAction('disconnect-confirm','断开连接','unlink','src-primary')}</div>`;break
  case 'p2p':
   title=prefs.p2p?'关闭磁力播放？':'启用磁力播放？'
   body=`<div class="src-info">${icon('magnet')}<p>${prefs.p2p?'关闭后会停止当前磁力播放和下载。已保存的本机视频仍可播放。':'P2P 会连接其他节点，使用本机的上传、下载带宽和缓存。其他节点可能看到你的公网 IP，也可能收到本机上传的文件片段。请仅处理有权使用的内容。'}</p></div>
   <div class="src-actions">${srcAction('p2p-confirm',prefs.p2p?'关闭 P2P':page.after?'同意启用并继续':'同意并启用','check','src-primary')}${srcAction('back','取消')}</div>`;break
  case 'confirm':
   title=srcTransfer(page.row)?'转存到个人网盘？':'使用外部播放器？';body=srcConfirm(page);break
 }
 sheet(title,body,kind,focus)
 if(srcPages.length>1)$('.panelHead',overlay).insertAdjacentHTML('afterbegin',srcTool('back','arrow-left','返回上一级'))
}


function handleSources(action,el){
 if(!action.startsWith('src:'))return false
 const [,op,arg]=action.split(':')
 if(!modal?.kind?.startsWith('src-')||(el&&!overlay.contains(el)))onSourceClose()
 const s=srcSession,page=srcPage()
 if(page){
  page.focus=action
  if(page.type==='picker'){
   s.auto=false
   s.y=$('.src-results',overlay)?.scrollTop||0
  }
 }
 switch(op){
  case 'back':srcPop();break
  case 'filter':s.filter=arg;s.y=0;srcPicker();break
  case 'scope':
   s.showOthers=!s.showOthers;s.filter='all';s.expanded.clear()
   srcSearch(false);break
  case 'clear':s.query='';s.y=0;page.focus='search';srcPicker();break
  case 'refresh':srcSearch(true,true);break
  case 'more':
   if(s.expanded.has(arg))s.expanded.delete(arg);else s.expanded.add(arg)
   srcResults(action);break
  case 'sort':srcPush('sort');break
  case 'order':s.sort=arg;s.y=0;srcPop();break
  case 'detail':srcPush('detail',{row:s.entries[+arg].row});break
  case 'pick':{
   const r=s.entries[+arg]?.row
   if(!r)break
   if(srcPlaying(r)&&s.mode!=='download'){hideSheet();break}
   srcRequest(r,s.mode==='download'?'download':prefs.player==='external'?'external':'play')
   break
  }
  case 'perform':srcRequest(page.row,arg);break
  case 'confirm':srcLaunch(page.row,page.external);break
  case 'settings':srcPush('settings');break
  case 'extensions':
   hideSheet()
   handleServices('svc:open:extensions',document.activeElement)
   break
  case 'default':srcPush('default');break
  case 'set':srcSetDrive(arg,prefs.only);break
  case 'make-default':srcSetDrive(arg,prefs.only);break
  case 'only':if(srcCloud(prefs.drive))srcSetDrive(prefs.drive,!prefs.only);break
  case 'status':srcReadAccounts();break
  case 'account':srcBeginAccount(arg);break
  case 'reauth':srcPush('auth',{p:arg,relogin:srcConnected(arg)});break
  case 'approve':case 'approve-original':srcAuthorize(page,op==='approve-original');break
  case 'disconnect':srcPush('disconnect',{p:arg});break
  case 'disconnect-confirm':srcLogout(page);break
  case 'import':if(s&&srcScope()!=='aliyun')srcPush('import');break
  case 'parse':srcImport(page);break
  case 'p2p':srcPush('p2p');break
  case 'p2p-confirm':srcToggleP2P(page);break
  default:return false
 }
 return true
}
overlay.addEventListener('keydown',event=>{
 if(!modal?.kind?.startsWith('src-')||event.isComposing)return
 if(srcPage()?.type==='picker')srcSession.auto=false
 if(srcPage()?.type==='import'&&event.target.matches('input')){
  if(event.key==='Enter'){event.preventDefault();event.stopPropagation();srcImport(srcPage())}
  if(event.key!=='Escape')return
 }
 if(srcPages.length>1&&(event.key==='Escape'||event.key==='Backspace'||event.altKey&&event.key==='ArrowLeft')){
  event.preventDefault();event.stopPropagation();srcPop()
 }
})

