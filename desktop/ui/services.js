'use strict'
// Only public metadata lives here. Service credentials are sent once to the native vault.
const svcTrackers={trakt:'Trakt',simkl:'Simkl',mdblist:'MDBList'}
const svcServers={jellyfin:'Jellyfin',emby:'Emby'}
const svcDebrid={torbox:'Torbox',premiumize:'Premiumize'}
const svcNames={...svcServers,...svcDebrid,...svcTrackers}
const svcLocal='本机媒体库'
let svcData=null,svcLoading=null
const svcState=()=>svcData||{library:svcLocal,lists:[],addons:[]}
const svcConnected=group=>Object.keys(group).filter(id=>svcState()[id])
const svcStatus=id=>svcState()[id]?'已连接':'未连接'
const svcEnabled=id=>svcState()[id+'On']!==false&&svcState()['device'+id]!==false
function loadServices(){
 if(svcData)return Promise.resolve(svcData)
 if(!svcLoading)svcLoading=rpc('svc.state').then(state=>svcData=state).finally(()=>svcLoading=null)
 return svcLoading
}

window.extensionSources=async function(media,season,episode,refresh=false){
 const state=await loadServices()
 if(!state.addons.some(addon=>addon.enabled)&&!svcConnected(svcServers).some(svcEnabled)&&!pluginCount())return []
 const {type,key,name,en}=media
 return rpc('svc.sources',{media:{type,key,name,en},season,episode,refresh})
}

function servicesSettings(section){
 return `<div class="svc-prefs" data-section="${esc(section)}">${svcData?svcSettingsBody(section):'<p class="cfgFoot" role="status">正在读取本机服务配置…</p>'}</div>`
}
function mountServices(){
 const region=$('.svc-prefs',main)
 if(!region||svcData)return
 loadServices().then(()=>{
  if(region.isConnected)region.innerHTML=svcSettingsBody(region.dataset.section)
 }).catch(error=>{
  if(region.isConnected)region.innerHTML=prefGroup('服务配置',prefRow('svc:retry','refresh-cw','重新读取',error.message))
 })
}
function svcSettingsBody(section){
 const state=svcState(),servers=svcConnected(svcServers),cloud=svcConnected(svcDebrid),trackers=svcConnected(svcTrackers)
 const open=(id,ico,title,desc,value='')=>prefRow('svc:open:'+id,ico,title,desc,value)
 if(section==='content'){
  const enabled=servers.filter(svcEnabled).length+state.addons.filter(a=>a.enabled).length+pluginCount()
  return prefGroup('内容来源',
   open('device','monitor','本机内容来源','在这台设备上启用或停用已添加的来源',enabled+' 个启用')+
   open('extensions','puzzle','扩展','安装和管理 Stremio 视频来源',state.addons.length?state.addons.length+' 个已安装':'未安装')+
   open('servers','server','媒体服务器','连接 Jellyfin 或 Emby，选择电影和剧集',servers.length?servers.length+' 个已连接':'未连接')+
   (prefs.basic&&!state.plugins.enabled?'':open('plugins','plug','插件','管理 Nuvio JS 仓库和片源提供者',state.plugins.enabled?pluginCount()+' 个启用':'已关闭')))
 }
 if(section==='integrations'){
  return prefGroup('第三方服务',open('debrid','cloud','已连接的服务','浏览 Torbox 和 Premiumize 云端视频',cloud.length?cloud.length+' 个已连接':'未连接')+
   (cloud.length?prefRow('svc:cloud','library-big','云媒体库','在媒体库显示已连接账户中的视频','',state.cloudLibrary):''))+
   prefGroup('来源与账户',open('servers','server','媒体服务器','管理私有影音库和播放来源',servers.length+' 个已连接')+
    prefRow('svc:pick:library','layers','媒体库来源','从本机片单或已连接的追踪账户中选择',state.library))
 }
 if(section==='tracking'){
  return prefGroup('账户',
   open('trakt','history','Trakt','在媒体库浏览想看的电影和剧集',svcStatus('trakt'))+
   open('simkl','list-checks','Simkl','浏览追踪中的电影、剧集和动画',svcStatus('simkl'))+
   open('mdblist','library-big','MDBList','选择账户中的个人片单',svcStatus('mdblist')))+
   prefGroup('来源',
    prefRow('svc:pick:library','layers','媒体库来源','选择「我的片单」显示的内容',state.library)+
    (svcScrobblers.some(id=>state[id])?open('history','history','追踪记录','查看第三方账户中的观看历史与进度'):'')+
    (state.mdblist?open('lists','list-checks','MDBList 片单','选择要在媒体库显示的片单',state.lists.length+' 个已选'):''))
 }
 if(section==='advanced'){
  const mode=open('mode','sliders-horizontal','设置模式','基础模式隐藏部分布局和播放选项',prefs.basic?'基础模式':'高级模式')
  return prefGroup('使用体验',mode)+prefGroup('服务与隐私',
   open('vault','shield-check','凭据与本机数据','了解当前资料的账户存储和数据访问范围',state.persistent?'系统保护':'仅本次运行')+
   (!prefs.basic&&servers.length+cloud.length+trackers.length?open('test','activity','连接诊断','检查已连接账户的访问权限'):'')+
   open('clear','database','清除服务缓存','清除第三方片源和片单的临时查询结果'))
 }
 return ''
}

