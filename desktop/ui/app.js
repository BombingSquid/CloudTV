'use strict'
function handle(action,el){
 if(!local)return
 if(handlePlayer(action,el)||handleSources(action,el)||handleDownloads(action,el)||
    handleDiscover(action,el)||handleLibrary(action,el)||handleServices(action,el)||
    handleMetadata(action,el)||handleAnime(action,el))return
 const [a,x]=action.split(':')
 switch(a){
 case 'home':case 'discover':case 'library':case 'downloads':case 'settings':go(a,{},el);break
 case 'history':go('library',{tab:'观看历史'},el);break
 case 'category':go('discover',{type:x},el);break
 case 'like':toggleLike(x);break
 case 'back':back();break
 case 'hero':cycle(x);break
 case 'slide':{
  const s=$('.strip',el.closest('.shelf')),cards=$$('.tile',s)
  if(cards.length<2)return
  const step=cards[1].offsetLeft-cards[0].offsetLeft
  s.scrollBy({left:step*Math.max(1,Math.floor((s.clientWidth-10)/step))*Number(x),behavior:prefs.motion?'smooth':'instant'});break
 }
 case 'clear':if(!query.value){back();break}query.value='';place(query);searchInput();break
 case 'diag':diagRun(x).catch(e=>note(e.message));break
 case 'profile':account();break
 case 'user':userAction(action);break
 case 'kb':handleKeys(action);break
 case 'cfg':case 'layoutMode':case 'playTab':case 'homeRows':case 'homeRow':case 'homeRowsReset':
 case 'flag':case 'choice':case 'choiceSet':case 'ambient':case 'privacy':case 'about':cfgAction(action,el);break
 case 'search':focusSearch();break
 case 'featured':case 'picks':go('featured',{category:x},el);break
 case 'person':openPerson(decodeURIComponent(action.slice(7)));break
 case 'lists':listMenu(x);break
 case 'context':context(x);break
 case 'browse':go('browse',{index:+x},el);break
 case 'reloadRow':loadShelf(+x,false,true);break
 case 'moreRow':loadShelf(+x,true);break
 case 'reloadHome':mountHome(true);break
 case 'retryPerson':mountPerson();break
 case 'reloadDetails':mountDetails(true);break
 case 'forget':
  prefs.activity=prefs.activity.filter(r=>r[0]!==x)
  for(const k of Object.keys(prefs.positions))if(k.startsWith(x+':'))delete prefs.positions[k]
  persist();hideSheet();redrawAt(document.activeElement);note('已移除这条观看记录');break
 case 'close':hideSheet();break
 default:detailAction(action,el).catch(e=>note(e.message))
 }
}
document.addEventListener('pointerdown',()=>document.body.classList.remove('byKey'),true)
document.addEventListener('click',e=>{
 if(e.target===overlay){hideSheet();return}
 const tools=e.target.closest('[data-tools]')
 if(tools){const t=tools.closest('.tile');place(t);context(tools.dataset.tools,+t.dataset.ep||0);return}
 const b=e.target.closest('button[data-act]')
 if(b){handle(b.dataset.act,b);return}
})
document.addEventListener('contextmenu',e=>{
 const c=e.target.closest('.tile[data-item]')
 if(c){e.preventDefault();place(c);context(c.dataset.item,+c.dataset.ep||0)}
})

window.finishPlayback=async()=>{
 try{
  if(playing)saveProgress()
  if(saving)await saving
 }finally{api?.send(JSON.stringify({id:'',method:'system.closeReady'}))}
}
async function boot(){
 app.inert=true
 await connectDesktop()
 local=await rpc('state.load')
 for(const p of local.profiles)p.prefs={...startingPrefs(),...p.prefs,profileId:p.id}
 prefs=activeProfile().prefs
 register(Object.values(prefs.saved))
 app.inert=false
 display()
 initDownloads()
 loadServices().catch(e=>note(e.message))
}
boot().catch(e=>{
 main.innerHTML=empty('暂时无法打开 CloudTV',esc(e.message))
 console.error(e.stack)
})
