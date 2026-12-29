'use strict'
const mdLanguages={zh:'简体中文','zh-TW':'繁體中文',en:'English',ja:'日本語',ko:'한국어',fr:'Français',de:'Deutsch',es:'Español',it:'Italiano',pt:'Português'}
const mdProviders={imdb:'IMDb',trakt:'Trakt',tmdb:'TMDB',tomatoes:'烂番茄',audience:'观众评分',letterboxd:'Letterboxd',metacritic:'Metacritic',mal:'MyAnimeList'}
const mdScores=new Map()

function metadataOptions(){
 const cfg=prefs.tmdb||{}
 return {language:Object.hasOwn(mdLanguages,cfg.language)?cfg.language:'zh',useBasicInfo:cfg.useBasicInfo!==false,useArtwork:cfg.useArtwork!==false}
}
function mdRatingsPrefs(){
 const cfg=prefs.mdbList||{}
 const order=Array.isArray(cfg.order)?cfg.order:[]
 const valid=k=>typeof k==='string'&&Object.hasOwn(mdProviders,k)
 const sources=[...new Set([...order.filter(valid),...Object.keys(mdProviders)])]
 const hidden=Array.isArray(cfg.hidden)?[...new Set(cfg.hidden.filter(valid))]:[]
 return {enabled:!!cfg.enabled,showOnHero:!!cfg.showOnHero,order:sources,hidden}
}
function metadataSettings(){
 const options=metadataOptions(),ratings=mdRatingsPrefs()
 return prefGroup('影视资料',
  prefRow('meta:language','languages','TMDB 详情语言','片库默认使用简体中文，打开详情时优先读取所选语言的资料',mdLanguages[options.language])+
  (options.language==='zh'?'':prefRow('meta:useBasicInfo','clapperboard','优先使用所选语言的资料','片名、简介、演职人员和分集介绍缺少翻译时保留中文版','',options.useBasicInfo)+
   prefRow('meta:useArtwork','image','优先使用所选语言的图片','包括海报、背景图和剧照，缺少图片时保留中文版','',options.useArtwork))+
  prefRow('meta:ratings','star','MDBList 评分','设置详情与首页的外部评分来源和显示顺序',ratings.enabled?'已开启':'已关闭'))
}
function mdSaveOptions(options,action){
 if(!options.useBasicInfo&&!options.useArtwork){note('请至少保留一项，或将详情语言改回简体中文');return}
 prefs.tmdb=options
 // Loaded details are tied to the language and artwork choices; bare catalogue rows are not.
 if(detailRequests.size)cancelRpc('catalog.details')
 for(const m of Object.values(byId))if(m.metaLanguage)delete m.loaded
 persist()
 redrawAt(document.activeElement,action)
}

function mdSwitch(key,label,checked,hint=''){
 return `<button data-act="meta:toggle:${key}" class="svc-line" role="switch" aria-checked="${checked}"><span>${esc(label)}${hint?'<small>'+esc(hint)+'</small>':''}</span><i class="svc-switch"></i></button>`
}
function mdRatingsSheet(focus=''){
 const cfg=mdRatingsPrefs(),connected=!!svcState().mdblist
 const rows=cfg.order.map((k,index)=>{
  const move=(step,ico,verb,disabled)=>act('meta:move:'+k+':'+step,ico,'','tool',verb+mdProviders[k],disabled?'disabled':'')
  return `<div class="md-provider">${mdSwitch(k,mdProviders[k],!cfg.hidden.includes(k))}
   ${move(-1,'chevron-up','上移',index===0)}${move(1,'chevron-down','下移',index===cfg.order.length-1)}</div>`
 }).join('')
 const toggle=mdSwitch('enabled','启用 MDBList 评分',cfg.enabled,'读取评分时会向 MDBList 发送当前影片的 IMDb 或 TMDB 编号。')
 const connection=connected?'':row('svc:open:mdblist','link','连接 MDBList')
 const controls=connected||cfg.enabled?svcGroup('',toggle+(cfg.enabled?mdSwitch('showOnHero','在首页焦点图显示',cfg.showOnHero,prefs.showScore?'':'需同时开启首页的「显示影片评分」'):'')):''
 const content=connected?'':svcInfo('请先连接 MDBList。评分和媒体库片单共用同一个账户。')
 sheet('MDBList 评分',content+connection+controls+(cfg.enabled?svcGroup('评分来源与显示顺序',rows):''),'svc-sheet',focus?'[data-act="'+focus+'"]':'')
}
function mdChangeRatings(cmd,key,delta){
 const cfg=mdRatingsPrefs(),index=cfg.order.indexOf(key)
 if(cmd==='move'){
  const next=index+delta
  if(index<0||Math.abs(delta)!==1||next<0||next>=cfg.order.length)return
  cfg.order.splice(next,0,...cfg.order.splice(index,1))
 }else if(key==='showOnHero'||key==='enabled'){
  cfg[key]=!cfg[key]
  if(!cfg.enabled)mdScores.clear()
 }else if(index>=0){
  if(cfg.hidden.includes(key))cfg.hidden=cfg.hidden.filter(k=>k!==key)
  else if(cfg.hidden.length<cfg.order.length-1)cfg.hidden.push(key)
  else{note('请至少保留一个评分来源，或关闭 MDBList 评分');return}
 }else return
 prefs.mdbList=cfg
 persist()
 const value=$('[data-act="meta:ratings"] .value',main)
 if(value)value.innerHTML=(cfg.enabled?'已开启':'已关闭')+icon('chevron-right')
 const atEdge=delta<0?index===1:index===cfg.order.length-2
 mdRatingsSheet(cmd==='move'&&!atEdge?'meta:move:'+key+':'+delta:'meta:toggle:'+key)
}