const svcInfo=text=>`<p class="svc-info">${esc(text)}</p>`
const svcGroup=(title,body)=>`${title?'<h3 class="svc-label">'+esc(title)+'</h3>':''}<div class="svc-group">${body}</div>`
function svcLine(action,title,hint='',value='',checked=null){
 const toggle=checked!==null
 return `<button class="svc-line" data-act="svc:${esc(action)}" ${toggle?'role="switch" aria-checked="'+!!checked+'"':''}>
  <span>${esc(title)}${hint?'<small>'+esc(hint)+'</small>':''}</span>${toggle?'<i class="svc-switch"></i>':'<span class="svc-value">'+esc(value)+icon('chevron-right')+'</span>'}</button>`
}
const svcButtons=(action,label,back='close',cancel='取消',danger=false)=>`<div class="svc-confirm">
 ${act(back,'',esc(cancel),'minor',cancel)}${act('svc:'+action,'',esc(label),'minor '+(danger?'svc-danger':'svc-primary'),label)}</div>`
function svcSheet(id,title,body,focus=''){
 const changed=modal?.serviceChanged
 sheet(title,body+'<p class="svc-message" role="status" hidden></p>','svc-sheet',focus)
 modal.service=id
 modal.serviceChanged=changed
}
function svcRefresh(){
 const region=$('.svc-prefs',main)
 if(region){
  const action=previousFocus?.dataset.act
  region.innerHTML=svcSettingsBody(region.dataset.section)
  if(action)previousFocus=$$('[data-act]',region).find(b=>b.dataset.act===action)||previousFocus
 }
 if(view.page==='library'&&!modal)redrawAt(document.activeElement)
}
function onServiceClose(){
 if(modal?.serviceRequest){
  cancelRpc(modal.serviceRequest)
  if(modal.serviceRequest.startsWith('svc.plugin.')||['svc.connect','svc.install','svc.disconnect','svc.uninstall','svc.enable','svc.set','svc.select','svc.sharing'].includes(modal.serviceRequest)){
   svcData=null
   mountServices()
  }
 }
 if(view.page==='library'&&(modal?.serviceChanged||modal?.serviceRequest))
  queueMicrotask(()=>{if(!modal&&view.page==='library'&&!playing)redrawAt(document.activeElement)})
}
function svcDismiss(text){
 if(modal)hideSheet()
 if(text)note(text)
}
async function svcRun(method,params,done,{state=true,message='正在处理…'}={}){
 const here=modal
 if(!here||here.serviceRequest)return
 const alert=$('.svc-message',overlay),body=$('.panelBody',overlay)
 here.serviceRequest=method
 alert.textContent=message
 alert.hidden=false
 body.setAttribute('aria-busy','true')
 try{
  const response=await rpc(method,params)
  if(here!==modal)return
  if(state){
   svcData=response
   svcRefresh()
   here.serviceChanged=true
  }
  alert.hidden=true
  delete here.serviceRequest
  body.removeAttribute('aria-busy')
  done(response)
 }catch(error){
  if(here!==modal||error.code==='cancelled')return
  delete here.serviceRequest
  body.removeAttribute('aria-busy')
  alert.textContent=error.message||'无法完成操作，请稍后重试。'
  alert.hidden=false
  alert.scrollIntoView({block:'nearest'})
 }
}

