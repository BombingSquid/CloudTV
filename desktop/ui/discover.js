// Each history entry owns its result pages, so returning from details restores the loaded grid.
let dcSeed,dcSeedPending,dcTimer,dcObserver
const dcFields={region:'地区',period:'年代',language:'原声',status:'播出状态',rating:'评分'}
const dcRatings={'':'不限','7.0':'7.0 分及以上','8.0':'8.0 分及以上','8.5':'8.5 分及以上','9.0':'9.0 分及以上'}
const dcOrders={popular:'按热度',rated:'按评分',new:'按年份'}
const dcScopes={movie:'电影',series:'剧集',variety:'综艺',animation:'动画',documentary:'纪录片',person:'人物'}
async function seedCatalog(){
 if(dcSeed)return dcSeed
 if(!dcSeedPending)dcSeedPending=rpc('catalog.seed',{}).then(data=>dcSeed=data).finally(()=>dcSeedPending=null)
 return dcSeedPending
}
function dcInfo(m){
 const genres=String(m.genre||'').split(' / ').filter(Boolean)
 const regions=(m.country||'').split(/[,，]/).map(r=>r.trim()).filter(Boolean).map(r=>({
  'United States':'美国','United Kingdom':'英国',China:'中国大陆','Hong Kong':'中国香港',Taiwan:'中国台湾',Japan:'日本',
  'South Korea':'韩国',France:'法国',Germany:'德国',Canada:'加拿大',India:'印度',Australia:'澳大利亚'
 })[r]||r)
 const kind=genres.some(g=>['真人秀','脱口秀','综艺'].includes(g))?'综艺':
  genres.some(g=>['纪录片','纪录'].includes(g))?'纪录片':genres.includes('动画')?'动画':m.tv?'剧集':'电影'
 return {kind,regions,genres,language:m.language||'',status:m.status||''}
}
function dcChoices(key,category){
 const opts=dcSeed.options
 if(key==='category')return {all:'全部',...opts.category}
 if(key==='rating')return dcRatings
 if(key==='topic'){
  if(category!=='all')return opts['topic.'+category]
  return Object.fromEntries(Object.entries(opts['topic.series']).filter(([k])=>k==='悬疑犯罪'||Object.hasOwn(opts['topic.movie'],k)))
 }
 return opts[key]
}
function dcFilters(){
 if(view.dcFilters)return view.dcFilters
 const direct=view.type||view.tag||view.region
 const f=direct?{category:view.type,topic:view.tag,region:view.region}:{...prefs.discoverFilters}
 const categories=dcChoices('category')
 const category=Object.keys(categories).find(k=>k===f.category||categories[k]===f.category)||'movie'
 const filters={category}
 for(const key of ['form','topic',...Object.keys(dcFields),'sort']){
  if(key==='form'&&!['animation','documentary'].includes(category))continue
  if(key==='status'&&category!=='series'&&filters.form!=='series')continue
  if(!f[key])continue
  const choices=dcChoices(key,category)
  const match=Object.keys(choices).find(k=>k===f[key]||choices[k]===f[key])||
   (key==='topic'&&Object.keys(choices).find(k=>k.includes(f[key])))
  if(match)filters[key]=match
 }
 view.dcFilters=filters
 return filters
}
function dcSelect(key,value,el){
 const next={...dcFilters()}
 if(key==='category'&&next.category!==value){delete next.form;delete next.topic;delete next.status}
 if(key==='form'&&next.form!==value)delete next.status
 if(value&&!(key==='sort'&&value==='popular'))next[key]=value
 else delete next[key]
 view.dcFilters=key==='reset'?{category:next.category}:next
 prefs.discoverFilters={...view.dcFilters}
 persist()
 redrawAt(el,key==='reset'?'type:'+next.category:undefined)
}
function dcChoice(action,label,on,suffix=''){
 return `<button data-act="${esc(action)}" aria-pressed="${!!on}">${esc(label)}${suffix}</button>`
}
function dcForm(current,action){
 return `<div class="dc-form" role="group" aria-label="形式"><span>形式</span>${Object.entries(dcSeed.options.form).map(([id,label])=>dcChoice(action+':'+id,label,id===(current||''))).join('')}</div>`
}
function dcEmpty(title,hint,action,label){
 return `<div class="dc-empty" role="status">${icon('search')}<h2>${esc(title)}</h2><p>${esc(hint)}</p>${act(action,'',label,'minor')}</div>`
}
function dcLoading(label='正在加载影片'){
 return `<div role="status" class="dc-pending">${esc(label)}</div><div class="dc-placeholder" aria-hidden="true">${'<i></i>'.repeat(7)}</div>`
}
function dcSeedWait(){
 return `<div data-dc-seed>${dcLoading('正在读取片库分类')}</div>`
}
function dcPicker(key,f){
 const name=dcFields[key],value=f[key],label=value?(key==='rating'?'≥ '+value:dcChoices(key)[value]):name
 return `<button class="dc-picker" aria-haspopup="dialog" aria-label="${esc(value?name+'，'+label:name)}" data-act="dc:picker:${key}" data-set="${!!value}">${value?'<small>'+name+'</small>':''}${esc(label)}${icon('chevron-down')}</button>`
}
function dcResetFeed(){
 const previous=view.dcFeed
 // Only cancel requests owned by these pages. Home shelves can still be in use elsewhere.
 if(previous?.loading&&previous.method!=='catalog.home')cancelRpc(previous.method)
 delete view.dcFeed
}
function dcFeed(method,params){
 const key=JSON.stringify([method,params])
 if(view.dcFeed?.key!==key){
  dcResetFeed()
  view.dcFeed={key,method,params,ids:[],people:[],failed:[],next:'',loaded:false}
 }
 return view.dcFeed
}
function dcCount(feed){
 return `<span data-dc-count class="dc-count" aria-live="polite">${feed.loaded?feed.ids.length+' 部':''}</span>`
}
function dcSection(feed){
 return `<section data-dc-results>${dcResults(feed)}</section>`
}
function discover(){
 if(!dcSeed)return dcSeedWait()
 const f=dcFilters(),{category,topic='',rating='',...rest}=f
 const feed=dcFeed('catalog.browse',{filters:{category,...rest,...(topic?{topic}:{})},rating})
 const tabs=Object.entries(dcChoices('category')).map(([k,label])=>dcChoice('type:'+k,label,k===category)).join('')
 const topics=Object.entries(dcChoices('topic',category))
 const quick=topics.slice(0,10)
 const tags=quick.map(([k,label])=>dcChoice('tag:'+k,k?label:'全部题材',k===topic)).join('')
 const extra=topic&&!quick.some(([k])=>k===topic)
 const more=topics.length>quick.length?dcChoice('dc:picker:topic',extra?topic:'更多题材',extra,icon('chevron-down')):''
 const fields=Object.keys(dcFields).filter(k=>k!=='status'||category==='series'||f.form==='series')
 const covers=dcSeed.collections.slice(0,3).map(c=>img(c.cover)).join('')
 return `<div class="dc-title"><h1>发现</h1><div class="filters dc-tabs" role="group" aria-label="发现分类">${tabs}</div>
  <button class="dc-link" data-act="dc:featured"><span aria-hidden="true">${covers}</span>精选片单${icon('chevron-right')}</button></div>
  <div class="dc-topics" role="group" aria-label="题材">${tags}${more}</div>
  <div class="dc-line">${['animation','documentary'].includes(category)?dcForm(f.form,'dc:form'):''}${fields.map(k=>dcPicker(k,f)).join('')}
  ${Object.keys(f).length>1?act('dc:reset','rotate-ccw','清除筛选','dc-soft'):''}
  <div class="dc-end">${dcCount(feed)}${act('sort','arrow-down-wide-narrow',dcOrders[f.sort]||dcOrders.popular,'dc-sort')}</div></div>`+dcSection(feed)
}
function featured(){
 if(!dcSeed)return dcSeedWait()
 const groups=dcSeed.collections
 const category=groups.find(c=>view.category?c.id===view.category:c.lists.some(l=>l.id===view.list))
 if(!category){
  dcResetFeed()
  return act('back','arrow-left','返回','back')+head('精选片单')+
   `<div class="dc-collections">${groups.map(c=>
    `<button class="dc-cover" data-act="dc:featured:${esc(c.id)}" aria-label="${esc(c.title)}">${img(c.cover)}
     <span class="dc-cover-copy"><b>${esc(c.title)}${icon('chevron-right')}</b><small>${esc(c.description)}</small></span>
     <span class="dc-cover-count">${c.lists.length} 个片单</span></button>`).join('')}</div>`
 }
 const selected=category.lists.find(l=>l.id===view.list)||category.lists[0]
 const mixed=selected.types.length>1
 const feed=dcFeed('catalog.featured',{list:selected.id,type:mixed?(view.form||'all'):selected.types[0]})
 const tabs=category.lists.map(l=>dcChoice('dc:list:'+l.id,l.title,l.id===selected.id)).join('')
 return act('dc:featured','arrow-left','全部片单','back')+
  `<div class="dc-banner">${img(category.cover)}<h1>${esc(category.title)}</h1><p>${esc(selected.description)}</p></div>
   <div class="dc-line"><div class="dc-topics" role="group" aria-label="选择片单">${tabs}</div>${mixed?dcForm(view.form,'dc:listForm'):''}${dcCount(feed)}</div>`+dcSection(feed)
}

