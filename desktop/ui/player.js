// Qt owns the video surface. Keep the transport and the native player in the same session.
const pvSpeeds=[.25,.5,.75,1,1.25,1.5,1.75,2]
const pvSteps=[5,10,15,30,60]
const pvAspects=[
 ['fit','原始比例','完整显示画面，保留黑边'],
 ['zoom','铺满屏幕','保持比例，裁去超出窗口的部分'],
 ['16:9','16 ∶ 9','宽屏'],['4:3','4 ∶ 3','标准屏'],['21:9','21 ∶ 9','电影宽银幕']
]
const pvStyleDefaults={size:100,bold:false,color:'#ffffff',outline:true,outlineColor:'#000000',offset:10,background:false}
const pvColorOptions=[['#ffffff','白色'],['#dedede','浅灰'],['#ffdf56','黄色'],['#77edff','青色'],['#ff7878','红色'],['#62f6ad','绿色'],['#000000','黑色']]
const pvClamp=(n,min,max)=>Math.min(max,Math.max(min,n))
const pvStep=()=>pvSteps.includes(+prefs.seekSeconds)?+prefs.seekSeconds:10
const pvCountdown=()=>Number(prefs.skipDelay)||10
const pvStyle=()=>({...pvStyleDefaults,...prefs.subStyle})
const pvAspect=()=>pvAspects.find(item=>item[0]===prefs.aspect)||pvAspects[0]
const pvDelay=(v,digits=3)=>(v>0?'+':'')+Number(v.toFixed(digits))+' 秒'
const pvProgress=f=>`<span class="pvProgress"><i style="width:${pvClamp(f,0,1)*100}%"></i></span>`
const pvGroup=s=>`<h3 class="pvGroup">${esc(s)}</h3>`
const pvHelp=s=>`<p class="pvHint">${esc(s)}</p>`
function pvRow(action,ico,label,value='',selected=false,detail='',attrs=''){
 return `<button class="pvRow${selected?' chosen':''}" data-act="pv:${action}" aria-label="${esc(label)}" ${selected?'aria-current="true"':''} ${attrs}>${ico?icon(ico):''}
 <span class="pvItem"><b>${esc(label)}</b>${detail?`<small>${esc(detail)}</small>`:''}</span>
 ${value?`<span class="pvValue">${esc(value)}</span>`:''}${selected?icon('check'):''}</button>`
}
const pvEntry=(a,i,n,v='')=>pvRow(a,i,n,v,false,'','data-pv-link')
function pvToggle(key,label,value,description=''){
 return `<button role="switch" aria-checked="${!!value}" aria-label="${esc(label)}" data-act="pv:toggle:${key}" class="pvRow">
 <span class="pvItem"><b>${esc(label)}</b>${description?`<small>${esc(description)}</small>`:''}</span><span class="toggle"><i></i></span></button>`
}
function pvPanel(title,body,focus='',parent='',kind='side'){
 onPlayerMenuClose()
 // The same panel can be opened from the transport, a keyboard shortcut, or a deeper menu.
 if(!modal)parent=''
 else if(modal.title===title)parent=modal.pvParent||''
 else if(modal.title==='播放设置'&&(title==='音轨'||title==='字幕样式与位置'))parent='options'
 else if(modal.title==='更多操作'&&(title==='章节'||title==='跳转到指定时间'))parent='more'
 else if(modal.title==='章节'&&title==='跳转到指定时间')parent='chapters'
 else if(modal.title==='画面设置'&&title==='画面比例')parent='video'
 const backButton=parent?act('pv:'+parent,'chevron-left','','tool','返回上一级'):''
 sheet(title,body,kind+' pvPanel',focus)
 modal.pvParent=parent
 if(backButton) $('.panelHead',overlay).insertAdjacentHTML('afterbegin',backButton)
}
function pvFinish(message){
 hideSheet()
 updatePlayer()
 if(message)note(message)
}
function pvEpisodeTitle(season,e){return (season===0?'特别篇':'第 '+season+' 季')+' · 第 '+e+' 集'}
function playerBack(){
 const back=modal&&$('.pvPanel .panelHead [data-act^="pv:"]',overlay)
 if(!back)return false
 back.click()
 return true
}