function svcAccountRows(group){
 return Object.entries(group).map(([id,name])=>svcLine('open:'+id,name,'',svcStatus(id))).join('')
}
function svcServerSwitches(id){
 const s=svcState()
 const toggle=(key,title,hint='')=>svcLine('set:'+key,title,hint,'',s[key]!==false)
 return svcGroup('本机可见范围',toggle(id+'On','启用此服务器','加入媒体库和扩展来源')+
  toggle(id+'Films','电影')+toggle(id+'Shows','剧集'))
}
function svcDevices(){
 const state=svcState()
 const servers=svcConnected(svcServers).map(id=>svcLine('set:device'+id,svcServers[id],
  state[id+'On']?'服务器':'已在服务器设置中停用','',state['device'+id])).join('')
 const addons=state.addons.map(addon=>svcLine('enable:'+addon.id,addon.name,addon.version,'',addon.enabled)).join('')
 return (servers?svcGroup('媒体服务器',servers):'')+(addons?svcGroup('扩展',addons):'')+
  (pluginCount()?svcInfo('当前还有 '+pluginCount()+' 个插件提供者参与查源。'):
    !servers&&!addons?svcInfo('尚未添加额外来源。可以连接媒体服务器，或安装提供视频链接的扩展。'):'')+
  row('svc:open:servers','server','管理媒体服务器')+row('svc:open:extensions','puzzle','管理扩展')+
  (prefs.basic&&!state.plugins.enabled?'':row('svc:open:plugins','plug','管理插件'))
}
function svcExtensions(){
 const addons=svcState().addons
 const lines=addons.map(a=>`<div class="svc-addon">${svcLine('enable:'+a.id,a.name,a.version,'',a.enabled)}
  ${act('svc:remove:'+a.id,'trash-2','','tool','移除 '+a.name)}</div>`).join('')
 return svcInfo('只安装信任的扩展。查源时会向启用的扩展发送 IMDb 或 TMDB 编号和集数，仅采用可直接播放的 HTTP 或 HTTPS 视频链接。')+
  (lines?svcGroup('已安装',lines):'')+row('svc:open:install','plus','从链接安装扩展')
}
function svcForm(id){
 const addon=id==='install',server=Object.hasOwn(svcServers,id),oauth=id==='trakt'||id==='simkl'
 const field=(key,title,placeholder='',password=false)=>`<label class="svc-field"><span>${esc(title)}</span>
  <input name="${key}" type="${password?'password':'text'}" placeholder="${esc(placeholder)}" autocomplete="${password?'new-password':'off'}"
   autocapitalize="off" spellcheck="false" maxlength="${key==='url'?8192:4096}" /></label>`
 const hint=addon?'请从扩展的配置页面复制完整安装链接。带有个人配置的链接会作为凭据保存。':
  server?'填写可信服务器的根地址。公网连接需使用 HTTPS。局域网中的 HTTP 不加密，只建议在可信网络中使用。':
  oauth?'请输入你自己的应用客户端 ID 和已获授权的 OAuth 访问令牌。令牌失效后需重新连接。':
  id==='mdblist'?'在 MDBList 账户设置中生成 API 密钥。连接后可选择要显示的个人片单。':
  '在服务商的账户设置中获取 API 密钥。仅浏览和播放已有视频，不创建下载任务。'
 const fields=addon?field('url','扩展链接','https://…/manifest.json',true):server?
  field('url','服务器地址','https://…')+field('username','用户名')+field('password','密码','无密码时留空',true):
  (oauth?field('client','客户端 ID'):'')+field('token',oauth?'访问令牌':'API 密钥','',true)
 const back=addon?'svc:open:extensions':svcState()[id]?'svc:open:'+id:'close'
 const title=addon?'安装扩展':'连接 '+svcNames[id]
 svcSheet(id,title,svcInfo(hint)+fields+svcButtons('submit:'+id,addon?'验证并安装':'验证并连接',back),'input')
 const inputs=$$('input',overlay)
 inputs.forEach((input,i)=>input.onkeydown=e=>{
  if(e.isComposing||e.key!=='Enter')return
  e.preventDefault()
  if(inputs[i+1])place(inputs[i+1])
  else $('.svc-primary',overlay).click()
 })
}
function svcAccount(id){
 if(!svcState()[id])return svcForm(id)
 const server=Object.hasOwn(svcServers,id),tracker=Object.hasOwn(svcTrackers,id)
 const hint=server?'仅播放此账户有权限读取、可直接串流的视频。':
  tracker?(id==='mdblist'?'按需读取片单和评分。':'按需读取片单和历史。只有主动开启的写入功能会更改此账户。'):'浏览云端已有的视频文件，播放权限依账户套餐而定。'
 const more=server?svcServerSwitches(id):tracker?
  svcGroup('在媒体库中使用',svcLine('pick:library','媒体库来源','',svcState().library)+
    (id==='mdblist'?svcLine('open:lists','显示的片单','',svcState().lists.length+' 个已选'):'')):''
 const controls=svcScrobblers.includes(id)?svcGroup('写入权限',
  svcLine('share:'+id+':progress','上报观看进度',prefs.history?'播放、暂停和退出时提交进度':'本机已暂停记录，进度不会上报','',svcHasPermission(id,'progress'))+
  svcLine('share:'+id+':watchlist','允许编辑片单',id==='simkl'?'手动加入计划观看':'手动加入或移出想看','',svcHasPermission(id,'watchlist')))+
  row('svc:history:'+id+':history','history','查看追踪记录'):''
 svcSheet(id,svcNames[id],svcInfo('已连接。'+hint)+more+controls+
  row('svc:test:'+id,'activity','测试连接')+row('svc:replace:'+id,'refresh-cw','重新连接')+
  row('svc:disconnect:'+id,'unlink','断开连接'))
}


