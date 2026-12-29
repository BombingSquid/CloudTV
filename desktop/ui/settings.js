'use strict'
const panels=[
 ['profiles','circle-user-round','个人资料'],['appearance','palette','外观'],['layout','panels-top-left','布局'],['content','compass','内容与发现'],
 ['player','circle-play','播放'],['keys','keyboard','快捷键'],['drives','cloud','片源与网盘'],['downloads','download','下载与存储'],
 ['integrations','blocks','集成'],['tracking','history','追踪'],['advanced','sliders-horizontal','高级'],['about','info','关于']
]
const prefRow=(a,ico,n,detail='',value='',on=null)=>`<button class="setting" data-act="${a}" aria-label="${esc(n)}" ${on!=null?'role="switch" aria-checked="'+!!on+'"':''}>${ico?icon(ico):''}<span class="settingMain"><b>${esc(n)}</b>${detail?'<small>'+esc(detail)+'</small>':''}</span>${on==null?`<span class="value">${esc(value)}${icon('chevron-right')}</span>`:'<span class="toggle"><i></i></span>'}</button>`
const prefGroup=(title,inner)=>`<section class="cfgGroup">${title?'<h3>'+esc(title)+'</h3>':''}<div class="settingBox">${inner}</div></section>`
const cfgCheck=(id,ico,n,hint='')=>prefRow('flag:'+id,ico,n,hint,'',!!prefs[id])
const cfgFields={
 theme:['主题色','palette',[['black','云白'],['ice','冰蓝'],['violet','浅紫'],['amber','琥珀'],['mint','薄荷绿']]],
 font:['字体大小','type',[['normal','标准'],['large','大号'],['small','紧凑']]],
 skin:['设置样式','panels-top-left',[['cards','分组'],['flat','列表']]],
 density:['海报大小','grid-2x2',[['standard','标准'],['small','小'],['large','大']]],
 radius:['卡片圆角','square-round-corner',[['normal','标准'],['small','小圆角'],['none','直角']]],
 poster:['继续观看样式','gallery-horizontal-end',[['land','横版剧照'],['wide','宽幅剧照'],['portrait','竖版海报']]],
 details:['详情页布局','panels-top-left',[['full','沉浸式'],['compact','紧凑']]],
 preferredQuality:['首选清晰度','monitor-play',[['auto','自动'],['4K','4K'],['1080','1080P'],['720','720P']]],
 player:['默认播放器','monitor-play',[['mpv','内置 MPV'],['external','外部播放器']],'本地文件使用系统播放器，网络播放需要安装 mpv'],
 aspect:['画面比例','proportions',pvAspects.map(a=>a.slice(0,2))],
 audioLanguage:['首选音轨','audio-lines',[['original','原声'],['zh','中文'],['en','英文']]],
 subtitleLanguage:['首选字幕','captions',[['off','默认关闭'],['zh','简体中文'],['zh-Hant','繁体中文'],['en','英文'],['dual','中英双语']]],
 subBackup:['备选字幕','languages',[['en','英文'],['zh','简体中文'],['zh-Hant','繁体中文'],['off','关闭']]],
 seekSeconds:['快进与快退步长','fast-forward',pvSteps.map(n=>[n,n+' 秒'])],
 skipDelay:['下一集倒计时','timer',[5,10,15,30].map(n=>[n,n+' 秒'])],
 buffer:['前向缓冲','database',[['auto','自动'],['small','30 秒'],['medium','60 秒'],['large','120 秒']]],
 cache:['播放缓存','hard-drive',[['auto','自动'],['0','关闭'],['256','256 MB'],['512','512 MB'],['1024','1 GB']]],
 mix:['音频输出','volume-2',[['auto','自动'],['stereo','立体声'],['surround','多声道']]],
 p2pCache:['磁力缓存上限','hard-drive',[['auto','自动'],['1','1 GB'],['2','2 GB'],['5','5 GB']]],
 p2pSpeed:['上传限速','arrow-up-from-line',[['auto','不限速'],['1','1 MB/s'],['3','3 MB/s'],['5','5 MB/s']]]
}
function cfgChoice(id){
 const [label,ico,values,hint]=cfgFields[id]
 return prefRow('choice:'+id,ico,label,hint,(values.find(([v])=>prefs[id]===v)||values[0])[1])
}
const playPrefs={
 engine:['播放器','monitor-play',()=>cfgChoice('player')+prefRow('speed','gauge','默认倍速','',prefs.speed+'×')+cfgCheck('history','history','记录观看进度','保存到当前个人资料，可从首页或历史记录继续观看')+cfgCheck('autoResume','rotate-ccw','从上次位置继续播放')],
 source:['选源','layers',()=>cfgCheck('autoSource','zap','自动选择可用版本','关闭后，首次播放会先打开片源列表')+cfgChoice('preferredQuality')+cfgCheck('rememberSource','history','记住上次选择的片源')+prefRow('cfg:drives','cloud','片源与网盘','默认网盘、来源筛选和授权管理')],
 next:['下一集','skip-forward',()=>cfgCheck('autoplay','skip-forward','自动播放下一集')+cfgChoice('skipDelay')+cfgCheck('showNext','list-video','首页显示接下来观看')],
 skips:['跳过片段','fast-forward',()=>cfgCheck('skipIntro','skip-forward','自动跳过片头','使用片源章节或 Anime-Skip 时间点')+cfgCheck('skipCredits','fast-forward','自动跳过片尾','使用片源章节或 Anime-Skip 时间点')+prefRow('cfg:integrations','blocks','设置动画跳过服务','Anime-Skip')],
 ui:['播放器界面','sliders-horizontal',()=>cfgChoice('seekSeconds')+cfgCheck('seekPreview','film','进度条预览')+prefRow('cfg:keys','keyboard','快捷键','配置播放、音量、选集和字幕操作')],
 audio:['音频','audio-lines',()=>cfgChoice('audioLanguage')+cfgChoice('mix')+cfgCheck('nightMode','moon','夜间模式')+cfgCheck('rememberGain','volume-2','记住音量增益')],
 subs:['字幕','captions',()=>cfgChoice('subtitleLanguage')+cfgChoice('subBackup')+prefRow('captionStyle','type','字幕样式','字号、颜色、描边、背景和位置')+cfgCheck('autoSub','search','自动搜索在线字幕')],
 video:['视频','monitor',()=>cfgChoice('aspect')+cfgCheck('hw','cpu','硬件解码','下一次打开视频时生效')],
 buffer:['缓冲与网络','database',()=>cfgChoice('buffer')+cfgChoice('cache')],
 p2p:['P2P','magnet',()=>prefRow('src:p2p','magnet','免费磁力播放','使用设备的上传带宽，默认关闭','',prefs.p2p)+cfgChoice('p2pCache')+cfgChoice('p2pSpeed')]
}
function playbackSettings(){
 const sections=Object.keys(playPrefs).filter(k=>!prefs.basic||['engine','next','ui','audio','subs','video'].includes(k))
 if(!sections.includes(view.playSection))view.playSection='engine'
 const active=playPrefs[view.playSection]
 return `<div class="cfgPills">${sections.map(k=>act('playTab:'+k,'',playPrefs[k][0],'chip',playPrefs[k][0],`aria-pressed="${view.playSection===k}"`)).join('')}</div>`+
 prefGroup(active[0],active[2]())
}
function layoutSettings(){
 const modes=[['modern','现代视图'],['grid','网格视图'],['classic','经典视图']]
 return `<div class="layoutModes">${modes.map(([id,n])=>`<button data-act="layoutMode:${id}" aria-pressed="${id===prefs.layout}"><span class="layoutMini ${id}">${Array.from({length:8},(_,i)=>img(Object.values(byId).filter(m=>m.bg)[i]?.bg)).join('')}</span><b>${n}${id===prefs.layout?icon('circle-check'):''}</b></button>`).join('')}</div>`+
 (prefs.basic?'':prefGroup('首页',prefRow('homeRows','list-ordered','栏目管理','调整顺序和可见性')+cfgCheck('showHero','image','显示焦点区块')+cfgCheck('autoSlide','repeat-2','自动轮播推荐')+cfgCheck('showSummary','text','显示剧情简介')+cfgCheck('showScore','star','显示影片评分')+cfgCheck('showRank','chart-no-axes-column','显示榜单排名'))+
 prefGroup('继续观看',cfgCheck('showContinue','history','显示继续观看')+cfgChoice('poster')+cfgCheck('showProgress','timer','显示进度条')+cfgCheck('hideSpoilers','eye-off','模糊未看剧照'))+
 prefGroup('海报与详情',cfgChoice('density')+cfgChoice('radius')+cfgCheck('showTitle','type','显示海报下方的片名')+cfgChoice('details')+cfgCheck('showCast','users','显示演职人员')+cfgCheck('showRelated','film','显示相似作品')))
}
function homeRows(focus='',top=0){
 const rows=homeSections(),order=prefs.homeOrder??=[0,1,2,3,4,5,6,7,8,9]
 sheet('首页栏目',order.map((i,idx)=>`<div class="homeRow">${act('homeRow:see:'+i,prefs[rows[i][4]]?'eye':'eye-off',rows[i][0],'minor',rows[i][0],'aria-pressed="'+prefs[rows[i][4]]+'"')}${act('homeRow:up:'+i,'chevron-up','','tool','上移'+rows[i][0],idx?'':'disabled')}${act('homeRow:down:'+i,'chevron-down','','tool','下移'+rows[i][0],idx<order.length-1?'':'disabled')}</div>`).join('')+row('homeRowsReset','rotate-ccw','恢复默认顺序'),'side',focus)
 $('.panelBody',overlay).scrollTop=top
}
function settings(){
 const current=view.section||'profiles',sel=current
 const title=panels.find(p=>p[0]===sel)[2]
 let body
 switch(current){
 case 'keys':body=shortcutSettings();break
 case 'profiles':body=profileSettings();break
 case 'layout':body=layoutSettings();break
 case 'player':body=playbackSettings();break
 case 'appearance':body=prefGroup('主题与显示',cfgChoice('theme')+cfgCheck('oled','moon','纯黑背景')+cfgChoice('skin')+cfgCheck('motion','zap','界面动效')+cfgCheck('showClock','clock-3','在顶部显示时钟')+cfgCheck('ambient','sunset','环境屏保','空闲时展示精选剧照')+prefRow('ambient','image','预览屏保'))+prefGroup('字体',cfgChoice('font'));break
 case 'drives':body=driveSettings();break
 case 'downloads':body=downloadSettings();break
 case 'integrations':body=servicesSettings(current)+metadataSettings()+animeSettings();break
 case 'advanced':body=servicesSettings(current)+diagnosticSettings();break
 case 'about':body=`<div class="aboutLogo">${$('#logo').innerHTML}<p>CloudTV 电脑版 · ${apple?'macOS':/Win/.test(navigator.platform)?'Windows':'Linux'} · ${esc(api.version)}</p></div>`+
 prefGroup('应用信息',prefRow('about','info','关于 CloudTV','影视资料、图标与许可')+prefRow('privacy','shield-check','隐私与本地数据','个人资料、网盘授权与外部服务'));break
 default:body=servicesSettings(current)
 }
 return `<div class="settingsLayout"><aside><h1>设置</h1><nav aria-label="设置分类">${panels.map(([id,ic,n])=>act('cfg:'+id,ic,n,'cfgItem',n,sel===id?'aria-current="page"':'')).join('')}</nav></aside>
 <section class="cfgContent"><h2>${title}</h2>${body}</section></div>`
}
function changePanel(section,el){
 if(view.page!=='settings')return go('settings',{section},el)
 const old=$('.settingsLayout aside nav'),top=old.scrollTop,left=old.scrollLeft
 view={page:'settings',section}
 display()
 const nav=$('.settingsLayout aside nav')
 nav.scrollTop=top;nav.scrollLeft=left
 const chosen=$('.cfgItem[aria-current]')
 if(chosen){place(chosen);chosen.scrollIntoView({block:'nearest',inline:'nearest'})}
}

function mountSettings(){
 mountServices()
 if(view.section==='drives')mountDrives()
 if(view.section==='downloads')mountDownloads()
}