let idleTimer,videoClick
const pvUsable=p=>!!(p?.session&&!p.loading&&!p.error&&!p.ended)
const pvCount=n=>Number.isFinite(n)&&n>=0
const pvMediaTime=seconds=>pvCount(seconds)?hms(seconds):'–:––'
const pvSame=(p,m,s,e)=>p?.m.id===m.id&&p.season===s&&p.e===e
const pvProviderNames={local:'本机下载',file:'本地文件',magnet:'磁力',aliyun:'阿里云盘',quark:'夸克网盘'}
const pvSourceLabel=source=>source.addonName||pvProviderNames[source.provider]||source.providerName||source.provider||''
const pvFile=source=>['file','local'].includes(source.provider)
const pvCanExternal=source=>source.provider!=='service'&&!String(source.ticket||'').startsWith('svc_')
function pvMessage(error,fallback){
 const text=typeof error==='string'?error:error?.message
 return typeof text==='string'&&text.length<=150&&!/(?:https?:|magnet:|bearer |token=|cookie|traceback|[\\/]Users[\\/]|\/home\/)/i.test(text)?text:fallback
}
function pvStyleOptions(s=pvStyle()){
 return {
  subScale:s.size/100,subPosition:100-s.offset,subBold:!!s.bold,
  subColor:s.color,subBorderColor:s.outlineColor,subBorderSize:s.outline?2:0,subBackground:!!s.background
 }
}
function pvInitialOptions(prior){
 return {
  volume:prefs.vol??70,muted:!!prior?.muted,speed:prior?.speed??prefs.speed??1,
  audioLanguage:prefs.audioLanguage,subtitleLanguage:prefs.subtitleLanguage,subBackup:prefs.subBackup,
  aspect:pvAspect()[0],mix:prefs.mix||'auto',nightMode:!!prefs.nightMode,hw:prefs.hw!==false,
  buffer:prefs.buffer||'auto',cache:String(prefs.cache??'auto'),
  gain:prefs.rememberGain?(prefs.gain||0):0,audioDelay:0,subDelay:0,...pvStyleOptions()
 }
}
function pvControl(p,action,values={}){
 return rpc('play.control',{session:p.session,action,...values})
}
function pvSend(action,values={}){
 const p=playing
 if(!pvUsable(p))return
 return pvControl(p,action,values).catch(error=>{
  if(playing===p)note(pvMessage(error,'播放器未能完成该操作'))
 })
}
// Dragging a slider should keep the last requested value without queuing every pixel.
async function pvLatest(p,key,action,values){
 if(!pvUsable(p))return
 const waiting=p.controls.has(key)
 p.controls.set(key,values)
 if(waiting)return
 while(playing===p&&pvUsable(p)){
  const next=p.controls.get(key)
  try{await pvControl(p,action,next)}
  catch(error){if(playing===p)note(pvMessage(error,'未能更新播放设置'))}
  if(p.controls.get(key)===next)break
 }
 p.controls.delete(key)
}
function pvOption(key,value){
 return pvLatest(playing,key,'option',{key,value})
}
function pvSave(p,ended=false){
 if(!p||p.savedEnd||(!ended&&(!p.observed||p.pos<=0)))return
 servicePlayback(p,ended?'stop':p.paused?'pause':'start')
 if(ended)p.savedEnd=true
 saveActivity(p.m,p.season,p.e,p.pos??0,p.total??0,p.source,ended)
 p.savedAt=Date.now()
}
function saveProgress(){
 pvSave(playing?.previous||playing)
 servicePlayback(playing?.previous||playing,'stop')
}
function pvStopped(p){
 if(!p?.session)return
 pvControl(p,'stop').catch(()=>{})
}
function pvOpening(media,season,episode,source,options){
 return {
  m:media,e:episode,season,source,session:null,loading:true,early:[],error:'',ended:false,
  pos:null,total:null,observed:false,savedAt:0,paused:false,buffering:false,fullscreen:!!playing?.fullscreen,
  options,volume:options.volume,speed:options.speed,muted:options.muted,controls:new Map(),
  tracks:[],chapters:[],skipped:new Set(),sid:'no',aid:'no',online:null,subtitleTicket:null
 }
}
async function startPlayback({media,season=1,episode=1,source,resume=true,external=false}){
 if(!media||!source){note('未找到可以播放的片源');return false}
 season=Number(season)
 episode=Number(episode)
 const old=playing
 const prior=old?.previous||(pvUsable(old)&&!old.ended?old:null)
 const origin=old?.origin||(modal?previousFocus:document.activeElement)
 if(old?.opening)cancelRpc('play.open')
 if(old&&old!==prior)pvStopped(old)
 pvSave(prior)
 servicePlayback(prior,'stop')
 clearTimeout(videoClick)
 const start=resume?(pvSame(prior,media,season,episode)&&prior.observed?prior.pos:resumeTime(media.id,season,episode)):0
 const options=pvInitialOptions(prior?.m.id===media.id?prior:null)
 const args={media,season,episode,source,resume,external,start:pvCount(start)?start:0,options}
 if(external&&!pvFile(source))args.externalPlayer='mpv'
 const p=pvOpening(media,season,episode,source,options)
 p.request={media,season,episode,source,resume,external}
 p.previous=prior
 p.resumePrevious=!!(prior&&(!prior.paused||old?.resumePrevious))
 p.origin=origin
 p.next=pvNext(p)
 p.opening=true
 hideSheet(false)
 playing=p
 pvMount(p)
 if(prior&&!prior.paused)pvControl(prior,'pause',{paused:true}).catch(()=>{})
 if(external&&!pvCanExternal(source)){
  p.opening=false
  pvFail(p,'此来源仅支持内置播放器')
  return false
 }
 try{
  const result=await rpc('play.open',args)
  if(playing!==p){
   if(result?.session&&result.session!==playing?.session)pvStopped(result)
   return false
  }
  p.opening=false
  if(result?.external){
   if(prior)pvStopped(prior)
   p.previous=null
   exitPlayer()
   note('已交给外部播放器')
   return true
  }
  if(!result?.session)throw new Error('播放器未能打开此片源，请重试或换源')
  p.session=result.session
  loadAnimeSkips(p)
  p.previous=null
  if(result.source&&typeof result.source==='object')p.source=result.source
  if(pvHasEpisodes(p))selectSeason(media.id,season)
  const early=p.early
  p.early=[]
  for(const data of early)if(data.session===p.session)onPlayerEvent(data)
  if(playing===p&&p.loading)pvShowStatus(p,'正在等待画面')
  return !p.error
 }catch(error){
  if(playing!==p)return false
  p.opening=false
  pvFail(p,pvMessage(error,'播放准备失败，请重试或换源'))
  return false
 }
}
function pvFail(p,message){
 pvSave(p)
 p.loading=false
 p.error=message
 if(playing!==p)return
 clearTimeout(idleTimer)
 if(modal&&overlay.classList.contains('pvPanel'))hideSheet(false)
 pvShowStatus(p,message)
}
function pvShowStatus(p,message){
 const status=$('#pvStatus',cinema)
 if(!status||playing!==p)return
 const error=!!p.error,ended=p.ended
 const dismiss=p.previous?'返回原播放':error?'返回':'取消'
 cinema.classList.remove('idle')
 cinema.classList.add('pvBlocked')
 $('.pvStage',cinema).inert=true
 status.hidden=false
 status.innerHTML=`<section><h2>${esc(p.m.name)}</h2>
  <div class="pvStatusLine" role="status">${error?icon('circle-alert'):ended?icon('check'):'<i class="pvSpinner"></i>'}<span>${esc(message)}</span></div>
  <div class="pvRecovery">${error&&(!p.request.external||pvCanExternal(p.source))?pill('pv:retry','rotate-ccw','重试',true):''}
   ${error&&p.request.external?pill('pv:internal','play','改用内置播放器'):''}
   ${ended&&p.next?pill('next','skip-forward','下一集',true):''}
   ${ended?pill('pv:replay','rotate-ccw','重新播放',!p.next):''}
   ${error&&pvCanChange(p)?pill('pv:change','layers','换源'):''}
   ${pill('pv:dismiss','arrow-left',ended?'返回':dismiss)}</div></section>`
 place($('button',status))
}
function pvDismiss(){
 const p=playing
 if(!p)return
 if(!p.previous){exitPlayer();return}
 if(p.opening)cancelRpc('play.open')
 playing=p.previous
 pvMount(playing)
 if(p.resumePrevious)pvSend('pause',{paused:false})
}
function exitPlayer(){
 const p=playing
 if(!p)return
 clearTimeout(idleTimer)
 clearTimeout(videoClick)
 const snapshot=capture(p.origin)
 saveProgress()
 cancelRpc('anime.skips')
 if(p.opening)cancelRpc('play.open')
 hideSheet(false)
 playing=null
 pvStopped(p.previous||p)
 if(p.fullscreen)rpc('system.fullscreen',{}).catch(()=>{})
 document.documentElement.classList.remove('pvPlaying')
 cinema.hidden=true
 cinema.innerHTML=''
 cinema.classList.remove('idle','pvBlocked')
 setLock()
 view=snapshot
 display(true)
}
window.addEventListener('pagehide',saveProgress)