function dcRecent(){
 return Array.isArray(prefs.searchHistory)?prefs.searchHistory.filter(q=>typeof q==='string'&&q.trim()).slice(0,8):[]
}
function saveSearch(){
 const q=query.value.trim(),feed=view.dcFeed
 if(view.page!=='search'||!feed||feed.params.query!==q)return
 if(!feed.loaded&&!feed.ids.length&&!feed.people.length){feed.submitted=true;return}
 if(!feed.ids.length&&!feed.people.length)return
 prefs.searchHistory=[q,...dcRecent().filter(v=>v.toLowerCase()!==q.toLowerCase())].slice(0,8)
 persist()
}
function dcHistory(){
 const recent=dcRecent()
 if(!recent.length)return ''
 return `<section class="dc-recent"><div class="shelfHead"><h2>最近搜索</h2>${act('dc:clearHistory','trash-2','清除记录','dc-soft')}</div>
 <div class="dc-history">${recent.map((q,i)=>`<div><button data-act="dc:reuse:${i}" title="${esc(q)}">${icon('history')}<span>${esc(q)}</span></button>${act('dc:forget:'+i,'x','','','移除搜索记录 '+q)}</div>`).join('')}</div></section>`
}
function search(){
 const q=query.value.trim()
 if(view.dcQuery!==q){view.dcQuery=q;view.scope='all'}
 if(!q)return dcHistory()+head('热门搜索')+dcSection(dcFeed('catalog.home',{shelf:'tmdb.trending',type:'movie'}))
 if([...q].length<2){
  dcResetFeed()
  return head('搜索')+dcEmpty('请输入至少 2 个字符','可以搜索片名、英文原名、演员或导演。','dc:edit','继续输入')
 }
 return dcSection(dcFeed('catalog.search',{query:q}))
}
function dcPersonCards(people){
 return `<div class="dc-people">${people.map(p=>
  `<button class="tile dc-person" data-act="dc:person:${esc(p.id)}" aria-label="查看人物${esc(p.name)}">
   <span class="art">${p.photo?img(p.photo):icon('user-round')}</span><span><b>${esc(p.name)}</b>
   <small>${esc([p.role,p.titles[0]].filter(Boolean).join(' · '))}</small></span>${icon('chevron-right')}</button>`).join('')}</div>`
}
function dcSearchResults(feed){
 const {ids,people,failed,waiting=[]}=feed
 const groups={all:ids,movie:[],series:[],person:people}
 for(const id of ids){
  const kind=dcInfo(byId[id]).kind
  const key=Object.keys(dcScopes).find(k=>dcScopes[k]===kind)
  if(!groups[key])groups[key]=[]
  groups[key].push(id)
 }
 const scope=groups[view.scope]?view.scope:'all'
 const tabs=Object.entries({all:'全部',...dcScopes}).filter(([k])=>groups[k]).map(([key,label])=>{
  const count=groups[key].length+(key==='all'?people.length:0)
  return dcChoice('dc:scope:'+key,label,key===scope,`<small aria-hidden="true">${waiting.includes(key)?'…':failed.includes(key)?'–':count}</small>`)
 }).join('')
 const header=`<div class="dc-title"><h1>搜索结果</h1><div class="filters dc-tabs" role="group" aria-label="结果类型">${tabs}</div></div>`
 const busy=waiting.length?`<div class="dc-message" role="status">正在搜索${waiting.map(k=>dcScopes[k]).join('、')}…</div>`:''
 if(waiting.includes(scope))return header+busy
 const retry=failed.length?`<div class="dc-message" role="status">${esc(failed.map(key=>dcScopes[key]).join('、'))}搜索暂不可用${act('dc:retry','rotate-ccw','重试','dc-soft')}</div>`:''
 if(failed.includes(scope))return header+retry
 if(!people.length&&!ids.length)return header+retry+(retry?'':dcEmpty('没有找到相关结果','请检查关键词，或试试英文片名、演员和导演。','dc:edit','修改关键词'))
 if(scope!=='all'&&!groups[scope].length)return header+retry+dcEmpty('没有匹配的'+dcScopes[scope],'试试其他类型的搜索结果。','dc:scope:all','查看全部结果')
 const showPeople=people.length&&(scope==='all'||scope==='person')
 const showItems=scope!=='person'&&groups[scope].length
 const actors=showPeople?dcPersonCards(showItems?people.slice(0,4):people):''
 const more=showPeople&&showItems&&people.length>4?`<div class="dc-message">${act('dc:scope:person','user-round','查看全部人物','dc-soft')}</div>`:''
 return header+retry+busy+actors+more+(showItems?(showPeople?'<h2 class="dc-works">相关作品</h2>':'')+grid(groups[scope]):'')
}