function svcLibraryPicker(){
 const options=[svcLocal,...svcConnected(svcTrackers).map(id=>svcTrackers[id])]
 svcSheet('library','媒体库来源',svcInfo('切换「我的片单」显示的内容。追剧、已看标记和观看历史仍由本机管理。')+
  options.map((name,i)=>row('svc:library:'+i,i?'layers':'hard-drive',name,svcState().library===name)).join('')+
  (options.length===1?row('svc:tracking','plus','连接追踪账户'):''),'.active')
 modal.options=options
}
function svcLists(){
 svcSheet('lists','MDBList 片单','')
 svcRun('svc.lists',{},lists=>{
  const chosen=new Set(svcState().lists.map(a=>a.id))
  const body=lists.map((entry,i)=>svcLine('list:'+i,entry.name,'','',chosen.has(entry.id))).join('')
  svcSheet('lists','MDBList 片单',body?svcGroup('在媒体库中显示',body)+svcButtons('saveLists','保存选择'):
   svcInfo('当前账户没有个人片单。请在 MDBList 创建片单后重新载入。')+row('svc:open:lists','refresh-cw','重新载入'))
  modal.options=lists
 },{state:false,message:'正在读取个人片单…'})
}
function svcOpen(id){
 const state=svcState()
 if(Object.hasOwn(svcNames,id))return svcAccount(id)
 switch(id){
 case 'install':return svcForm(id)
 case 'lists':return svcLists()
 case 'history':return svcHistory(svcScrobblers.find(provider=>state[provider]),'history')
 case 'servers':return svcSheet(id,'媒体服务器',svcInfo('连接自己的媒体服务器。可直接浏览服务器中的影片，也可在选源时匹配同一部电影或剧集。')+
  svcGroup('',svcAccountRows(svcServers)))
 case 'debrid':return svcSheet(id,'已连接的服务',svcInfo('连接 Debrid 云账户，在媒体库浏览和播放已有的视频文件。')+
  svcGroup('云账户',svcAccountRows(svcDebrid))+(svcConnected(svcDebrid).length?
    svcGroup('媒体库',svcLine('set:cloudLibrary','云媒体库','在「云端」显示账户中的视频','',state.cloudLibrary)):''))
 case 'extensions':return svcSheet(id,'扩展',svcExtensions())
 case 'plugins':return pluginManager()
 case 'device':return svcSheet(id,'本机内容来源',svcDevices())
 case 'vault':return svcSheet(id,'凭据与本机数据',svcInfo(state.persistent?
  '第三方服务授权和扩展链接按个人资料分开保存，并由当前系统账户保护。媒体服务器密码仅用于登录。':
  '此系统未启用持久凭据存储。服务授权和扩展链接仅在本次运行期间保留。')+
  svcInfo('查找片源时，已启用的服务器与扩展会收到影片编号及集数。追踪列表只在打开时读取。断开连接会移除保存在此资料中的凭据。')+
  row('svc:open:device','monitor','管理内容来源'))
 case 'test':return svcSheet(id,'连接诊断',svcInfo('选择账户以检查访问权限。测试只会读取账户信息。')+
  svcConnected(svcNames).map(key=>row('svc:test:'+key,'activity',svcNames[key])).join(''))
 case 'mode':return svcSheet(id,'设置模式',row('svc:basic:on','monitor','基础模式',prefs.basic)+
  row('svc:basic:off','sliders-horizontal','高级模式',!prefs.basic),'.active')
 case 'clear':return svcSheet(id,'清除服务缓存',svcInfo('下次访问时重新获取扩展片源和第三方片单。保留账户、片单选择和观看记录。')+
  svcButtons('clear','清除缓存'))
 }
}
function svcUpdate(method,params,action){
 const current=modal.service,y=$('.panelBody',overlay).scrollTop
 svcRun(method,params,()=>{
  svcOpen(current)
  const target=$$('button',overlay).find(el=>el.dataset.act===action)
  if(target)place(target)
  $('.panelBody',overlay).scrollTop=y
 })
}
function svcHandle(action,el){
 const [,op,id,arg]=action.split(':')
 if(modal?.serviceRequest)return
 const state=svcState()
 switch(op){
 case 'open':return svcOpen(id)
 case 'plugin':return pluginAction(id,arg,el)
 case 'pick':if(id==='library')svcLibraryPicker();return
 case 'share':return svcShare(id,arg)
 case 'consent':return svcShare(id,arg,true)
 case 'watch':return svcWatch(byId[id])
 case 'mutate':return svcConfirmWatch(modal.media,id,arg)
 case 'write':return svcWrite(modal.media,id,arg)
 case 'history':return svcHistory(id,arg)
 case 'record':{
  const media=modal.records[+id]?.media
  if(media){register([media]);go('detail',{id:media.id})}
  return
 }
 case 'tracking':return go('settings',{section:'tracking'})
 case 'library':
  return svcRun('svc.set',{key:'library',value:modal.options[+id]},()=>svcDismiss('媒体库来源已更新'))
 case 'list':
  el.setAttribute('aria-checked',el.getAttribute('aria-checked')!=='true');return
 case 'saveLists':{
  const ids=modal.options.filter((_,i)=>$('[data-act="svc:list:'+i+'"]',overlay).getAttribute('aria-checked')==='true').map(a=>a.id)
  return svcRun('svc.select',{ids},()=>svcDismiss('已更新片单'))
 }
 case 'basic':
  prefs.basic=id==='on'
  persist();hideSheet();redrawAt(document.activeElement);return
 case 'clear':return svcRun('svc.clear',{},()=>svcDismiss('已清除服务缓存'))
 case 'cloud':
  svcSheet('cloud','云媒体库','')
  return svcRun('svc.set',{key:'cloudLibrary',value:!state.cloudLibrary},()=>svcDismiss())
 case 'set':return svcUpdate('svc.set',{key:id,value:!state[id]},action)
 case 'test':
  return svcRun('svc.test',{provider:id},()=>{
   const alert=$('.svc-message',overlay)
   alert.hidden=false;alert.textContent=svcNames[id]+' 连接正常，账户可访问。'
   alert.scrollIntoView({block:'nearest'})
  },{state:false,message:'正在检查访问权限…'})
 case 'replace':return svcForm(id)
 case 'submit':{
  const data={}
  for(const input of $$('input',overlay)){
   data[input.name]=input.value
   if(input.type==='password')input.value=''
  }
  if(id==='install')return svcRun('svc.install',data,()=>{
   svcOpen('extensions');note('扩展已安装')
  },{message:'正在验证扩展…'})
  return svcRun('svc.connect',{...data,provider:id},()=>{
   svcAccount(id);note(svcNames[id]+' 已连接')
  },{message:'正在验证账户…'})
 }
 case 'disconnect':return svcSheet('disconnect','断开 '+svcNames[id],svcInfo('将移除此资料中保存的授权。你仍可在服务商的账户设置中撤销已签发的令牌。')+
   svcButtons('forget:'+id,'断开连接','svc:open:'+id,'取消',true))
 case 'forget':return svcRun('svc.disconnect',{provider:id},()=>svcDismiss('已断开连接'))
 case 'enable':{
  const addon=state.addons.find(a=>a.id===id)
  if(addon)svcUpdate('svc.enable',{id,enabled:!addon.enabled},action)
  return
 }
 case 'remove':{
  const addon=state.addons.find(a=>a.id===id)
  if(addon)svcSheet('remove','移除扩展',svcInfo('移除「'+addon.name+'」及其安装链接？')+
   svcButtons('uninstall:'+id,'移除扩展','svc:open:extensions','取消',true))
  return
 }
 case 'uninstall':return svcRun('svc.uninstall',{id},()=>svcOpen('extensions'))
 case 'season':return svcEpisodes(modal.media,modal.files,+id)
 case 'play':return svcStart(modal.media,modal.files[+id])
 }
}
function handleServices(action,el){
 if(!action.startsWith('svc:'))return false
 if(action==='svc:retry'){mountServices();return true}
 if(svcData)svcHandle(action,el)
 else loadServices().then(()=>svcHandle(action,el)).catch(error=>note(error.message))
 return true
}