// Events can precede the reply to play.open. Only replay events belonging to that reply's session.
function onPlayerEvent(data){
 const p=playing
 if(!p||!data)return
 if(data.event==='fullscreen'){
  p.fullscreen=!!data.fullscreen
  if(p.previous)p.previous.fullscreen=p.fullscreen
  updatePlayer()
  return
 }
 if(data.event==='opening'&&p.opening){
  const line=$('#pvStatus .pvStatusLine span',cinema)
  if(line)line.textContent=pvMessage(data.message,'正在准备播放')
  return
 }
 if(!data.session)return
 if(p.previous?.session===data.session){
  const old=p.previous
  if(pvCount(data.position)){old.pos=data.position;old.observed=true}
  if(typeof data.paused==='boolean')old.paused=data.paused
  if(['closed','ended','error'].includes(data.event)){
   pvSave(old,data.event==='ended')
   p.previous=null
  }
  return
 }
 if(p.opening){
  // A busy decoder can send several progress snapshots during startup.
  if(data.event==='state'&&p.early.at(-1)?.event==='state'&&p.early.at(-1).session===data.session){
   Object.assign(p.early.at(-1),data)
  }else if(p.early.length<32)p.early.push(data)
  return
 }
 if(p.session!==data.session)return
 if(data.event==='error'){
  pvFail(p,pvMessage(data.error||data.message,'播放失败，请检查网络、重试或换源'))
  return
 }
 if(data.event==='closed'){
  if(!p.error&&!p.ended)exitPlayer()
  return
 }
 if(p.error)return
 observeStream(p,data)
 const wasPaused=p.paused,wasLoading=p.loading
 const oldTicket=p.subtitleTicket
 if(pvCount(data.position)){
  p.pos=data.position
  p.observed=true
  if(p.pendingPosition!=null&&(Math.abs(p.pendingPosition-p.pos)<1.2||Date.now()>p.seekUntil))p.pendingPosition=null
 }
 if(pvCount(data.duration)&&data.duration>0)p.total=data.duration
 for(const key of ['speed','volume','width','height'])if(pvCount(data[key]))p[key]=data[key]
 for(const key of ['paused','buffering','muted','seekable'])if(typeof data[key]==='boolean')p[key]=data[key]
 for(const key of ['aid','sid','subtitleTicket','videoCodec'])if(key in data)p[key]=data[key]
 if(oldTicket!==p.subtitleTicket)p.subUndo=null
 if(data.options)Object.assign(p.options,data.options)
 if(Number.isFinite(data.subtitleDelay))p.options.subDelay=data.subtitleDelay
 if(Array.isArray(data.tracks))p.tracks=data.tracks
 if(Array.isArray(data.chapters))p.chapters=data.chapters.filter(c=>pvCount(c.time)).sort((a,b)=>a.time-b.time)
 if(data.event==='ready'||data.event==='ended'){
  p.loading=false
  if(wasLoading)pvActivate(p)
 }
 if(data.event==='ended'){
  if(p.ended)return
  p.ended=true
  p.paused=true
  pvSave(p,true)
  if(modal&&overlay.classList.contains('pvPanel'))hideSheet(false)
  pvShowStatus(p,'播放完毕')
  if(p.next&&prefs.autoplay&&!p.cancelNext&&!modal)nextEpisode()
  return
 }
 if(p.loading||p.ended)return
 if(wasPaused!==p.paused||Date.now()-p.savedAt>=10000)pvSave(p)
 updatePlayer()
 if(wasPaused!==p.paused||wasLoading)wake()
 pvAutoSkip(p)
}
function pvNumbers(p,season){
 const seasons=season===undefined
 const catalog=seasons?seasonsFor(p.m.id):episodeNumbers(p.m.id,season)
 if(p.source.provider!=='local')return catalog
 const offline=dlItems().filter(t=>t.media.id===p.m.id&&t.status==='done'&&t.available&&(seasons||t.season===season))
 return [...new Set([...catalog,...offline.map(t=>seasons?t.season:t.episode)])].sort((a,b)=>a-b)
}
function pvHasEpisodes(p){return !!(pvCanChange(p)&&p.m.tv&&pvNumbers(p).length)}
function pvNext(p){
 if(!pvHasEpisodes(p))return null
 const seasons=pvNumbers(p)
 const start=seasons.indexOf(p.season)
 if(start<0)return null
 for(const season of seasons.slice(start)){
  const n=pvNumbers(p,season).find(number=>season!==p.season||number>p.e)
  if(n!=null)return {season,e:n}
 }
 return null
}
function nextEpisode(){
 const p=playing
 if(!p?.next){if(p)note('没有下一集');return}
 chooseSource(p.m.id,'play',p.next.e,p.next.season,false,true)
}
function pvCanChange(p){return !!p?.m.id&&!['file','service'].includes(p.source.provider)}
function pvChange(){
 const p=playing
 if(!p||p.loading)return
 if(!pvCanChange(p)){note('当前视频没有其他片源');return}
 chooseSource(p.m.id,'play',p.e,p.season,true,false)
}
function pvEpisodePick(season,e){
 const p=playing
 if(!p)return
 if(p.season===season&&p.e===e){pvFinish();return}
 chooseSource(p.m.id,'play',e,season,true,!!prefs.autoSource)
}
function episodeMenu(season=playing?.season){
 const p=playing
 if(!pvHasEpisodes(p)||p.loading||p.error)return
 const id=p.m.id,seasons=pvNumbers(p),list=episodesFor(id,season)
 const chips=seasons.length>1?`<div class="pvSeasons">${seasons.map(s=>
  `<button data-act="pv:season:${s}" aria-pressed="${season===s}" class="chip">${s===0?'特别篇':'第 '+s+' 季'}</button>`).join('')}</div>`:''
 const items=pvNumbers(p,season).map(e=>{
  const current=season===p.season&&e===p.e
  const hide=prefs.hideSpoilers&&!current&&!(typeof isWatched==='function'&&isWatched(id,e,season))
  const still=!hide&&epPic(id,e,season)
  return `<button class="pvEpisode${current?' chosen':''}" aria-current="${current}" aria-label="第 ${e} 集" data-act="pv:episode:${season}:${e}">
   ${still?`<span class="pvThumb">${img(still)}${current&&p.total&&p.observed?pvProgress(p.pos/p.total):''}</span>`:''}
   <span class="pvItem"><b>第 ${e} 集</b><small>${hide?'未观看':esc(list[e-1]||'')}</small></span>${icon(current?'audio-lines':'play')}</button>`
 }).join('')
 pvPanel('选集',chips+(items||pvHelp('当前季没有可用剧集')),season===p.season?'.pvEpisode.chosen':'.pvEpisode')
 const rail=$('.pvSeasons',overlay),selected=rail&&$('[aria-pressed=true]',rail)
 if(selected)rail.scrollLeft=selected.offsetLeft-(rail.clientWidth-selected.clientWidth)/2
}
const pvCanSeek=p=>pvUsable(p)&&p.seekable!==false&&p.total>0
const pvChapterName=(c,i)=>c?.title||'第 '+(i+1)+' 章'
function pvChapterAt(p,t=p.pos){
 if(!pvCount(t))return null
 const i=p.chapters.findLastIndex(c=>c.time<=t)
 if(i<0)return null
 const c=p.chapters[i]
 return {name:pvChapterName(c,i),time:c.time,end:p.chapters[i+1]?.time??p.total}
}
function chapterMenu(){
 const p=playing
 if(!pvUsable(p))return
 const current=pvChapterAt(p)
 const rows=p.chapters.map((c,i)=>{
  const active=c.time===current?.time
  const timed=active&&current.end>c.time
  return `<button class="pvChapter${active?' chosen':''}" data-act="pv:goto:${c.time}" aria-current="${active}" ${pvCanSeek(p)?'':'disabled'}>
   <span class="pvNumber">${active?icon('play'):mark(i+1)}</span>
   <span class="pvItem"><b>${esc(pvChapterName(c,i))}</b>${timed?pvProgress((p.pos-c.time)/(current.end-c.time)):''}</span>
   <span class="pvTime">${hms(c.time)}${timed?`<small>剩余 ${hms(Math.max(0,current.end-p.pos))}</small>`:''}</span></button>`
 }).join('')
 pvPanel('章节',(rows||pvHelp('当前视频没有章节信息'))+
  (pvCanSeek(p)?pvEntry('jump','timer','跳转到指定时间',pvMediaTime(p.pos)):''),'.pvChapter.chosen')
}
function pvSkipChapter(p){
 const anime=animeSkipAt(p)
 if(anime)return anime
 const c=pvChapterAt(p)
 if(!c?.end||c.end<=p.pos)return null
 const name=c.name.trim()
 if(/^(片头(曲)?|开场|op|intro|opening)(\b|\s|$)/i.test(name))return {...c,type:'intro'}
 if(/^(片尾(曲)?|演职员表|credits|end credits|ending|ed)(\b|\s|$)/i.test(name))return {...c,type:'credits'}
 return null
}
function pvAutoSkip(p){
 if(!pvCanSeek(p)||p.paused||modal||p.pendingPosition!=null)return
 const c=pvSkipChapter(p)
 if(!c||p.skipped.has(c.time))return
 if(!(c.type==='intro'?prefs.skipIntro:prefs.skipCredits))return
 p.skipped.add(c.time)
 pvSeekTo(c.end)
}
function jumpMenu(){
 if(!pvCanSeek(playing)){if(playing)note('当前片源不支持跳转');return}
 const {pos,total}=playing
 const segments=[Math.floor(pos/3600),Math.floor(pos/60)%60,Math.floor(pos%60)]
 const fields=segments.map((n,i)=>`<label><input type="number" aria-label="${['小时','分钟','秒'][i]}" min="0" max="${i===0?Math.floor(total/3600):59}" value="${mark(n)}" required>${['时','分','秒'][i]}</label>`)
 pvPanel('跳转到指定时间',`<form id="pvJump">
 <div class="pvJumpFields">${fields.join('<span>∶</span>')}</div>
 <p class="pvHint" id="pvJumpHint" role="status">总时长 ${hms(total)}</p>
 <button type="submit" class="pill primary">跳转</button></form>`,'#pvJump label:last-child input','','small')
 const form=$('#pvJump')
 $('label:last-child input',form).select()
 form.onsubmit=ev=>{
  ev.preventDefault()
  const [h,m,s]=$$('input',form).map(el=>el.valueAsNumber),target=h*3600+m*60+s
  if(!Number.isFinite(target)||target>total){$('#pvJumpHint').textContent='不能超过视频总时长 '+hms(total);return}
  pvSeekTo(target)
  pvFinish()
 }
 $$('input',form).forEach(el=>el.onfocus=()=>el.select())
}
function chooseSpeed(){
 const current=playing?.speed??prefs.speed
 const rows=pvSpeeds.map(n=>row('rate:'+n,'',n===1?'正常速度':n+'×',n===current)).join('')
 pvPanel(playing?'播放速度':'默认倍速',rows,'.active','','small')
}
function aspectMenu(){
 const selected=playing?.options.aspect||pvAspect()[0]
 pvPanel('画面比例',pvAspects.map(([code,name,detail])=>pvRow('aspect:'+code,'',name,'',code===selected,detail)).join(''),'.chosen',playing?'more':'')
}
function pvValue(key,n){
 if(key==='audioDelay')return pvDelay(n)
 if(key==='subDelay')return pvDelay(n)
 if(key==='gain')return n+' dB'
 return n+'%'
}
function pvRange(key,label,value,min,max,step){
 const stepper=(sign,symbol,word)=>act(`pv:adjust:${key}:${sign}`,symbol,'','tool',word+label)
 return `<section class="pvAdjustment">
 <div class="pvSpread"><b>${esc(label)}</b><output for="pv-${key}">${pvValue(key,value)}</output></div>
 <div class="pvSlider">
 ${stepper(-1,'minus','减小')}<input id="pv-${key}" data-pv-adjust="${key}" aria-label="${esc(label)}" type="range" min="${min}" max="${max}" step="${step}" value="${value}" style="--pct:${(value-min)/(max-min)*100}%">
 ${stepper(1,'plus','增加')}</div></section>`
}
function pvSwatches(key,title,selected){
 return `<div class="pvSwatches"><b>${title}</b><div>${pvColorOptions.map(([value,label],i)=>
  `<button data-act="pv:swatch:${key}:${i}" aria-label="${title}，${label}" title="${label}" aria-pressed="${selected===value}" style="--paint:${value}">${selected===value?icon('check'):''}</button>`).join('')}</div></div>`
}
function pvApplyTextStyle(el,s){
 el.style.color=s.color
 el.style.fontWeight=s.bold?'750':'500'
 el.style.setProperty('--pvSubScale',s.size/100)
 el.style.setProperty('--pvStroke',s.outline?s.outlineColor:'transparent')
 el.classList.toggle('pvBackplate',!!s.background)
}
function pvUpdateSample(){
 const sample=$('#pvSample')
 if(!sample)return
 const s=pvStyle()
 pvApplyTextStyle(sample,s)
 sample.parentElement.style.setProperty('--pvOffset',s.offset+'%')
}
function subtitleStyleMenu(focus='',scroll=0){
 const s=pvStyle()
 pvPanel('字幕样式与位置',
  '<div class="pvStylePreview"><span id="pvSample">字幕样式 Aa 123</span></div>'+
  pvHelp('仅适用于文本字幕。位图或带有内嵌样式的字幕可能保留原有外观。')+
  pvRange('size','字体大小',s.size,50,200,10)+pvToggle('bold','粗体',s.bold)+
  pvSwatches('color','文字颜色',s.color)+pvToggle('outline','文字描边',s.outline)+
  (s.outline?pvSwatches('outlineColor','描边颜色',s.outlineColor):'')+
  pvToggle('background','半透明底色',s.background)+pvRange('offset','底部偏移',s.offset,0,40,5)+
  pvRow('resetStyle','rotate-ccw','恢复默认样式'),focus,playing?'subtitles':'')
 if(scroll)$('.panelBody',overlay).scrollTop=scroll
 pvUpdateSample()
}

