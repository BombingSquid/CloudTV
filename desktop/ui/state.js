'use strict'
let local, prefs=startingPrefs()
const byId=Object.create(null), detailRequests=new Map()
const activeProfile=()=>local.profiles.find(p=>p.id===local.active)
function startingPrefs(){
 return {
  likes:[],activity:[],following:[],watched:[],lists:[],positions:{},seasons:{},bindings:{},saved:{},
  motion:true,history:true,autoplay:true,vol:70,seekSeconds:10,speed:1,aspect:'fit',
  audioLanguage:'original',subtitleLanguage:'off',subStyle:{},nightMode:false,skipIntro:false,skipCredits:false,
  player:'mpv',p2p:false,drive:'auto',only:false,basic:false,
  layout:'modern',poster:'land',theme:'black',density:'standard',showHero:true,showScore:true,
  showChineseMovies:true,showChineseShows:true,showRecentMovies:true,showRecentShows:true,showProgress:true,
  showTitle:true,hideSpoilers:false,showCast:true,showRelated:true,showContinue:true,showLikes:true,
  showMovies:true,showShows:true,showPicks:true,showNext:true,showClock:false,showSummary:true,
  autoSlide:false,showRank:true,details:'full',autoSource:false,seekPreview:true,rememberSource:true,
  preferredQuality:'auto',autoSub:true,subBackup:'en',skipDelay:10,autoResume:true,mix:'auto',hw:true
 }
}
function register(items){
 const result=[]
 for(const m of items){
  if(!m||!/^[a-zA-Z0-9_-]{1,120}$/.test(m.id)||!m.name)continue
  const old=byId[m.id]
  if(old?.loaded&&!m.loaded&&old.metaLanguage&&old.metaLanguage!=='zh'){
   result.push(m.id)
   continue
  }
  const card={poster:'',bg:'',still:'',desc:'',en:'',genre:'',score:'',director:'',duration:0,cast:[],seasons:{},year:'',...old}
  for(const [k,v] of Object.entries(m)){
   if(v==null||k==='__proto__')continue
   if(old&&(!v||k==='cast'&&!v.length||k==='seasons'&&!Object.keys(v).length))continue
   card[k]=v
  }
  byId[m.id]=card
  result.push(m.id)
 }
 return result
}
const active=id=>prefs.activity.find(r=>r[0]===id),liked=id=>prefs.likes.includes(id)
function rememberCards(){
 const ids=new Set([...prefs.likes,...prefs.activity.map(a=>a[0]),...prefs.following,
  ...prefs.watched.map(k=>k.split(':')[0]),...prefs.lists.flatMap(l=>l.ids)])
 prefs.saved=Object.fromEntries([...ids].filter(id=>byId[id]&&!byId[id].serviceId).map(id=>[id,byId[id]]))
}
let saving=null,dirty=false
function persist(){
 dirty=true
 if(!saving)saving=flush().finally(()=>saving=null)
 return saving
}
async function flush(){
 while(dirty){
  dirty=false
  rememberCards()
  try{await rpc('state.save',local)}
  catch(e){note('保存失败，'+e.message);return false}
 }
 return true
}
async function switchProfile(key){
 if(playing||key===local.active){hideSheet();return}
 if(!await persist())return
 sheet('正在切换个人资料','<p class="hint">正在保存当前资料并关闭连接。</p>','small')
 try{await rpc('state.switch',{...local,active:key})}
 catch(e){hideSheet();note(e.message)}
}
function ensureDetails(id,force=false){
 const m=byId[id]
 if(!m)return Promise.reject(new Error('找不到影片资料'))
 if(m.type==='local'||!force&&m.loaded&&Date.now()-m.loaded<1800000)return Promise.resolve(m)
 if(!detailRequests.has(id)){
  const request=rpc('catalog.details',{id,...metadataOptions()}).then(data=>{
   register([{...data,loaded:Date.now()}])
   return byId[id]
  }).finally(()=>detailRequests.delete(id))
  detailRequests.set(id,request)
 }
 return detailRequests.get(id)
}
function seasonsFor(id){return Object.keys(byId[id]?.seasons||{}).map(Number).sort((a,b)=>a-b)}
const seasonCount=id=>seasonsFor(id).length
function currentSeason(id){
 const all=seasonsFor(id),wanted=prefs.seasons[id]??active(id)?.[3]
 return all.includes(wanted)?wanted:all.find(s=>s>0)??all[0]??wanted??1
}
function selectSeason(id,s){if(seasonsFor(id).includes(+s))prefs.seasons[id]=+s}
const epData=(id,s=currentSeason(id))=>byId[id]?.seasons?.[s]||[]
const episodeNumbers=(id,s)=>epData(id,s).map(e=>e.episode)
function episodesFor(id,s){
 const names=[]
 for(const ep of epData(id,s))if(ep.episode>0&&ep.episode<=20000)names[ep.episode-1]=ep.name||'第 '+ep.episode+' 集'
 return names
}
const episodeInfo=(id,e,s)=>epData(id,s).find(v=>v.episode===+e)
const epPic=(id,n,s)=>episodeInfo(id,n,s)?.still||byId[id]?.still||byId[id]?.bg
const fmtEp=(e,s=1)=>`${s?'第 '+s+' 季':'特别篇'} · 第 ${e} 集`
function resumeTime(id,season,episode){
 return prefs.history?prefs.positions[[id,season,episode].join(':')]?.position||0:0
}
function saveActivity(m,s,e,pos,total,source,ended){
 if(!m||!Number.isFinite(pos)||m.serviceId||!prefs.history)return
 s=Number(s??1);e=Number(e||1)
 if(pos<1&&!ended)return
 register([m])
 const key=[m.id,s,e].join(':')
 const percent=total>0?Math.min(99.9,Math.max(0,Math.round(pos/total*1000)/10)):0
 prefs.activity=prefs.activity.filter(a=>a[0]!==m.id)
 if(ended){
  delete prefs.positions[key]
  libMarkWatched(m.id,e,s,true)
 }else{
  prefs.positions[key]={position:pos,duration:total}
  if(source?.provider==='local'&&prefs.rememberSource)prefs.positions[key].download=source.ticket
  prefs.activity.unshift([m.id,e,percent,s,pos,total])
  prefs.activity.length=Math.min(200,prefs.activity.length)
 }
 if(m.tv)selectSeason(m.id,s)
 persist()
}
async function openLocalFile(){
 try{
  const item=await rpc('system.file')
  if(!item)return
  register([item]);runTitle(item.id)
 }catch(e){note(e.message)}
}