async function loadServicePosters(results,items){
 const cards=$$('.tile .art',results)
 const jobs=[]
 items.forEach((item,i)=>{
  if(item.hasPoster&&cards[i]&&!item.poster)jobs.push([item,cards[i]])
 })
 async function work(){
  while(jobs.length){
   const [item,art]=jobs.shift()
   if(!art.isConnected)return
   try{
    const image=await rpc('svc.poster',{id:item.serviceId})
    if(art.isConnected&&/^data:image\/(?:jpeg|png);base64,/.test(image)){
     item.poster=image
     const holder=$('.noArt',art)
     if(holder)holder.outerHTML=img(image)
    }
   }catch{/* The built-in artwork placeholder stays visible. */}
  }
 }
 await Promise.all(Array.from({length:Math.min(jobs.length,3)},work))
}
function svcStart(media,file){
 if(!file)return
 const source={id:file.id,ticket:file.ticket,name:file.name,provider:'service',addonName:svcNames[media.provider]}
 return startPlayback({media:{...media,poster:''},source,season:file.season??1,episode:file.episode??1,resume:true})
}
function svcEpisodes(media,files,season){
 const seasons=[...new Set(files.map(f=>f.season))].sort((a,b)=>a-b)
 const list=files.map((file,i)=>[file,i]).filter(([file])=>file.season===season).sort(([a],[b])=>a.episode-b.episode)
 const tabs=seasons.map(s=>act('svc:season:'+s,'',s?'第 '+s+' 季':'特别篇','chip',s?'第 '+s+' 季':'特别篇',
  'aria-pressed="'+(s===season)+'"')).join('')
 const entries=list.map(([file,i])=>svcLine('play:'+i,'第 '+file.episode+' 集 · '+file.name,'',file.resolution)).join('')
 svcSheet('episodes',media.name,`<div class="filters svc-seasons">${tabs}</div>`+svcGroup('',entries),'[aria-pressed="true"]')
 modal.media=media;modal.files=files
}
function servicePlay(media){
 if(!media.tv)return svcStart(media,{id:media.id,ticket:media.serviceId,name:media.name})
 svcSheet('series',media.name,'')
 svcRun('svc.files',{id:media.serviceId},files=>{
  if(!files.length)return svcSheet('episodes',media.name,svcInfo('此服务器上暂无可播放的剧集。'))
  svcEpisodes(media,files,files.find(f=>f.season>0)?.season??0)
 },{state:false,message:'正在读取剧集…'})
}


