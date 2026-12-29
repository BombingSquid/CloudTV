'use strict'
const namesOf=m=>[m.director,...m.cast.map(c=>c.name)].filter(Boolean)
const personPhoto=name=>Object.values(byId).flatMap(m=>m.cast).find(c=>c.name===name&&c.photo)?.photo
const portrait=name=>personPhoto(name)?img(personPhoto(name)):icon('user-round')
function openPerson(name,id,photo){go('person',{name,personId:id,photo})}
function person(){
 return act('back','arrow-left','返回','back')+`<header class="filmBio"><span>${view.photo?img(view.photo):portrait(view.name)}</span><div><h1>${esc(view.name)}</h1><p>代表作品</p></div></header><div id="works"><div class="loadingLine"></div></div>`
}
async function mountPerson(){
 const area=$('#works'),name=view.name
 let ids=Object.keys(byId).filter(id=>namesOf(byId[id]).includes(name))
 try{
  const result=await rpc('catalog.person',{name,id:view.personId})
  ids=[...new Set([...ids,...register(result.items)])]
  area.innerHTML=grid(ids)
 }catch(e){area.innerHTML=act('retryPerson','refresh-cw','重新加载','minor')+grid(ids)}
}
function actor(name,who,photo){
 return `<button data-act="person:${encodeURIComponent(name)}" title="${esc(name)}"><span>${photo?img(photo):portrait(name)}</span><b>${esc(name)}</b><small>${esc(who||'演员')}</small></button>`
}
function details(id){
 const m=byId[id],s=currentSeason(id),record=active(id)
 const current=record&&record[3]===s?record[1]:0
 const eps=epData(id,s)
 const bar=`<div class="episodeBar">${act('seasons:'+id,'',(s?'第 '+s+' 季':'特别篇')+icon('chevron-down'),'minor','选择季')}<span>共 ${eps.length} 集</span>
 ${act('jumpEp:'+id,'list-ordered','选集','minor')}${act('seasonOptions:'+id,'ellipsis','','tool','本季操作')}</div>`
 const cards=eps.map(e=>{
  const n=e.episode,done=isWatched(id,n,s),now=current===n
  const pos=prefs.positions[[id,s,n].join(':')],percent=pos?.duration?100*pos.position/pos.duration:now?record[2]:0
  const label=[e.minutes?e.minutes+' 分钟':'',now?'上次观看':done?'已看':e.date].filter(Boolean).join(' · ')
  const hidden=prefs.hideSpoilers&&!done&&!now
  return `<button data-act="episode:${id}:${n}:${s}" data-item="${id}" data-ep="${n}" class="tile ${now?'chosen':''}" aria-label="第 ${n} 集 ${hidden?'':esc(e.name)}">
  <span class="art ${hidden?'spoiler':''}">${img(epPic(id,n,s))}<span class="remain">第 ${n} 集</span>
  ${done?watchedBadge():''}${percent&&prefs.showProgress?`<span class="progress"><i style="width:${Math.min(percent,100)}%"></i></span>`:''}
  <span class="tileHover"><span>${icon('play')}</span></span><span class="tile-tools" data-tools="${id}" title="单集操作">${icon('ellipsis')}</span></span>
  <span class="under">${hidden?'第 '+n+' 集':esc(e.name)}</span><span class="sub">${esc(label)}</span></button>`
 }).join('')
 const episodes=cards?shelf('',[],'episodes','',cards).replace('<h2></h2>',bar):''
 const people=(m.director?actor(m.director,'导演'):'')+m.cast.map(p=>actor(p.name,p.character,p.photo)).join('')
 const peopleRow=people&&prefs.showCast?`<section class="castShelf"><h2>演职人员</h2><div class="castRow">${people}</div></section>`:''
 const similar=Object.values(byId).filter(c=>c.tv===m.tv&&c.id!==id&&c.poster&&c.genre&&m.genre.split(' / ').some(g=>c.genre.includes(g))).slice(0,18).map(c=>c.id)
 const status=m.loaded?(m.tv&&!cards?'暂无剧集资料':''):'正在加载影片资料…'
 return `<section class="hero">${spotlight(m,true)}</section><div id="detailStatus">${status}</div>`+
 episodes+peopleRow+`<section class="detailInfo"><h2>关于《${esc(m.name)}》</h2><p>${esc(m.desc)}</p>
 <p>${esc([m.country,m.language,m.status].filter(Boolean).join(' · '))}</p><div class="infoActions">
 ${act('lists:'+id,'list-plus','管理片单','minor')}${act('watched:'+id,'circle-check',isWatched(id)?'标记为未看':'标记为已看','minor')}
 ${cards?act('random:'+id,'shuffle','随机播放一集','minor'):''}</div></section>`+
 (prefs.showRelated?shelf(m.tv?'相似剧集':'更多类似影片',similar,'',''):'')
}
async function mountDetails(force=false){
 const id=view.id,m=byId[id],status=$('#detailStatus')
 if(!force&&m.loaded&&Date.now()-m.loaded<1800000)return
 try{
  await ensureDetails(id,force)
  if(view.page!=='detail'||view.id!==id||!status.isConnected)return
  const state=capture()
  view=state;display(true)
  if(!state.scrolls?.[0])$('.episodes .chosen')?.scrollIntoView({block:'nearest',inline:'center'})
  if(prefs.saved[id])persist()
 }catch(e){
  status.innerHTML=act('reloadDetails','refresh-cw','加载失败，重试','minor')+' '+esc(e.message)
 }
}
function seasonRows(id,s){
 return row('lib:season:'+id+':'+s,'list-checks',libSeasonWatched(id,s)?'标记本季未看':'标记本季已看')+
 (seasonsFor(id).some(n=>n>0&&n<s)?row('lib:previous:'+id+':'+s,'check-check','标记之前各季已看'):'')
}
function context(id,ep=0){
 const m=byId[id],s=currentSeason(id),done=isWatched(id,ep,s),r=active(id)
 if(ep){
  const e=episodeInfo(id,ep)
  if(!e)return
  sheet(fmtEp(ep,s),`<div class="epSummary">${img(epPic(id,ep,s))}<h3>${esc(e.name)}</h3><p class="hint">${esc(e.desc||m.desc)}</p></div>`+
   row('episode:'+id+':'+ep+':'+s,'play','播放本集')+row('download:'+id+':'+ep+':'+s,'download','下载本集')+
   row('watched:'+id+':'+ep,'circle-check',done?'标记本集未看':'标记本集已看')+
   (ep>1?row('lib:before:'+id+':'+ep+':'+s,'list-checks','标记前面集数已看'):'')+seasonRows(id,s),'side')
  return
 }
 const file=m.type==='local'
 sheet(m.name,(file||view.page==='detail'&&id===view.id?'':row('detail:'+id,'info','查看详情'))+
 (r?row('resume:'+id,'play','继续播放')+row('restart:'+id,'rotate-ccw','从头播放'):'')+
 (file?row('play:'+id,'play','打开文件'):row('sources:'+id,'list-video','选择片源')+row('download:'+id,'download','下载到本机'))+
 row('like:'+id,liked(id)?'check':'plus',liked(id)?'移出我的片单':'加入我的片单')+
 row('lists:'+id,'list-plus','管理片单')+serviceTrackerRow(m)+
 (m.tv?row('lib:follow:'+id,'bell',libFollowing(id)?'取消追剧':'追剧')+row('random:'+id,'shuffle','随机播放一集'):'')+
 row('watched:'+id,'circle-check',done?'标记为未看':'标记为已看')+
 (r?row('forget:'+id,'history','移除观看记录'):''),'small')
}
function runTitle(id,episode=1,season=currentSeason(id),resume=true,auto=false){
 const m=byId[id]
 if(m.type==='local')return startPlayback({media:m,source:{ticket:id,provider:'file',name:m.name},resume,external:prefs.player==='external'})
 chooseSource(id,'play',episode,season,resume,auto||prefs.autoSource)
}
async function detailAction(action,el){
 const [a,x,y,z]=action.split(':'),m=byId[x]
 if(a==='detail'){
  if(view.page==='search')saveSearch()
  if(m.type==='local')runTitle(x)
  else go('detail',{id:x},el)
  return
 }
 if(m?.tv&&!m.loaded&&['watched','random','sources','download','pickEpisodes'].includes(a)){
  const before=view,dialog=modal
  await ensureDetails(x)
  if(view!==before||dialog!==modal)return
 }
 const s=currentSeason(x),eps=epData(x,s)
 switch(a){
 case 'pickEpisodes':
  if(view.page!=='detail'){go('detail',{id:x},el);break}
  if(!eps.length){note('暂时没有可用的剧集');break}
  aim($('.episodes .chosen')||$('.episodes .tile'));break
 case 'seasons':sheet('选择季',seasonsFor(x).map(n=>row('season:'+x+':'+n,'list-video',(n?'第 '+n+' 季':'特别篇')+'　'+episodeNumbers(x,n).length+' 集'+(libSeasonWatched(x,n)?' · 已看':''),n===s)).join(''),'small','.active');break
 case 'season':selectSeason(x,+y);persist();hideSheet();redrawAt(document.activeElement);$('.episodes').scrollLeft=0;break
 case 'seasonOptions':sheet(s?'第 '+s+' 季':'特别篇',seasonRows(x,s)+row('random:'+x,'shuffle','随机播放一集')+row('jumpEp:'+x,'list-video','查看全部剧集'),'small');break
 case 'jumpEp':sheet('选集',eps.map(e=>row('goEp:'+x+':'+e.episode,'',mark(e.episode)+'　'+e.name,isWatched(x,e.episode))).join(''),'side');break
 case 'goEp':hideSheet();document.body.classList.add('byKey');aim($('.episodes [data-ep="'+y+'"]'));break
 case 'random':if(eps.length)runTitle(x,eps[Math.floor(Math.random()*eps.length)].episode);else note('暂无剧集');break
 case 'play':runTitle(x,1,s,false);break
 case 'episode':runTitle(x,+y,+z,prefs.autoResume);break
 case 'resume':case 'restart':{
  const r=active(x)
  runTitle(x,r?.[1]||1,r?.[3]??1,a==='resume'&&prefs.autoResume,true);break
 }
 case 'sources':case 'download':if(m.tv&&!eps.length){note('暂无剧集');break}
  chooseSource(x,a==='sources'?'play':'download',+y||0,z==null?s:+z);break
 case 'watched':{
  const seen=toggleWatched(x,+y||0);persist();hideSheet();redrawAt(document.activeElement)
  note(seen?'已标记为已看':'已标记为未看');break
 }
 }
}
