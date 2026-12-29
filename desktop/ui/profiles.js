'use strict'
const profileIcon=n=>`<span class="profilePic" style="filter:hue-rotate(${n*61}deg)">${$('.top .avatar').innerHTML.replaceAll('avSky','avSky'+n+'p')}</span>`
function profileSettings(){
 const me=activeProfile()
 return `<div class="yourProfile">${profileIcon(me.color)}<div><h3>${esc(me.name)}</h3><p>${me.id==='main'?'主资料':'个人资料'} · 正在使用</p></div>${act('user:edit:'+me.id,'pencil','编辑','minor')}</div>`+
 prefGroup('管理个人资料',local.profiles.map(p=>`<button class="setting" data-act="user:manage:${p.id}">${profileIcon(p.color)}<span class="settingMain"><b>${esc(p.name)}</b><small>${p.id==='main'?'主资料':'本机资料'}${p.id===local.active?' · 正在使用':''}</small></span><span class="value">${icon('chevron-right')}</span></button>`).join('')+
 (local.profiles.length<6?prefRow('user:create','plus','添加个人资料','独立保留片单、播放记录和快捷键',local.profiles.length+' / 6'):''))+
 `<p class="cfgFoot">这些资料保存在这台电脑。可通过右上角头像快速切换。</p>`
}
function account(){
 sheet('切换个人资料',local.profiles.map(p=>`<button class="modal-row ${p.id===local.active?'active':''}" data-act="user:switch:${p.id}">${profileIcon(p.color)}<span class="flex">${esc(p.name)}</span>${p.id===local.active?icon('check'):''}</button>`).join('')+
 (local.profiles.length<6?row('user:create','plus','添加个人资料'):'')+row('cfg:profiles','settings','管理个人资料')+row('library','bookmark','我的片单')+row('history','history','观看历史'),'pop')
}
async function userAction(action){
 const [,op,key,from]=action.split(':'),p=local.profiles.find(u=>u.id===key)
 switch(op){
 case 'create':case 'edit':{
  const color=p?.color??(local.profiles.length%6)
  sheet(p?'编辑个人资料':'新建个人资料',`<form id="userForm"><div class="profileColors">${Array.from({length:6},(_,i)=>`<button type="button" data-act="user:color:${i}" aria-label="头像 ${i+1}" aria-pressed="${i===color}">${profileIcon(i)}</button>`).join('')}</div>
  <label>名称<input autocomplete="off" id="userName" maxlength="16" placeholder="为个人资料命名" value="${esc(p?.name||'')}" required></label>
  <div class="askActions"><button type="button" class="pill glass" data-act="close">取消</button><button type="submit" class="pill primary">${p?'保存':'创建'}</button></div></form>`,'','#userName')
  $('#userForm').onsubmit=e=>{
   e.preventDefault()
   const name=$('#userName').value.trim(),color=Number($('.profileColors [aria-pressed=true]').dataset.act.split(':')[2])
   if(!name||local.profiles.some(u=>u.name===name&&u!==p)){note(name?'这个名称已被使用':'请填写名称');return}
   if(p)Object.assign(p,{name,color})
   else if(local.profiles.length<6)local.profiles.push({id:crypto.randomUUID().replaceAll('-',''),name,color,prefs:startingPrefs()})
   persist();hideSheet();go('settings',{section:'profiles'});note(p?'个人资料已保存':'已创建「'+name+'」')
  };return
 }
 case 'color':$$('.profileColors button').forEach((b,i)=>b.setAttribute('aria-pressed',i===+key));return
 case 'manage':sheet(p.name,(p.id===local.active?'':row('user:switch:'+key,'users','切换到此资料'))+row('user:edit:'+key,'pencil','编辑名称和头像')+(local.profiles.length>1?row('user:copy:'+key,'copy','从其他资料复制设置'):'')+(p.id!=='main'&&p.id!==local.active?row('user:delete:'+key,'trash-2','删除资料'):''),'small');return
 case 'switch':switchProfile(key);return
 case 'copy':sheet('复制设置到「'+p.name+'」','<p class="hint">选择要复制的资料。只覆盖播放、布局、外观和快捷键偏好，保留片单、历史和来源授权。</p>'+local.profiles.filter(u=>u.id!==p.id).map(u=>row('user:copyFrom:'+key+':'+u.id,'copy',u.name)).join(''));return
 case 'copyFrom':{
  const data=local.profiles.find(u=>u.id===from).prefs
  const options=Object.keys({...startingPrefs(),...cfgFields,homeOrder:[],ambient:false,oled:false,rememberGain:false}).filter(k=>!['activity','watched','following','likes','downloads','seasons','p2p','lists','positions','saved','drive','only'].includes(k))
  for(const k of options)if(k in data)p.prefs[k]=JSON.parse(JSON.stringify(data[k]))
  persist();hideSheet();redrawAt(document.activeElement);note('已复制到「'+p.name+'」');return
 }
 case 'delete':sheet('删除「'+p.name+'」','<p class="hint">清除本机片单、观看记录、账户连接、下载任务和偏好。已下载的视频与网盘文件会保留。尚未完成的任务会失去续传记录。</p>'+row('close','x','取消')+row('user:remove:'+key,'trash-2','确认删除'),'small');return
 case 'remove':if(!p||p.id==='main'||p.id===local.active)return
  if(!await persist())return
  try{await rpc('state.remove',{id:key})}
  catch(error){note(error.message);return}
  local.profiles=local.profiles.filter(u=>u.id!==key)
  hideSheet();go('settings',{section:'profiles'});note('已删除资料');return
 }
}
let lastInput=Date.now()
for(const type of ['pointermove','keydown','wheel'])window.addEventListener(type,()=>{lastInput=Date.now()},{passive:true})
function ambient(){
 if(modal||playing)return
 if(!heroes.length){note('暂无可用的剧照');lastInput=Date.now();return}
 sheet('环境屏保',`<button class="ambient" data-act="close" aria-label="退出屏保">${img(byId[heroes[heroNo]].bg)}<span>${$('#topClock').textContent}</span><b>${esc(byId[heroes[heroNo]].name)}</b></button>`,'ambientView')
 lastInput=Date.now()
}
setInterval(()=>{if(prefs.ambient&&!document.hidden&&Date.now()-lastInput>300000)ambient()},30000)
function cfgAction(action,el){
 const [a,x,y]=action.split(':')
 switch(a){
 case 'cfg':hideSheet();changePanel(x,el);return
 case 'layoutMode':prefs.layout=x;break
 case 'playTab':view.playSection=x;break
 case 'homeRows':homeRows();return
 case 'homeRow':{
  const i=prefs.homeOrder.indexOf(+y),j=i+(x==='up'?-1:1),field=homeSections()[+y][4]
  if(x==='see')prefs[field]=!prefs[field]
  else if(j>=0&&j<prefs.homeOrder.length)[prefs.homeOrder[i],prefs.homeOrder[j]]=[prefs.homeOrder[j],prefs.homeOrder[i]]
  persist();homeRows('[data-act="homeRow:see:'+y+'"]',$('.panelBody',overlay).scrollTop);return
 }
 case 'homeRowsReset':delete prefs.homeOrder;persist();homeRows();return
 case 'flag':prefs[x]=!prefs[x];break
 case 'choice':{
  const [n,ic,items]=cfgFields[x]
  sheet(n,items.map(([value,label],i)=>row('choiceSet:'+x+':'+i,'',label,value===(prefs[x]??items[0][0]))).join(''),'small','.active');return
 }
 case 'choiceSet':prefs[x]=cfgFields[x][2][+y][0];hideSheet();el=document.activeElement;break
 case 'captionStyle':subtitleStyleMenu();return
 case 'ambient':ambient();return
 case 'privacy':sheet('隐私与本地数据','<p class="hint">个人资料、片单、播放历史和偏好保存在此电脑。在线播放、查找字幕和使用已连接的服务时，会向相应服务请求数据。网盘转存会更改云端文件。P2P 默认关闭，开启后可能向其他节点上传片段。</p>'+row('close','check','知道了'));return
 case 'about':sheet('CloudTV 电脑版','<p class="hint">Windows 与 macOS 共用同一套界面。影视资料与图片来源于 TMDB。本产品使用 TMDB API，未经 TMDB 认可或认证。</p><p class="hint">图标来自 Lucide。使用 Qt、libmpv、libtorrent 及 PanSou。许可信息见安装目录。</p>'+row('close','check','关闭'));return
 }
 persist();redrawAt(el)
}