// Access is scoped to the connected account. Browsing a library never grants write access.
const svcScrobblers=['trakt','simkl']
const svcHasPermission=(provider,scope)=>svcState()[provider]&&svcState().tracking?.[provider]?.[scope]===true
const svcCanTrack=media=>!!media&&!media.serviceId&&['movie','series'].includes(media.type)&&/^(?:tmdb:|tt)[0-9]{1,12}$/.test(media.key)
const svcIdentity=media=>({type:media.type,key:media.key})
function serviceTrackerRow(media){
 if(!svcCanTrack(media)||!svcScrobblers.some(id=>svcHasPermission(id,'watchlist')))return ''
 return row('svc:watch:'+media.id,'list-checks','管理追踪片单')
}
function serviceHistoryButton(){
 if(!svcScrobblers.some(id=>svcState()[id]))return ''
 return act('svc:open:history','cloud','追踪记录','minor')
}
const svcPlaybackQueues=new Map(),svcPlaybackSessions=new WeakMap()
function servicePlayback(player,phase){
 if(!prefs.history||!player?.session||!svcCanTrack(player.m)||!player.observed||
    !(player.total>0)||!(player.pos>0)||!Number.isFinite(player.pos)||!Number.isFinite(player.total))return
 const progress=player.ended?100:Math.min(100,Math.round(player.pos/player.total*10000)/100)
 for(const provider of svcScrobblers){
  if(!svcHasPermission(provider,'progress'))continue
  if(!svcPlaybackSessions.has(player))svcPlaybackSessions.set(player,{})
  const session=svcPlaybackSessions.get(player)[provider]??={}
  if(session.complete||session.phase===phase||session.phase==='stop'&&phase==='pause')continue
  // A close can emit saveProgress and pagehide for the very same frame.
  if(session.phase==='stop'&&phase==='start'&&session.progress===progress)continue
  if(!session.phase&&phase==='stop'&&!player.ended)continue
  session.phase=phase;session.progress=progress
  const params={provider,phase,session:player.session,media:svcIdentity(player.m),season:player.season,episode:player.e,progress}
  const queue=svcPlaybackQueues.get(provider)||Promise.resolve()
  svcPlaybackQueues.set(provider,queue.then(async()=>{
   if(session.complete||!prefs.history||!svcHasPermission(provider,'progress'))return
   try{
    const result=await rpc('svc.scrobble',params)
    session.complete=!!result.complete
   }catch(error){
    if(!session.warned&&error.code!=='cancelled')note(svcNames[provider]+' 未能同步进度，请检查账户连接')
    session.warned=true
   }
  }))
 }
}


