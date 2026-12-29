'use strict'
// Installation never starts a provider. The manager and each pinned script have separate controls.
const pluginState=()=>svcState().plugins
const pluginProviders=()=>pluginState().repos.flatMap(repo=>repo.providers)
const pluginCount=()=>pluginState()?.enabled&&pluginState().available?pluginProviders().filter(p=>p.enabled).length:0
const pluginNames=provider=>[provider.version,provider.origin].filter(Boolean).join(' · ')
function pluginManager(focus=''){
 const state=pluginState()
 const list=providers=>providers.map(p=>{
  const hint=!p.available?'此提供者不支持当前平台或已由仓库停用':pluginNames(p)
  return svcLine('plugin:provider:'+p.id,p.name,hint,'',p.enabled&&state.enabled)
 }).join('')
 const groups=state.group?state.repos.map(r=>svcGroup(r.name,list(r.providers))).join(''):
  state.repos.length?svcGroup('提供者',list(pluginProviders())):''
 const repositories=state.repos.map(r=>svcLine('plugin:repo:'+r.id,r.name,pluginNames(r),r.providers.length+' 个提供者')).join('')
 const availability=state.available?'插件按需接收 TMDB 编号、季和集数。支持公开 HTTPS GET 请求和无需额外请求头的 HTTPS 视频链接，不支持 Android DEX 或专用宿主接口。':
  '当前系统未启用插件隔离环境。为保护本机数据，插件不能运行。'
 svcSheet('plugins','插件',svcInfo(availability)+
  svcGroup('插件设置',svcLine('plugin:enabled','启用插件','允许已确认的提供者参与查源','',state.enabled)+
   svcLine('plugin:group','按仓库分组','','',state.group))+
  svcGroup('仓库',repositories+svcLine('plugin:add','添加仓库','使用 HTTPS 仓库或 manifest.json 链接'))+groups,
  focus?'[data-act="'+focus+'"]':'')
}
function pluginForm(){
 svcSheet('pluginForm','添加 Nuvio JS 仓库',svcInfo('只添加你信任的仓库。将下载清单与 JavaScript 文件用于校验，安装前不会运行脚本。')+
  '<label class="svc-field"><span>仓库地址</span><input id="pluginURL" autocomplete="off" spellcheck="false" maxlength="8192" placeholder="https://…/manifest.json"></label>'+
  svcButtons('plugin:preview','读取并校验','svc:open:plugins'),'input')
 $('#pluginURL',overlay).onkeydown=e=>{
  if(!e.isComposing&&e.key==='Enter'){e.preventDefault();$('.svc-primary',overlay).click()}
 }
}
function pluginDetails(repo,preview=null){
 const info=[repo.origin,repo.version,repo.author].filter(Boolean).join(' · ')
 const body=svcInfo(info)+svcGroup('脚本校验值 · SHA-256',repo.providers.map(p=>
  `<div class="svc-line"><span>${esc(p.name)}${p.available?'':' · 不可用'}<small>${esc(pluginNames(p))}</small>
   <small>${esc(p.sha256)}</small></span></div>`).join(''))
 if(preview){
  const hint=preview.update?'更新会替换旧仓库。新增或内容变更的脚本默认停用，需重新确认。':'脚本保存在本机，默认停用。启用每个提供者时会再次显示校验值。'
  svcSheet('pluginConfirm',repo.name,body+svcInfo(hint)+
   svcButtons('plugin:confirm',preview.update?'确认更新':'确认安装','svc:open:plugins'))
  modal.pluginToken=preview.token
  return
 }
 svcSheet('pluginDetails',repo.name,body+row('svc:plugin:preview:'+repo.id,'refresh-cw','检查更新')+
  row('svc:plugin:remove:'+repo.id,'trash-2','移除仓库')+row('svc:open:plugins','arrow-left','返回插件管理'))
}
function pluginPreview(id){
 const params=id?{id}:{url:$('#pluginURL',overlay).value.trim()}
 if(!id)$('#pluginURL',overlay).value=''
 svcRun('svc.plugin.preview',params,result=>pluginDetails(result.repo,result),
  {state:false,message:'正在读取仓库与校验脚本…'})
}
function pluginSave(op,params,label,focus=''){
 svcRun('svc.plugin.'+op,params,()=>{
  pluginManager(focus)
  if(label)note(label)
 })
}
function pluginEnable(provider){
 if(!pluginState().available){note('插件隔离环境不可用');return}
 if(provider&&!provider.available){note('此提供者不可用');return}
 if(provider&&!pluginState().enabled){note('请先启用插件');return}
 const info=provider?svcInfo(pluginNames(provider))+svcInfo('SHA-256　'+provider.sha256)+
  svcInfo('查源时将运行此脚本，向其提供 TMDB 编号、季和集数。脚本可以向公开 HTTPS 服务发送 GET 请求。'):
  svcInfo('查源时，已启用的提供者可在隔离环境运行并访问公开 HTTPS 数据。关闭插件会停止新请求，保留提供者选择。')
 svcSheet('pluginEnable',provider?'启用「'+provider.name+'」':'启用插件',info+
  svcButtons('plugin:allow'+(provider?':'+provider.id:''),'同意并启用','svc:open:plugins'))
}
function pluginAction(op,id,el){
 const state=pluginState()
 const repo=state.repos.find(r=>r.id===id)
 const provider=pluginProviders().find(p=>p.id===id)
 switch(op){
 case 'add':return pluginForm()
 case 'preview':return pluginPreview(id)
 case 'confirm':return pluginSave('confirm',{token:modal.pluginToken,confirmed:true},'仓库已保存')
 case 'repo':if(repo)pluginDetails(repo);return
 case 'remove':
  if(repo)svcSheet('pluginRemove','移除仓库',svcInfo('将移除「'+repo.name+'」及其全部提供者和脚本。')+
   svcButtons('plugin:forget:'+id,'确认移除','svc:plugin:repo:'+id,'取消',true))
  return
 case 'forget':return pluginSave('remove',{id,confirmed:true},'已移除仓库')
 case 'group':return pluginSave('group',{value:!state.group},'',el.dataset.act)
 case 'enabled':
  if(state.enabled)return pluginSave('enabled',{value:false},'已关闭插件',el.dataset.act)
  return pluginEnable()
 case 'provider':
  if(!provider)return
  if(provider.enabled)return pluginSave('provider',{id,value:false},'已停用提供者',el.dataset.act)
  return pluginEnable(provider)
 case 'allow':
  if(id&&provider)return pluginSave('provider',{id,sha256:provider.sha256,value:true,consent:true},
   '已启用提供者','svc:plugin:provider:'+id)
  if(!id)return pluginSave('enabled',{value:true,consent:true},'已启用插件','svc:plugin:enabled')
 }
}