function pvRefreshPanel(open,el){
 const scroll=$('.panelBody',overlay).scrollTop
 const focus=`[data-act="${el.dataset.act}"]`
 open(focus,scroll)
 const button=$(focus,overlay)
 if(button)place(button)
 $('.panelBody',overlay).scrollTop=scroll
}
function pvSetStyle(changes){
 const previous=pvStyleOptions()
 prefs.subStyle={...pvStyle(),...changes}
 const next=pvStyleOptions()
 for(const [key,value] of Object.entries(next))if(previous[key]!==value)pvOption(key,value)
 pvUpdateSample()
 persist()
}
function pvSetRange(input,value){
 const key=input.dataset.pvAdjust
 input.value=value
 const n=input.valueAsNumber
 if(!Number.isFinite(n))return
 if(key==='size'||key==='offset')pvSetStyle({[key]:n})
 else if(pvUsable(playing)){
  if(key==='subDelay'){
   playing.subUndo=null
   $('[data-act="pv:undo"]',overlay)?.remove()
  }
  pvOption(key,n)
  if(key==='gain'&&prefs.rememberGain){prefs.gain=n;persist()}
 }
 input.style.setProperty('--pct',(n-input.min)/(input.max-input.min)*100+'%')
 const label=pvValue(key,n)
 input.setAttribute('aria-valuetext',label)
 $('output',input.closest('.pvAdjustment')).textContent=label
}
overlay.addEventListener('input',event=>{
 const input=event.target
 if(input.dataset.pvAdjust)pvSetRange(input,input.value)
})
function pvToggleOption(key,el){
 const value=el.getAttribute('aria-checked')!=='true'
 el.setAttribute('aria-checked',String(value))
 if(['bold','outline','background'].includes(key)){
  pvSetStyle({[key]:value})
  if(key==='outline')pvRefreshPanel(subtitleStyleMenu,el)
  return
 }
 const p=playing
 if(!pvUsable(p))return
 if(key==='hud')p.hud=value
 else if(key==='deinterlace')pvOption(key,value)
 else if(['autoplay','skipIntro','skipCredits','nightMode','rememberGain','hw'].includes(key)){
  prefs[key]=value
  if(key==='rememberGain')prefs.gain=value?(p.options.gain??0):0
  if(key==='autoplay')p.cancelNext=false
  if(key==='nightMode'||key==='hw')pvOption(key,value)
  persist()
 }
 updatePlayer()
}
function pvTracks(p,type){
 return p.tracks.filter(t=>t.type===type&&Number.isInteger(+t.id)&&+t.id>0)
}
function pvSelected(p,type){
 const id=type==='audio'?p.aid:p.sid
 return pvTracks(p,type).find(t=>id==null?!!t.selected:String(t.id)===String(id))
}
const pvTrackName=t=>t.title||t.lang||(t.type==='audio'?'音轨 ':'字幕 ')+t.id
function pvTrackMeta(t){
 return [t.title&&t.lang,t.codec,t.channels&&t.channels+' 声道',t.external&&'外挂'].filter(Boolean).join(' · ')
}
function pvTrackRows(p,type){
 const selected=pvSelected(p,type)
 return pvTracks(p,type).map(t=>
  pvRow('track:'+type+':'+Number(t.id),'',pvTrackName(t),'',t===selected,pvTrackMeta(t))
 ).join('')
}
function pvSegments(action,list,current){
 return `<div class="pvSegments">${list.map(([v,text])=>`<button data-act="pv:${action}:${v}" aria-pressed="${v===current}">${esc(text)}</button>`).join('')}</div>`
}
const pvMixes=[['auto','自动'],['stereo','立体声'],['surround','环绕声']]
function audioMenu(){
 const p=playing
 if(!pvUsable(p))return
 const o=p.options
 pvPanel('音轨',(pvTrackRows(p,'audio')||pvHelp('当前视频没有音轨'))+
  pvGroup('音频同步')+pvRange('audioDelay','音频延迟',o.audioDelay??0,-60,60,.025)+
  pvHelp('负值让声音提前，正值让声音延后。')+
  pvRow('reset:audioDelay','rotate-ccw','重置延迟')+
  pvGroup('音频设置')+pvRange('gain','音量增益',o.gain??0,0,10,1)+
  pvToggle('rememberGain','记住音量增益',prefs.rememberGain)+
  pvToggle('nightMode','夜间模式',o.nightMode,'减小声音的强弱差异')+
  pvGroup('声道输出')+pvSegments('mix',pvMixes,o.mix||'auto'),'.chosen')
}
function pvVideoMenu(){
 const p=playing
 if(!pvUsable(p))return
 const o=p.options
 pvPanel('画面设置',pvEntry('aspectMenu','proportions','画面比例',pvAspect()[1])+
  pvToggle('hw','硬件解码',o.hw)+pvToggle('deinterlace','去隔行',o.deinterlace)+
  pvGroup('色彩调整')+pvRange('brightness','亮度',o.brightness??0,-100,100,1)+
  pvRange('contrast','对比度',o.contrast??0,-100,100,1)+
  pvRange('saturation','饱和度',o.saturation??0,-100,100,1)+
  pvRow('reset:colors','rotate-ccw','重置色彩'),'','more')
}

