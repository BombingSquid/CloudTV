'use strict'
let heroes=[],collections=[]
const shelves=new Map([
 [1,{title:'本周热门电影',type:'movie',shelf:'tmdb.trending',flag:'showMovies'}],
 [2,{title:'本周热门剧集',type:'series',shelf:'tmdb.trending',flag:'showShows'}],
 [5,{title:'近一年口碑电影',type:'movie',shelf:'tmdb.recent-acclaimed',flag:'showRecentMovies'}],
 [6,{title:'近一年口碑剧集',type:'series',shelf:'tmdb.recent-acclaimed',flag:'showRecentShows'}],
 [7,{title:'华语电影',type:'movie',shelf:'tmdb.language',flag:'showChineseMovies'}],
 [8,{title:'华语剧集',type:'series',shelf:'tmdb.language',flag:'showChineseShows'}]
])
function metadata(m){
 const score=m.score&&prefs.showScore?`<span class="score"><span class="imdb">${esc(m.scoreSource||'评分')}</span>${esc(m.score)}</span>`:''
 const attrs=[score,esc(m.year),runtime(m),esc(m.genre)].filter(Boolean)
 return `<div class="meta">${attrs.join('<i class="sep"></i>')}</div>`
}
const likeButton=m=>round('like:'+m.id,liked(m.id)?'check':'plus',liked(m.id)?'从片单移除':'加入片单')
function spotlight(m,detail){
 const id=m.id,r=active(id),en=(m.en||'').toUpperCase()
 const title=detail&&r?'继续播放':m.tv?'选择剧集':'立即播放'
 const start=detail&&r?'resume:'+id:m.tv?'pickEpisodes:'+id:'play:'+id
 const director=m.director?`导演 <button data-act="person:${encodeURIComponent(m.director)}">${esc(m.director)}</button>`:''
 const seasons=m.tv&&seasonCount(id)?'共 '+seasonCount(id)+' 季':''
 const info=detail&&[director,seasons].filter(Boolean).join(' · ')
 const extra=detail?round('download:'+id,'download','下载到本机')+
  (m.tv?round('lib:follow:'+id,libFollowing(id)?'bell-ring':'bell',libFollowing(id)?'取消追剧':'追剧'):'')+round('context:'+id,'ellipsis','更多操作'):''
 return `<div class="wall">${img(m.bg||m.still||m.poster)}</div><div class="copy">
 ${detail?act('back','arrow-left','返回','back')+'<br>':''}
 <div class="titlemark"><h1 class="${m.name.length>=8?'long':m.name.length>4?'mid':''}">${esc(m.name)}</h1>
 ${en&&en!==m.name.toUpperCase()?`<div class="original ${en.length>16?'wide':''}">${en.length>16?esc(en):[...en].map(letter=>'<span>'+esc(letter)+'</span>').join('')}</div>`:''}</div>
 ${metadata(m)}${metadataRatings(m,detail)}
 ${m.desc&&(detail||prefs.showSummary)?`<p class="summary">${esc(m.desc)}</p>`:''}
 ${info?`<p class="director">${info}</p>`:''}
 <div class="actions">${pill(start,'play',title,true)}${detail?pill('sources:'+id,'list-video','选择片源'):pill('detail:'+id,'info','查看详情')}${likeButton(m)}${extra}</div></div>
 ${!detail&&heroes.length>1?`<div class="heroSwitch" aria-label="切换推荐">${round('hero:prev','chevron-left','上一部推荐')}
 <div class="pagers">${heroes.map((h,i)=>`<button data-act="hero:${i}" aria-current="${i===heroNo}" aria-label="${esc(byId[h].name)}" title="${esc(byId[h].name)}"><i></i></button>`).join('')}</div>${round('hero:next','chevron-right','下一部推荐')}</div>`:''}`
}
function watchedBadge(){return `<span class="watchedBadge" title="已看">${icon('check')}</span>`}
function tile(id,mode='',index=0){
 const m=byId[id],history=mode==='continue',r=active(id)
 if(!m||history&&!r)return ''
 const [,episode,percent,s,,total]=r||[]
 const action=(history||m.type==='local'?'resume:':'detail:')+id
 const still=history&&prefs.poster!=='portrait'?epPic(id,episode,s):m.poster
 const mins=total?total/60:episodeInfo(id,episode,s)?.minutes||m.duration
 const duration=mins?'剩余 '+remaining(Math.max(1,Math.round(mins*(1-percent/100)))):'继续播放'
 const sub=history&&m.tv?(s>1?'S'+s+' · ':'')+'第 '+episode+' 集':!history&&mode!=='rank'?m.year:''
 return `<button data-act="${action}" data-item="${id}" class="tile" aria-label="${history?'继续观看':'查看'}${esc(m.name)} ${esc(sub)}">
 <span class="art">${img(still||m.poster||m.bg)}
 ${!history&&isWatched(id)?watchedBadge():''}
 ${mode==='rank'?`<span class="rank ${index<3?'lead':''}">${mark(index+1)}</span>`:''}
 ${history?`<span class="remain">${duration}</span>${prefs.showProgress?`<span class="progress"><i style="width:${Number(percent)}%"></i></span>`:''}`:''}
 <span class="tileHover"><span>${icon(history?'play':'info')}</span></span>
 <span class="tile-tools" data-tools="${id}" title="更多操作">${icon('ellipsis')}</span></span>
 <span class="under" ${history||prefs.showTitle?'':'hidden'}><b>${esc(m.name)}</b>${sub?`<span class="sub">${esc(sub)}</span>`:''}</span></button>`
}
function homeSections(){
 const rows=[]
 for(const [index,group] of shelves)rows[index]=[group.title,group.ids||[],index<=2&&prefs.showRank?'rank':'','browse:'+index,group.flag]
 rows[0]=['继续观看',prefs.activity.map(a=>a[0]),'continue','history','showContinue']
 rows[3]=['接下来观看',prefs.following.filter(id=>!active(id)&&byId[id]&&!isWatched(id)),'','library','showNext']
 rows[4]=['精选片单',[],'pick','featured','showPicks']
 rows[9]=['我的片单',prefs.likes,'','library','showLikes']
 return rows
}
function rowHTML(i){
 const [name,ids,mode,action,flag]=homeSections()[i]
 if(!prefs[flag])return ''
 if(i===4)return shelf(name,[],'episodes',action,collections.map(c=>`<button class="tile curTile" data-act="picks:${esc(c.id)}"><span class="art">${img(c.cover)}<b>${esc(c.title)}</b></span></button>`).join(''))
 const feed=shelves.get(i)
 if(feed&&!ids.length)return `<section class="shelf waiting"><h2>${name}</h2>${feed.error?act('reloadRow:'+i,'refresh-cw','加载失败，重试','minor'):'<div class="loadingLine"></div>'}</section>`
 return shelf(name,ids,mode,action)
}
function heroHTML(){
 if(!prefs.showHero)return ''
 if(heroes.length)return `<section class="hero" data-hero>${spotlight(byId[heroes[heroNo]],false)}</section>`
 const failed=shelves.get(1).error
 return `<section class="hero waiting"><div class="copy">${failed?act('reloadHome','refresh-cw','重新加载推荐','minor'):'<div class="loadingLine"></div>正在加载推荐…'}</div></section>`
}
function home(){
 const order=prefs.homeOrder||[0,1,2,3,4,5,6,7,8,9]
 return '<div id="heroSlot">'+heroHTML()+'</div>'+order.map(i=>`<div id="slot${i}">${rowHTML(i)}</div>`).join('')+
 `<div class="editHome">${act('reloadHome','refresh-cw','刷新','minor')}${act('cfg:layout','sliders-horizontal','管理首页','minor')}</div>`
}
function browse(){
 const [name,items,mode]=homeSections()[view.index],feed=shelves.get(view.index)
 return act('back','arrow-left','返回','back')+head(name)+grid(items,mode)+
 (feed.next||feed.error?`<div class="editHome">${act('moreRow:'+view.index,'chevron-down',feed.error?'重新加载':'加载更多','minor')}</div>`:'')
}
function refreshRow(i){
 const slot=$('#slot'+i)
 if(slot&&(!slot.contains(document.activeElement)||$('.waiting',slot))){
  slot.innerHTML=rowHTML(i)
  wireStrips()
 }
}
async function loadShelf(i,more=false,force=false){
 const feed=shelves.get(i)
 if(!feed||feed.pending||(!more&&!force&&(feed.ids||feed.error)))return
 feed.error=false;feed.pending=true
 try{
  const payload=await rpc('catalog.home',{shelf:feed.shelf,type:feed.type,cursor:more?feed.next||'':''})
  feed.ids=Array.from(new Set([...(more?feed.ids:[]),...register(payload.items)]))
  feed.next=payload.next
  if(!feed.ids.length)feed.error=true
 }catch(e){feed.error=true}
 finally{feed.pending=false}
 if(i===1||i===2){
  const mainIds=shelves.get(1).ids||[]
  const choices=mainIds.length?mainIds:feed.ids||[]
  if(choices.length&&(!heroes.length||force)){
   heroes=choices.filter(id=>byId[id].bg).slice(0,5)
   if(!heroes.length)heroes=choices.slice(0,5)
   heroNo=0
  }
  const hero=$('#heroSlot')
  if(hero&&(!hero.querySelector('[data-hero]')||force))hero.innerHTML=heroHTML()
 }
 if(view.page==='home')refreshRow(i)
 if(view.page==='browse'&&view.index===i)redrawAt(document.activeElement)
}
function mountBrowse(){loadShelf(view.index)}
function mountHome(force=false){
 if(!collections.length)seedCatalog().then(data=>{collections=data.collections;refreshRow(4)}).catch(e=>note(e.message))
 for(const [i,feed] of shelves)if(prefs[feed.flag]||i===1&&prefs.showHero)loadShelf(i,false,force)
}
setInterval(()=>{
 if(prefs.autoSlide&&prefs.motion&&view.page==='home'&&!playing&&!modal&&!document.hidden&&!scrollY&&$('[data-hero]')&&!$('.hero:hover,.hero:focus-within'))cycle('next')
},9000)