function mdScoreChips(data){
 const cfg=mdRatingsPrefs()
 return cfg.order.filter(k=>!cfg.hidden.includes(k)&&Number.isFinite(data.ratings[k])).map(k=>{
  const n=data.ratings[k],certified=data.certified.includes(k)
  const pct=['tomatoes','audience','trakt'].includes(k)||k==='tmdb'&&n>10
  const value=pct?n+'%':['imdb','tmdb','letterboxd'].includes(k)?n.toFixed(1):String(n)
  const label=mdProviders[k]+' '+value+(certified?' · '+(k==='tomatoes'?'新鲜认证':'观众认证'):'')
  return `<span class="md-chip" data-source="${k}" title="${esc(label)}"><span>${mdProviders[k]}</span><b>${esc(value)}</b>${certified?icon('check'):''}</span>`
 }).join('')
}
async function mdFetch(m,detail){
 const target=$('[data-md-title="'+m.id+'"]',main)
 if(!target)return
 try{
  const account=await loadServices()
  if(!target.isConnected||!account.mdblist||!mdRatingsPrefs().enabled)return
  let entry=mdScores.get(m.id)
  if(!entry||entry.until<Date.now()||entry.account!==account){
   entry={account,until:Date.now()+1800000}
   entry.request=rpc('svc.ratings',{id:m.id,imdbId:m.imdbId||''}).then(data=>entry.data=data)
   mdScores.set(m.id,entry)
   if(mdScores.size>200)mdScores.delete(mdScores.keys().next().value)
  }
  const data=await entry.request
  if(target.isConnected&&svcState()===account&&mdRatingsPrefs().enabled)target.innerHTML=mdScoreChips(data)
 }catch(e){
  mdScores.delete(m.id)
  if(target.isConnected&&detail&&e.code!=='cancelled')target.innerHTML=act('meta:retry:'+m.id,'refresh-cw','重试加载外部评分','dc-soft')
 }
}
function metadataRatings(m,detail){
 const cfg=mdRatingsPrefs()
 if(!cfg.enabled||!detail&&(!cfg.showOnHero||!prefs.showScore)||!/^([ms])_(tmdb_[0-9]{1,12}|tt[0-9]{1,12})$/.test(m.id))return ''
 const entry=mdScores.get(m.id)
 const cached=entry?.account===svcState()&&entry.until>Date.now()&&entry.data
 if(!cached)queueMicrotask(()=>mdFetch(m,detail))
 return `<div class="md-scores" data-md-title="${esc(m.id)}" role="group" aria-label="MDBList 评分">${cached?mdScoreChips(cached):''}</div>`
}

function handleMetadata(action,el){
 const [prefix,cmd,key,step]=action.split(':')
 if(prefix!=='meta')return false
 const options=metadataOptions()
 switch(cmd){
  case 'language':
   sheet('TMDB 详情语言',Object.entries(mdLanguages).map(([code,name])=>row('meta:locale:'+code,'',name,code===options.language)).join(''),'small','.active')
   break
  case 'locale':
   if(!Object.hasOwn(mdLanguages,key))return false
   hideSheet()
   if(options.language!==key)mdSaveOptions({...options,language:key},'meta:language')
   break
  case 'useBasicInfo':case 'useArtwork':mdSaveOptions({...options,[cmd]:!options[cmd]},action);break
  case 'ratings':mdRatingsSheet();break
  case 'toggle':case 'move':mdChangeRatings(cmd,key,Number(step));break
  case 'retry':
   if(byId[key]){el.disabled=true;el.textContent='正在加载评分…';mdFetch(byId[key],true)}
   break
  default:return false
 }
 return true
}