// Subtitle lookups are scoped to one menu and one playback session.
let pvSubtitleJob
function onPlayerMenuClose(){
 const job=pvSubtitleJob
 pvSubtitleJob=null
 if(job?.method.startsWith('sub.'))cancelRpc(job.method)
}
function pvSubtitleStatus(text){
 const el=$('#pvSubtitleStatus',overlay)
 if(!el)return
 el.hidden=!text
 el.textContent=text
}
const pvSubStatus='<p class="pvHint" role="status" id="pvSubtitleStatus" hidden></p>'
const pvCanSearch=p=>['movie','series'].includes(p.m.type)&&/^(?:tmdb:|tt)[0-9]{1,12}$/.test(p.m.key||'')
const pvSubIdentity=p=>({media:p.m,season:p.season,episode:p.e})
async function pvSubtitleTask(method,label,run){
 const p=playing,owner=modal
 if(!pvUsable(p))return
 onPlayerMenuClose()
 const job=pvSubtitleJob={method}
 const current=()=>playing===p&&pvUsable(p)&&pvSubtitleJob===job&&owner===modal
 pvSubtitleStatus(label)
 try{
  await run(p,current)
 }catch(error){
  if(!current()||error.name==='AbortError')return
  const message=pvMessage(error,'字幕操作未完成，请重试')
  if($('#pvSubtitleStatus',overlay))pvSubtitleStatus(message)
  else note(message)
 }finally{
  if(pvSubtitleJob===job)pvSubtitleJob=null
 }
}
function pvChooseTrack(type,id){
 const action=type==='audio'?'audio':'subtitle'
 if(id!=='no'&&!pvTracks(playing,type).some(t=>+t.id===+id)){note('轨道已更新，请重新选择');return}
 pvSubtitleTask('play.control','正在切换轨道',async(p,current)=>{
  const ok=await pvControl(p,action,{id:id==='no'?id:Number(id)})
  if(ok&&current())pvFinish()
 })
}
function pvChooseSubtitle(){
 pvSubtitleTask('play.control','正在选择本地字幕',async(p,current)=>{
  const ok=await pvControl(p,'chooseSubtitle')
  if(!current())return
  if(ok)pvFinish('已载入本地字幕')
  else pvSubtitleStatus('')
 })
}
function pvSubtitleRows(p,reference=false){
 if(!p.online)return ''
 const {items,message}=p.online
 return pvHelp(message||'')+items.map((item,i)=>
  pvRow((reference?'reference:':'download:')+i,'',item.label,'',false,[item.language,item.provider].filter(Boolean).join(' · '))
 ).join('')
}
function pvFindSubtitles(reference=false){
 pvSubtitleTask('sub.search','正在搜索在线字幕',async(p,current)=>{
  const list=await rpc('sub.search',pvSubIdentity(p))
  if(!current())return
  p.online=list
  const target=$('#pvOnline',overlay)
  if(target)target.innerHTML=pvSubtitleRows(p,reference)
  pvSubtitleStatus('')
 })
}
function pvDownloadSubtitle(index){
 const selected=playing?.online?.items[index]
 if(!selected)return
 pvSubtitleTask('sub.download','正在下载字幕',async(p,current)=>{
  const result=await rpc('sub.download',{id:selected.id})
  if(!current())return
  const ok=await pvControl(p,'loadSubtitle',{ticket:result.ticket,label:result.label})
  if(ok&&current())pvFinish('已载入在线字幕')
 })
}
function subtitleMenu(){
 const p=playing
 if(!pvUsable(p))return
 const active=pvSelected(p,'sub')
 const rows=pvRow('track:sub:no','','关闭字幕','',!active)+pvTrackRows(p,'sub')
 const online=pvCanSearch(p)
 pvPanel('字幕',
  pvRow('file','folder-open','选择本地字幕','',false,'SRT、ASS、SSA、VTT')+
  pvEntry('style','type','字幕样式与位置',pvStyle().size+'%')+
  (active?pvEntry('timing','timer','字幕校准',pvDelay(p.options.subDelay??0)):'')+
  pvSubStatus+pvGroup('字幕轨道')+rows+
  (online?pvGroup('在线字幕')+pvRow('search','search',p.online?'重新搜索':'搜索在线字幕')+
   `<div id="pvOnline">${pvSubtitleRows(p)}</div>`:''),'.chosen')
 if(online&&prefs.autoSub&&!p.online)pvFindSubtitles()
}
function pvTimingMenu(){
 const p=playing
 if(!pvUsable(p))return
 const delay=p.options.subDelay??0
 const limit=Math.max(60,Math.ceil(Math.abs(delay)))
 pvPanel('字幕校准',pvRange('subDelay','字幕延迟',delay,-limit,limit,.05)+
  pvHelp('字幕出现太早时增加延迟，出现太晚时减少延迟。')+
  pvRow('reset:subDelay','rotate-ccw','重置延迟')+pvSubStatus+
  (p.subtitleTicket?
   pvGroup('对齐字幕')+pvRow('align','audio-lines','自动校准','',false,'会额外读取音频或同版本的参考字幕')+
   (p.observed?pvEntry('cues','list-ordered','按台词对齐',pvMediaTime(p.pos)):'')+
   (pvCanSearch(p)?pvEntry('references','search','选择在线参考字幕'):'')+
   (p.subUndo?pvRow('undo','rotate-ccw','撤销上次校准'):''):
   pvHelp('选择本地或在线文本字幕后，可使用自动校准和台词对齐。')),'','subtitles')
}
function pvReferenceMenu(){
 const p=playing
 pvPanel('参考字幕',pvHelp('选择同一集的另一份字幕，用它的时间轴校准当前字幕。')+
  pvRow('search:reference','search','重新搜索')+pvSubStatus+`<div id="pvOnline">${pvSubtitleRows(p,true)}</div>`,'','timing')
 if(!p.online)pvFindSubtitles(true)
}
function pvDialogueMenu(){
 const p=playing
 if(!pvUsable(p)||!p.subtitleTicket||!p.observed)return
 const position=p.pos,ticket=p.subtitleTicket
 pvPanel('按台词对齐',pvHelp('选择在 '+hms(position)+' 开始的台词，将这一句的起点与该时刻对齐。')+
  '<form id="pvCueQuery"><input type="search" aria-label="搜索台词" placeholder="搜索字幕中的台词" maxlength="120"><button class="minor" type="submit">搜索</button></form>'+
  pvSubStatus+'<div id="pvCues"></div>','','timing')
 const form=$('#pvCueQuery',overlay)
 function query(){
  if(p.subtitleTicket!==ticket){subtitleMenu();return}
  pvSubtitleTask('sub.cues','正在读取台词',async(p,current)=>{
   const delay=p.options.subDelay??0
   const result=await rpc('sub.cues',{ticket,position,delay,query:$('input',form).value.trim()})
   if(!current()||ticket!==p.subtitleTicket)return
   pvSubtitleStatus('')
   const list=$('#pvCues',overlay)
   list.innerHTML=result.items.map(c=>pvRow('line:'+c.index,'',c.text,pvMediaTime(c.start),result.current===c.index)).join('')||pvHelp('没有匹配的台词')
   const selected=$('.chosen',list)
   if(selected)selected.scrollIntoView({block:'center'})
  })
 }
 p.cueFrame={position,ticket}
 form.onsubmit=ev=>{ev.preventDefault();query()}
 query()
}
function pvAlign(method,params={}){
 const p=playing,ticket=p?.subtitleTicket
 if(!ticket||!pvUsable(p))return
 const delay=p.options.subDelay??0
 const position=p.pos??0
 pvSubtitleTask(method,'正在校准字幕',async(p,current)=>{
  const result=await rpc(method,{ticket,delay,position,...params})
  if(!current()||ticket!==p.subtitleTicket||(p.options.subDelay??0)!==delay)return
  if(!Number.isFinite(result.delay))throw new Error('未能确定字幕时间差')
  const ok=await pvControl(p,'option',{key:'subDelay',value:result.delay})
  if(!ok||!current()||ticket!==p.subtitleTicket)return
  p.subUndo=result.undo||null
  pvFinish(result.message||'已校准字幕')
 })
}
function pvAutoAlign(index){
 const p=playing
 const referenceId=index==null?undefined:p.online?.items[index]?.id
 if(index!=null&&!referenceId)return
 pvAlign('sub.align',{...pvSubIdentity(p),sourceName:p.source.name,position:p.pos,referenceId})
}