function dcTiles(feed,start=0){
 const scored=feed.method==='catalog.featured'||feed.params.rating||feed.params.filters?.sort==='rated'
 return feed.ids.slice(start).map((id,i)=>{
  const card=tile(id,'',start+i),m=byId[id]
  if(!scored||!m.score)return card
  return `<div class="dc-rated">${card}<span aria-label="${esc(m.scoreSource)} ${esc(m.score)}">${esc(m.score)}</span></div>`
 }).join('')
}
function dcBottom({next,loading,error,ids}){
 if(!next)return ''
 const action=loading?'<span class="dc-pending">正在加载更多</span>':error?
  esc(error)+act('dc:retry','rotate-ccw','重试','minor'):act('dc:more','chevron-down',ids.length?'加载更多':'继续查找符合条件的作品','minor')
 return `<div class="dc-bottom" role="status">${action}</div>`
}
function dcResults(feed){
 if(!feed.loaded&&!feed.error)return dcLoading(feed.method==='catalog.search'?'正在搜索电影、剧集与人物':'正在加载影片')
 if(feed.error&&!feed.ids.length&&!feed.people.length)return dcEmpty('加载失败',feed.error,'dc:retry','重试')
 if(feed.method==='catalog.search')return dcSearchResults(feed)
 const {ids,next}=feed
 if(!ids.length&&!next){
  if(view.page==='discover'&&Object.keys(dcFilters()).length>1)return dcEmpty('没有符合条件的作品','保留当前分类，重新选择筛选条件。','dc:reset','重置条件')
  if(view.page==='featured')return dcEmpty('片单里暂无作品','可以切换片单或浏览其他分类。','dc:featured','浏览全部片单')
  return dcEmpty('暂无作品','换个分类继续浏览。','dc:all','浏览全部作品')
 }
 return (ids.length?`<div class="grid">${dcTiles(feed)}</div>`:'')+dcBottom(feed)
}
function dcObserve(feed){
 dcObserver?.disconnect()
 const next=main.querySelector('[data-act="dc:more"]')
 if(!next||!feed.ids.length||feed.noNew||!window.IntersectionObserver)return
 dcObserver=new IntersectionObserver(entries=>{
  if(next.isConnected&&entries.some(entry=>entry.isIntersecting)&&view.dcFeed===feed&&!feed.loading){
   dcObserver.disconnect();dcLoad(feed)
  }
 },{rootMargin:'140px'})
 dcObserver.observe(next)
}
async function dcLoad(feed){
 if(feed.loading)return
 const root=main.querySelector('[data-dc-results]')
 if(!root||view.dcFeed!==feed)return
 const before=feed.ids.length
 const previous=feed.next
 feed.loading=true
 feed.error=''
 const next=root.querySelector('[data-act="dc:more"],[data-act="dc:retry"]')
 if(next){next.setAttribute('aria-busy','true');next.textContent='加载中…'}
 try{
  const result=await rpc(feed.method,{...feed.params,cursor:previous},partial=>{
   if(view.dcFeed!==feed||!root.isConnected)return
   const focused=root.contains(document.activeElement)?document.activeElement.dataset.act:null
   feed.ids=register(partial.items)
   feed.people=partial.people
   feed.waiting=partial.waiting
   feed.failed=partial.failed
   root.innerHTML=dcSearchResults(feed)
   if(focused)place($$('[data-act]',root).find(b=>b.dataset.act===focused))
  })
  if(view.dcFeed!==feed)return
  feed.ids=[...new Set([...(previous?feed.ids:[]),...register(result.items)])]
  feed.waiting=[]
  feed.failed=result.failed||[]
  feed.people=result.people||[]
  feed.next=result.next===previous?'':result.next||''
  feed.noNew=feed.ids.length===before
  feed.loaded=true
 }catch(error){
  if(view.dcFeed===feed&&error?.code!=='cancelled')feed.error=error?.message||'片库暂时无法加载，请稍后重试。'
 }finally{feed.loading=false}
 if(view.dcFeed!==feed)return
 const results=main.querySelector('[data-dc-results]')
 if(!results)return
 if(feed.submitted){saveSearch();feed.submitted=false}
 const focus=document.activeElement,wasInside=results.contains(focus)
 const item=focus?.dataset.item,action=focus?.dataset.act
 // Keep decoded posters and the user's current focus intact as the grid grows.
 const cards=results.querySelector('.grid'),bottom=results.querySelector('.dc-bottom')
 if(previous&&cards&&bottom){
  cards.insertAdjacentHTML('beforeend',dcTiles(feed,before))
  bottom.outerHTML=dcBottom(feed)
 }else results.innerHTML=dcResults(feed)
 const count=main.querySelector('[data-dc-count]')
 if(count)count.textContent=feed.loaded?feed.ids.length+' 部':''
 if(wasInside&&!focus.isConnected){
  const targets=[...results.querySelectorAll('button')]
  const old=targets.find(b=>item?b.dataset.item===item:b.dataset.act===action)
  const firstNew=targets.find(b=>b.dataset.item===feed.ids[before]&&b.dataset.item)
  const target=action==='dc:more'&&firstNew?firstNew:old||firstNew||targets[0]
  if(target){place(target);target.scrollIntoView({block:'nearest'})}
 }
 dcObserve(feed)
}
function mountDiscover(){
 clearTimeout(dcTimer)
 dcObserver?.disconnect()
 if(!['discover','featured','search'].includes(view.page))return
 const pending=main.querySelector('[data-dc-seed]')
 if(pending){
  seedCatalog().then(()=>{
   if(!pending.isConnected)return
   main.innerHTML=view.page==='featured'?featured():discover()
   mountDiscover()
  }).catch(()=>{
   if(pending.isConnected)pending.innerHTML=dcEmpty('分类加载失败','请重新读取片库分类。','dc:seed','重试')
  })
  return
 }
 const feed=view.dcFeed
 if(!feed||!main.querySelector('[data-dc-results]'))return
 if(feed.loaded||feed.loading||feed.error){dcObserve(feed);return}
 if(feed.method==='catalog.search'){
  dcTimer=setTimeout(()=>{if(feed===view.dcFeed)dcLoad(feed)},320)
 }else dcLoad(feed)
}
function handleDiscover(action,el){
 const [prefix,cmd,key,value]=action.split(':')
 if(view.page==='discover'&&dcSeed){
  if(prefix==='type'||prefix==='tag'){dcSelect(prefix==='type'?'category':'topic',cmd,el);return true}
  if(prefix==='sort'){
   sheet('排序方式',Object.entries(dcOrders).map(([id,label])=>row('order:'+id,'',label,(dcFilters().sort||'popular')===id)).join(''),'small','.active')
   return true
  }
  if(prefix==='order'){hideSheet();dcSelect('sort',cmd,document.activeElement);return true}
 }
 if(prefix!=='dc')return false
 switch(cmd){
  case 'seed':redrawAt(el);break
  case 'picker':{
   const f=dcFilters(),options=Object.entries(dcChoices(key,f.category))
   sheet('选择'+(key==='topic'?'题材':dcFields[key]),options.map(([v,label],i)=>
    row('dc:choose:'+key+':'+i,'',label,v===(f[key]||''))).join(''),'small','.active')
   break
  }
  case 'choose':{
   const choice=Object.keys(dcChoices(key,dcFilters().category))[+value]
   hideSheet();dcSelect(key,choice,document.activeElement);break
  }
  case 'form':dcSelect('form',key,el);break
  case 'reset':dcSelect('reset','',el);break
  case 'all':go('discover',{type:'全部'},el);break
  case 'featured':
   if(!key&&view.page==='featured'&&stack.at(-1)?.page==='featured'&&!stack.at(-1).category){back();break}
   if(key&&view.page==='featured')stack.push(capture(el))
   go('featured',key?{category:key}:{},el);break
  case 'list':view.list=key;delete view.form;redrawAt(el);break
  case 'listForm':view.form=key;redrawAt(el);break
  case 'scope':view.scope=key;redrawAt(el);break
  case 'person':{
   const p=view.dcFeed.people.find(person=>person.id===key)
   if(p){saveSearch();place(el);openPerson(p.name,p.id,p.photo)}
   break
  }
  case 'edit':place(query);query.select();break
  case 'reuse':query.value=dcRecent()[+key]||'';query.dispatchEvent(new Event('input',{bubbles:true}));place(query);break
  case 'forget':{
   prefs.searchHistory=dcRecent().filter((_,i)=>i!==+key);persist()
   const last=prefs.searchHistory.length-1
   redrawAt(el,last<0?undefined:'dc:forget:'+Math.min(+key,last));if(last<0)place(query);break
  }
  case 'clearHistory':sheet('清除搜索记录',row('close','x','取消')+row('dc:confirmClear','trash-2','清除全部记录'),'small');break
  case 'confirmClear':prefs.searchHistory=[];persist();hideSheet();redrawAt(document.activeElement);place(query);break
  case 'retry':case 'more':dcLoad(view.dcFeed);break
  default:return false
 }
 return true
}
