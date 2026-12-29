'use strict'
// Only public status flags are cached here. A saved ID is never returned to the page.
let animeState=null,animeReading=false,animeError=''
function animeRows(){
 if(!animeState)return animeError?prefRow('anime:retry','refresh-cw','重新读取设置',animeError):
  '<p class="cfgFoot" role="status">正在读取设置…</p>'
 const {enabled,configured}=animeState
 return prefRow('anime:toggle','skip-forward','启用动画跳过',
  '向 Anime-Skip 查询动画片头和片尾时间点。自动跳过可在播放设置中开启。','',enabled)+
  (enabled?prefRow('anime:edit','shield-check','客户端 ID','获取时间点需要有效的客户端 ID',configured?'已配置':'未设置'):'')+
  (configured?prefRow('anime:remove','trash-2','清除客户端 ID','移除当前资料的授权并关闭动画跳过'):'')
}
function animeRefresh(){
 const box=$('.anime-options',main)
 if(!box)return
 const focused=modal?previousFocus:document.activeElement
 const restore=box.contains(focused),action=focused?.dataset?.act
 box.innerHTML=animeRows()
 if(restore){
  const next=$$('button',box).find(el=>el.dataset.act===action)||$('button',box)
  if(modal)previousFocus=next
  else if(next)place(next)
 }
}
async function animeRead(){
 if(animeReading)return
 animeReading=true
 animeError=''
 try{animeState=await rpc('anime.state')}
 catch(error){animeError=error.message||'无法读取设置'}
 finally{animeReading=false;animeRefresh()}
}
function animeSettings(){
 if(!animeState&&!animeError)animeRead()
 return prefGroup('Anime-Skip','<div class="anime-options">'+animeRows()+'</div>')
}
function animeEditor(remove){
 const info=remove?'移除后将停止获取动画时间点，片源自带章节仍可使用。':
  '从 Anime-Skip 开发者页面获取客户端 ID。启用后仅查询动画片名或 AniList 编号，不发送视频链接。'+
  (animeState.persistent?'凭据由系统加密保存。':'凭据仅保留到本次运行结束。')
 const field=remove?'':'<label class="svc-field"><span>客户端 ID</span>'+
  '<input type="password" maxlength="128" autocomplete="new-password" spellcheck="false" placeholder="输入客户端 ID"></label>'
 const button=remove?act('anime:confirm','','确认清除','minor svc-danger','确认清除'):
  act('anime:save','','验证并保存','minor svc-primary','验证并保存')
 svcSheet('anime',remove?'清除客户端 ID':'Anime-Skip 客户端 ID',svcInfo(info)+field+
  '<div class="svc-confirm">'+act('close','','取消','minor','取消')+button+'</div>',remove?'button':'input')
 if(!remove)$('input',overlay).onkeydown=event=>{
  if(event.key==='Enter'&&!event.isComposing){event.preventDefault();$('.svc-primary',overlay).click()}
 }
}
async function animeToggle(el){
 if(el.disabled)return
 el.disabled=true
 try{
  animeState=await rpc('anime.toggle',{enabled:!animeState.enabled})
  animeRefresh()
  if(!modal&&animeState.enabled&&!animeState.configured&&$('.anime-options',main))animeEditor(false)
 }catch(error){el.disabled=false;note(error.message)}
}
function handleAnime(action,el){
 if(!action.startsWith('anime:'))return false
 if(action==='anime:retry')animeRead()
 else if(action==='anime:toggle')animeToggle(el)
 else if(action==='anime:edit'||action==='anime:remove')animeEditor(action==='anime:remove')
 else if((action==='anime:save'||action==='anime:confirm')&&modal?.service==='anime'&&!modal.serviceRequest){
  const save=action==='anime:save',params={}
  if(save){
   const input=$('input',overlay)
   params.client=input.value.trim()
   input.value=''
   if(!params.client){place(input);note('请输入客户端 ID');return true}
  }
  svcRun(save?'anime.save':'anime.remove',params,status=>{
   animeState=status
   animeRefresh()
   svcDismiss(save?'客户端 ID 已验证并保存':'已清除客户端 ID')
  },{state:false,message:save?'正在验证客户端 ID…':'正在清除客户端 ID…'})
 }
 return true
}

async function loadAnimeSkips(p){
 if(playing!==p)return
 cancelRpc('anime.skips')
 const {type,key,genre,name,en,anilist}=p.m
 if(type!=='series'||!p.season||!p.e)return
 const session=p.session
 let result
 try{
  result=await rpc('anime.skips',{media:{type,key,genre,name,en,anilist},season:p.season,episode:p.e})
 }catch{
  // A missing service must not prevent native chapter prompts or interrupt playback.
  return
 }
 if(playing!==p||session!==p.session||p.error||p.ended||!result?.segments?.length)return
 p.animeSkips=result
 if(pvUsable(p)){
  pvSkipPrompt(p)
  pvAutoSkip(p)
 }
}
function animeSkipAt(p){
 const data=p.animeSkips
 if(!data||!p.total||!Number.isFinite(p.pos))return null
 // Significantly different cuts (a double episode, for example) cannot share timing.
 if(data.duration&&Math.abs(data.duration-p.total)>Math.max(30,data.duration*.05))return null
 for(const {time,end,type} of data.segments){
  const stop=end??p.total
  if(time<=p.pos&&p.pos<stop&&stop<=p.total){
   return {name:type==='intro'?'片头':'片尾',type,time,end:stop}
  }
 }
 return null
}