const pvQuality=p=>p.width&&p.height?p.width+' × '+p.height:p.source.resolution||''
function pvInfo(){
 const p=playing,s=p.source
 const audio=pvSelected(p,'audio'),subtitle=pvSelected(p,'sub')
 const data=[
  ['影片',p.m.name],['剧集',pvHasEpisodes(p)&&pvEpisodeTitle(p.season,p.e)],
  ['来源',pvSourceLabel(s)],['文件',s.name],['版本',s.label],
  ['文件大小',s.size&&srcSize(s.size)],['分辨率',pvQuality(p)],
  ['平均读取',p.transport?.samples&&netRate(p.transport.mean)],['视频编码',p.videoCodec],['当前音轨',audio&&[pvTrackName(audio),pvTrackMeta(audio)].filter(Boolean).join(' · ')],
  ['音频延迟',audio&&pvDelay(p.options.audioDelay??0)],
  ['字幕',subtitle?pvTrackName(subtitle):'关闭'],['字幕延迟',subtitle&&pvDelay(p.options.subDelay??0)],
  ['时长',p.total&&hms(p.total)],['播放内核','libmpv'],['速度',p.speed+'×']
 ]
 pvPanel('片源信息',`<dl class="pvFacts">${data.filter(([,v])=>v).map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`+
  pvToggle('hud','显示播放参数',p.hud)+(pvCanChange(p)?pvRow('change','layers','切换片源'):''),'','more')
}
function pvExternal(){
 const local=pvFile(playing.source)
 const target=local?'系统默认播放器':'本机 mpv'
 const hint=local?'将使用系统默认播放器打开这个文件。':'将通过本地代理把当前视频的播放地址交给已安装的 mpv。请保持 CloudTV 运行。'
 pvPanel('使用外部播放器',pvHelp(hint+'外部播放时，观看进度和字幕设置可能无法同步。')+
  pvRow('externalOK','square-arrow-out-up-right','使用'+target+'打开')+pvRow('more','arrow-left','取消'),'','more','small')
}
function moreMenu(){
 const p=playing
 if(!pvUsable(p))return
 const canSeek=pvCanSeek(p)
 pvPanel('更多操作',
  pvEntry('video','proportions','画面设置',pvAspect()[1])+
  (canSeek?pvEntry('jump','timer','跳转到指定时间',pvMediaTime(p.pos)):'')+
  (p.chapters.length?pvEntry('chapters','list-ordered','章节',pvChapterAt(p)?.name):'')+
  pvEntry('info','info','片源信息',pvQuality(p))+
  pvEntry('options','settings-2','播放设置')+
  (pvCanExternal(p.source)?pvEntry('external','square-arrow-out-up-right','使用外部播放器'):'')+
  (canSeek?pvRow('restart','rotate-ccw','从头播放'):'')+
  (p.next?pvRow('next','skip-forward','播放下一集',pvEpisodeTitle(p.next.season,p.next.e)):''))
}
function pvOptions(){
 const p=playing
 const audio=pvSelected(p,'audio')
 pvPanel('播放设置',pvGroup('快进快退步长')+pvSegments('step',pvSteps.map(n=>[n,n+' 秒']),pvStep())+
  pvGroup('连续播放')+
  pvToggle('autoplay','自动播放下一集',prefs.autoplay,'当前集播放完毕后查找下一集的片源')+
  pvToggle('skipIntro','跳过片头',prefs.skipIntro,'使用片源章节或 Anime-Skip 时间点')+
  pvToggle('skipCredits','跳过片尾',prefs.skipCredits,'使用片源章节或 Anime-Skip 时间点')+
  pvGroup('播放信息')+
  pvToggle('hud','显示播放参数',p.hud,'在画面左上方查看编码和音轨信息')+
  pvEntry('audioMenu','audio-lines','音轨与音频设置',audio&&pvTrackName(audio))+
  pvEntry('style','type','字幕样式与位置',pvStyle().size+'%'),
  '[aria-pressed="true"]','more')
}
function pvTip(action,ic,label,content='',cls=''){
 return act(action,ic,content,'pvTool '+cls,label,`data-tip="${esc(label)}"`)
}
function pvRail(p){
 const {m,e,season}=p,episodes=pvHasEpisodes(p)
 const episode=episodes?episodesFor(m.id,season)[e-1]:''
 const alt=episodes?[pvEpisodeTitle(season,e),episode&&episode!=='第 '+e+' 集'&&episode]:[m.year,p.source.label]
 const jump=(sign,ic)=>`<button class="pvTool pvSkip" data-act="skip:${sign}" data-direction="${sign}">${icon(ic)}<em></em></button>`
 return `<div class="pvStage">
 <div class="bottomShade"></div>
 <div class="videoTop">${round('leave','arrow-left','退出播放')}</div>
 <div id="pvHud" hidden></div>
 <div id="pvBuffer" role="status" hidden><i class="pvSpinner"></i>缓冲中</div>
 <div id="pvSkip"></div>
 <div class="controller">
  <div class="ctrlRow">
   ${act('pause','pause','','circle primary pvPlay','暂停')}
   <div class="pvTitle">
    <h2 class="episodeTitle">${esc(m.name)}</h2>
    <div class="version"><span>${esc(alt.filter(Boolean).join(' · '))}</span><b id="quality"></b><span id="pvProvider"></span></div>
   </div>
   <div class="quickTools" role="group" aria-label="播放工具">
    ${pvTip('subtitles','captions','字幕')}
    ${pvTip('pv:audioMenu','audio-lines','音轨')}
    ${act('speed','','','pvTool','播放速度','id="rate" data-tip="播放速度"')}
    ${episodes?pvTip('episodes','list-video','选集'):pvTip('pv:chapters','list-ordered','章节')}
    ${pvCanChange(p)?pvTip('pv:change','layers','换源'):''}
    ${pvTip('pv:more','ellipsis','更多操作')}
   </div>
  </div>
  <div class="pvTimeline">
   <input aria-label="播放进度" type="range" min="0" step="0.1" value="0" id="seek" disabled>
   <div class="pvMarkers"></div>
   <div id="pvPreview" hidden><span></span></div>
  </div>
  <div class="controls">
   <div class="transport">
    ${jump(-1,'rotate-ccw')+jump(1,'rotate-cw')+(p.next?pvTip('next','skip-forward','下一集'):'')}
    <div class="volume">${pvTip('mute','volume-2','静音')}<input aria-label="音量" type="range" id="volume" min="0" max="100" value="${p.volume}"></div>
    <button class="pvClock" data-act="pv:jump" aria-label="跳转到指定时间" title="跳转到指定时间"><span id="clock"></span><i>/</i><span id="pvDuration"></span></button>
   </div>
   <div class="line">
    <button class="pvChapterName" data-act="pv:chapters" aria-label="当前章节"><span></span>${icon('chevron-up')}</button>
    ${pvTip('pv:aspectMenu','proportions','画面比例')+pvTip('full','maximize','全屏')}
   </div>
  </div>
 </div>
 </div><div id="pvStatus" hidden></div>`
}