function svcShare(provider,scope,consent=false){
 const enabled=!svcHasPermission(provider,scope)
 if(enabled&&!consent){
  const name=svcNames[provider]
  const info=scope==='progress'?
   '播放、暂停、恢复和退出时，向 '+name+' 发送影片编号、集数及播放百分比。服务可能自动标记已看。已暂停本机记录时不发送，已有本机记录不会补传。':
   '可从影片的「更多操作」手动更改 '+name+' 片单。每次更改都要确认。本机片单和收藏不会自动同步。'
  return svcSheet('consent',scope==='progress'?'开启进度上报':'允许编辑片单',svcInfo(info)+
   svcButtons('consent:'+provider+':'+scope,'确认开启','svc:open:'+provider))
 }
 svcRun('svc.sharing',{provider,scope,enabled,consent},()=>svcAccount(provider))
}
function svcWatch(media){
 if(!svcCanTrack(media))return
 const trakt=svcHasPermission('trakt','watchlist')?svcGroup('Trakt',
  svcLine('mutate:trakt:add','加入想看')+svcLine('mutate:trakt:remove','移出想看')):''
 const simkl=svcHasPermission('simkl','watchlist')?svcGroup('Simkl',
  svcLine('mutate:simkl:add','加入计划观看','仅支持加入，移除可能连同历史记录一起删除')):''
 svcSheet('watch',media.name,trakt+simkl)
 modal.media=media
}
function svcConfirmWatch(media,provider,action){
 const remove=action==='remove'
 const change=provider==='simkl'?'移至 Simkl「计划观看」':remove?'从 Trakt「想看」移除':'加入 Trakt「想看」'
 svcSheet('confirmWatch','确认更改追踪片单',svcInfo('将「'+media.name+'」'+change+'？')+
  (provider==='simkl'?svcInfo('若该影片已在 Simkl 的其他片单中，会改变其观看状态。'):'')+
  svcButtons('write:'+provider+':'+action,remove?'确认移除':'确认加入','svc:watch:'+media.id,'取消',remove))
 modal.media=media
}
function svcWrite(media,provider,action){
 svcRun('svc.watchlist',{provider,media:svcIdentity(media),action,confirmed:true},response=>{
  modal.serviceChanged=true
  const message=response.result==='existing'?'该影片已在片单中':action==='remove'?'已移出想看':'已加入片单'
  svcDismiss(svcNames[provider]+' · '+message)
 },{state:false,message:'正在提交片单变更…'})
}
function svcHistory(provider,mode){
 if(!provider)return svcDismiss('请先连接 Trakt 或 Simkl')
 const title=svcNames[provider]
 const progress=mode==='progress'
 const tabs=svcScrobblers.filter(id=>svcState()[id])
 const choose=(id,name,selected)=>act('svc:history:'+id,'',name,'chip',name,'aria-pressed="'+selected+'"')
 const actions=`<div class="filters svc-seasons">${tabs.length>1?tabs.map(id=>choose(id+':'+mode,svcNames[id],id===provider)).join(''):''}
  ${choose(provider+':history','最近观看',!progress)}${choose(provider+':progress','观看进度',progress)}</div>`
 svcSheet('history',title+' · 追踪记录',actions)
 svcRun('svc.history',{provider,mode},records=>{
  const rows=records.map((record,index)=>{
   const date=new Date(record.date)
   const detail=[record.media.tv&&record.episode?fmtEp(record.episode,record.season):record.media.year,
    Number.isNaN(date.getTime())?'':date.toLocaleDateString('zh-CN')].filter(Boolean).join(' · ')
   return svcLine('record:'+index,record.media.name,detail,progress?record.progress+'%':'')
  }).join('')
  const caption=provider==='simkl'&&!progress?'每部影片仅展示最近一次观看记录':'最近的追踪记录'
  svcSheet('history',title+' · 追踪记录',actions+(rows?svcGroup(caption+' · 最多 100 条',rows):
   svcInfo(progress?'账户中暂无未看完的影片。':'账户中暂无可展示的观看记录。')),'[aria-pressed="true"]')
  modal.records=records
 },{state:false,message:'正在读取追踪记录…'})
}