function pvMount(p){
 document.documentElement.classList.add('pvPlaying')
 cinema.innerHTML=pvRail(p)
 $$('[data-tip]',cinema).forEach(el=>el.removeAttribute('title'))
 cinema.hidden=false
 cinema.tabIndex=-1
 setLock()
 const bar=$('#seek',cinema),preview=$('#pvPreview',cinema)
 bar.oninput=()=>{
  p.scrubbing=true
  bar.style.setProperty('--pct',bar.valueAsNumber/p.total*100+'%')
  $('#clock',cinema).textContent=hms(bar.valueAsNumber)
 }
 bar.onchange=()=>{p.scrubbing=false;pvSeekTo(bar.valueAsNumber)}
 bar.onpointercancel=()=>{p.scrubbing=false;updatePlayer()}
 bar.onpointermove=event=>{
  if(!pvCanSeek(p)||prefs.seekPreview===false)return
  const bounds=bar.getBoundingClientRect()
  const pct=pvClamp((event.clientX-bounds.left-7)/Math.max(1,bounds.width-14),0,1)
  const target=p.total*pct
  preview.hidden=false
  preview.style.left=pvClamp(pct*bounds.width,preview.offsetWidth/2,bounds.width-preview.offsetWidth/2)+'px'
  $('span',preview).textContent=[hms(target),pvChapterAt(p,target)?.name].filter(Boolean).join(' · ')
 }
 bar.onpointerleave=()=>{preview.hidden=true}
 const volume=$('#volume',cinema)
 volume.oninput=()=>{
  volume.style.setProperty('--pct',volume.value+'%')
  pvVolume(volume.valueAsNumber,false,false)
 }
 volume.onchange=persist
 if(p.loading)pvShowStatus(p,p.request.external?'正在打开外部播放器':'正在准备播放')
 else pvActivate(p)
}
function pvActivate(p){
 if(playing!==p)return
 cinema.classList.remove('pvBlocked')
 $('.pvStage',cinema).inert=false
 $('#pvStatus',cinema).hidden=true
 place(cinema)
 updatePlayer()
 wake()
}
function wake(){
 clearTimeout(idleTimer)
 cinema.classList.remove('idle')
 if(!pvUsable(playing)||modal||playing.paused)return
 idleTimer=setTimeout(()=>{
  if(!pvUsable(playing)||modal||playing.paused||playing.scrubbing||$('.controller:hover,.videoTop:hover',cinema))return
  if(document.body.classList.contains('byKey')&&document.activeElement?.closest('.controller,.videoTop'))return
  cinema.classList.add('idle')
 },4000)
}
function pvSkipPrompt(p){
 const holder=$('#pvSkip',cinema)
 const remaining=p.total&&p.observed?Math.ceil(p.total-p.pos):Infinity
 const next=p.next&&remaining<=pvCountdown()&&!p.cancelNext
 const chapter=pvCanSeek(p)&&pvSkipChapter(p)
 const kind=next?'next':chapter?chapter.type+chapter.time:''
 if(holder.dataset.kind!==kind){
  holder.dataset.kind=kind
  if(next){
   const still=!prefs.hideSpoilers&&epPic(p.m.id,p.next.e,p.next.season)
   holder.innerHTML=`<button class="pvUpNext" data-act="next" aria-label="播放下一集">${still?img(still):''}
    <span><small></small><b>${esc(pvEpisodeTitle(p.next.season,p.next.e))}</b></span>${icon('skip-forward')}</button>`+
    round('pv:cancelNext','x',prefs.autoplay?'取消自动连播':'关闭下一集提示')
  }else holder.innerHTML=chapter?pill('pv:goto:'+chapter.end,'chevrons-right',chapter.type==='intro'?'跳过片头':'跳过片尾'):''
 }
 if(next)$('small',holder).textContent=prefs.autoplay?'下一集 · '+Math.max(0,remaining)+' 秒':'下一集'
}
function updateTime(){
 const p=playing
 if(!pvUsable(p))return
 const input=$('#seek',cinema)
 const time=pvMediaTime(p.pos),duration=pvMediaTime(p.total)
 const seekable=pvCanSeek(p)
 input.disabled=!seekable
 $('.pvClock',cinema).disabled=!seekable
 if(!p.scrubbing){
  input.max=p.total||1
  input.value=p.pos??0
  input.style.setProperty('--pct',(p.total?pvClamp(p.pos/p.total,0,1)*100:0)+'%')
  input.setAttribute('aria-valuetext',time+' / '+duration)
  $('#clock',cinema).textContent=time
 }
 $('#pvDuration',cinema).textContent=duration
 const chapter=$('.pvChapterName',cinema),name=pvChapterAt(p)?.name
 chapter.hidden=!name
 if(name)$('span',chapter).textContent=name
 const markers=$('.pvMarkers',cinema)
 if(markers.timeline!==p.chapters||markers.duration!==p.total){
  markers.timeline=p.chapters
  markers.duration=p.total
  markers.innerHTML=p.total?p.chapters.filter(c=>c.time>0&&c.time<p.total).map(c=>
   `<i style="left:${c.time/p.total*100}%"></i>`).join(''):''
 }
 pvSkipPrompt(p)
}
function updatePlayer(){
 const p=playing
 if(!pvUsable(p))return
 function tool(action,name,label){
  const el=$('[data-act="'+action+'"]',cinema)
  if(el.dataset.glyph!==name){
   el.dataset.glyph=name
   el.innerHTML=icon(name)
   el.removeAttribute('title')
   el.setAttribute('aria-label',label)
   el.dataset.tip=label
  }
 }
 tool('pause',p.paused?'play':'pause',p.paused?'继续播放':'暂停')
 tool('full',p.fullscreen?'minimize':'maximize',p.fullscreen?'退出全屏':'全屏')
 tool('mute',p.muted?'volume-x':p.volume<=50?'volume-1':'volume-2',p.muted?'取消静音':'静音')
 const quality=$('#quality',cinema)
 quality.textContent=pvQuality(p)
 quality.hidden=!quality.textContent
 $('#pvProvider',cinema).textContent=pvSourceLabel(p.source)
 $('#rate',cinema).textContent=p.speed+'×'
 $('#pvBuffer',cinema).hidden=!p.buffering||p.paused
 $('[data-act="subtitles"]',cinema).classList.toggle('pvOn',!!pvSelected(p,'sub'))
 const volume=$('#volume',cinema)
 if(!p.controls.has('volume')&&!volume.matches(':active')){
  volume.value=p.volume
  volume.style.setProperty('--pct',(p.muted?0:p.volume)+'%')
 }
 for(const el of $$('.pvSkip',cinema)){
  const step=pvStep(),label=(+el.dataset.direction<0?'快退':'快进')+step+' 秒'
  el.disabled=!pvCanSeek(p)
  el.dataset.tip=label
  el.setAttribute('aria-label',label)
  $('em',el).textContent=step
 }
 const hud=$('#pvHud',cinema)
 hud.hidden=!p.hud
 if(p.hud){
  const audio=pvSelected(p,'audio')
  hud.textContent=[pvSourceLabel(p.source),[pvQuality(p),p.videoCodec].filter(Boolean).join(' · '),
   audio&&[pvTrackName(audio),pvTrackMeta(audio)].filter(Boolean).join(' · '),p.speed+'×'].filter(Boolean).join('\n')
 }
 updateTime()
}
function pause(){
 const p=playing
 if(!p)return
 if(p.ended){startPlayback({...p.request,resume:false});return}
 pvSend('toggle')
 wake()
}
function pvSeekTo(target){
 const p=playing
 if(!pvCanSeek(p)||!Number.isFinite(target)){if(p)note('当前视频暂不支持跳转');return}
 const position=pvClamp(target,0,p.total)
 p.pendingPosition=position
 p.seekUntil=Date.now()+2500
 pvLatest(p,'seek','seek',{position})
 wake()
}
function seek(delta){
 const p=playing
 if(!pvCanSeek(p)||!p.observed){if(p)note('当前视频暂不支持跳转');return}
 const base=Date.now()<=p.seekUntil&&p.pendingPosition!=null?p.pendingPosition:p.pos
 pvSeekTo(base+delta)
}
function pvVolume(value,muted,save=true){
 const p=playing
 if(!pvUsable(p))return
 const volume=pvClamp(Math.round(value),0,100)
 prefs.vol=volume
 if(save)persist()
 pvLatest(p,'volume','volume',{volume,muted}).then(()=>{
  if(playing===p&&!p.controls.has('volume'))updatePlayer()
 })
}
function adjustVolume(delta){
 const p=playing
 if(!pvUsable(p))return
 pvVolume((p.controls.get('volume')?.volume??p.volume)+delta,false)
 note('音量 '+prefs.vol+'%')
 wake()
}
async function fullscreen(){
 const p=playing
 if(!p||p.changingWindow)return
 p.changingWindow=true
 try{
  const result=await rpc('system.fullscreen')
  if(p===playing){p.fullscreen=!!result.fullscreen;updatePlayer();wake()}
 }catch(error){
  if(playing===p)note(pvMessage(error,'无法切换全屏'))
 }finally{p.changingWindow=false}
}

function handlePlayer(action,el){
 const p=playing
 const [prefix,name,a,b]=action.split(':')
 if(prefix!=='pv'&&!['speed','rate','captionStyle','pause','leave','full','mute','volume','skip','episodes','next','subtitles','file'].includes(prefix))return false
 const key=prefix==='pv'?name:prefix
 const x=prefix==='pv'?a:name
 if(prefix!=='pv'&&!['speed','rate','captionStyle'].includes(key)&&!p)return false
 switch(key){
 case 'pause':pause();break
 case 'leave':exitPlayer();break
 case 'full':fullscreen();break
 case 'mute':{
  const pending=p.controls.get('volume')
  pvVolume(pending?.volume??p.volume,!(pending?.muted??p.muted))
  break
 }
 case 'volume':adjustVolume(+x);break
 case 'skip':seek(Number(x)*pvStep());break
 case 'episodes':episodeMenu();break
 case 'episode':pvEpisodePick(+x,+b);break
 case 'season':episodeMenu(+x);break
 case 'next':nextEpisode();break
 case 'cancelNext':p.cancelNext=true;updatePlayer();break
 case 'change':pvChange();break
 case 'dismiss':pvDismiss();break
 case 'retry':if(p?.error)startPlayback(p.request);break
 case 'internal':if(p?.error)startPlayback({...p.request,external:false});break
 case 'replay':if(p?.ended)startPlayback({...p.request,resume:false});break
 case 'speed':chooseSpeed();break
 case 'rate':
  if(!pvSpeeds.includes(+x))return true
  if(p)pvSend('speed',{speed:+x})
  else{prefs.speed=+x;persist()}
  pvFinish()
  if(!p&&view.page==='settings')redrawAt(document.activeElement)
  break
 case 'aspectMenu':aspectMenu();break
 case 'aspect':{
  const ratio=action.slice('pv:aspect:'.length)
  if(!pvAspects.some(([mode])=>mode===ratio))return true
  prefs.aspect=ratio
  persist()
  pvOption('aspect',ratio)
  pvFinish()
  break
 }
 case 'audioMenu':audioMenu();break
 case 'mix':
  if(!pvMixes.some(([mode])=>mode===x))return true
  prefs.mix=x
  persist()
  pvOption('mix',x)
  pvFinish()
  break
 case 'subtitles':subtitleMenu();break
 case 'file':pvChooseSubtitle();break
 case 'track':pvChooseTrack(x,b);break
 case 'search':pvFindSubtitles(x==='reference');break
 case 'download':pvDownloadSubtitle(+x);break
 case 'timing':pvTimingMenu();break
 case 'references':pvReferenceMenu();break
 case 'align':pvAutoAlign();break
 case 'reference':pvAutoAlign(+x);break
 case 'undo':if(p.subUndo)pvAlign('sub.undo',{undo:p.subUndo});break
 case 'cues':pvDialogueMenu();break
 case 'line':
  if(p.cueFrame?.ticket===p.subtitleTicket)pvAlign('sub.line',{position:p.cueFrame.position,index:+x})
  break
 case 'captionStyle':
 case 'style':subtitleStyleMenu();break
 case 'swatch':
  pvSetStyle({[x]:pvColorOptions[+b][0]})
  pvRefreshPanel(subtitleStyleMenu,el)
  break
 case 'resetStyle':
  pvSetStyle(pvStyleDefaults)
  subtitleStyleMenu()
  break
 case 'toggle':pvToggleOption(x,el);break
 case 'adjust':{
  const input=$('#pv-'+x,overlay)
  if(input)pvSetRange(input,input.valueAsNumber+Number(input.step)*Number(b))
  break
 }
 case 'reset':
  for(const prop of x==='colors'?['brightness','contrast','saturation']:[x]){
   const input=$('#pv-'+prop,overlay)
   if(input)pvSetRange(input,0)
  }
  break
 case 'jump':jumpMenu();break
 case 'chapters':chapterMenu();break
 case 'restart':case 'goto':
  pvSeekTo(key==='restart'?0:+x)
  pvFinish()
  break
 case 'more':moreMenu();break
 case 'info':pvInfo();break
 case 'options':pvOptions();break
 case 'video':pvVideoMenu();break
 case 'step':
  if(!pvSteps.includes(+x))return true
  prefs.seekSeconds=+x
  persist()
  pvRefreshPanel(pvOptions,el)
  updatePlayer()
  break
 case 'external':pvExternal();break
 case 'externalOK':if(pvCanExternal(p.source))startPlayback({...p.request,external:true,resume:true});break
 default:return false
 }
 return true
}

const pvBackground=event=>pvUsable(playing)&&!modal&&!event.target.closest('button,input,.controller,.videoTop,#pvSkip,#pvStatus')
cinema.addEventListener('pointermove',wake)
cinema.addEventListener('pointerdown',wake)
cinema.addEventListener('focusin',wake)
cinema.addEventListener('click',event=>{
 clearTimeout(videoClick)
 if(!pvBackground(event)||event.detail>1)return
 const p=playing
 videoClick=setTimeout(()=>{if(playing===p&&!modal)pause()},220)
})
cinema.addEventListener('dblclick',event=>{
 if(!pvBackground(event))return
 clearTimeout(videoClick)
 fullscreen()
})
cinema.addEventListener('contextmenu',event=>{
 event.preventDefault()
 if(pvBackground(event))moreMenu()
})
cinema.addEventListener('wheel',event=>{
 if(!pvUsable(playing)||modal||event.ctrlKey||!event.deltaY)return
 event.preventDefault()
 adjustVolume(event.deltaY<0?5:-5)
},{passive:false})
