'use strict'
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')

const ui=name=>readFileSync(join(__dirname,'..','ui',name+'.js'),'utf8')
const turn=()=>new Promise(resolve=>setImmediate(resolve))
const media={id:'m_tmdb_23',type:'series',tv:true,key:'tmdb:23',name:'测试视频',
 seasons:{0:[{episode:2},{episode:5}],3:[{episode:8}]}}
const source={provider:'quark',ticket:'t1',name:'episode.mkv'}
const request={media,source,season:0,episode:5}

// Run the actual state and playback scripts. Only replace DOM painting and native transport.
function player(){
 const calls=[],cancelled=[],watched=[],next=[]
 const ignore=()=>{}
 const empty={addEventListener:ignore,classList:{remove:ignore,contains:()=>false}}
 const env=vm.createContext({
  dlItems:()=>[],servicePlayback:ignore,observeStream:ignore,loadAnimeSkips:ignore,animeSkipAt:()=>null,
  window:empty,overlay:empty,cinema:empty,document:{documentElement:empty},
  $:()=>null,playing:null,modal:null,note:ignore,clearTimeout,setLock:ignore,previousFocus:null,
  capture:()=>({}),display:ignore,view:{},
  libMarkWatched:(...args)=>watched.push(args),chooseSource:(...args)=>next.push(args),
  cancelRpc:name=>cancelled.push(name),hideSheet:()=>env.onPlayerMenuClose(),
  rpc:async(method,args)=>{
   calls.push([method,structuredClone(args)])
   if(method==='play.open')return {session:'one'}
   return true
  }
 })
 vm.runInContext(ui('state'),env)
 vm.runInContext(ui('player'),env)
 vm.runInContext(`
  this.settings=prefs=startingPrefs()
  pvMount=pvActivate=pvShowStatus=updatePlayer=wake=persist=()=>{}
 `,env)
 env.register([media])
 env.event=(event,values={})=>env.onPlayerEvent({event,session:'one',...values})
 return {env,calls,cancelled,watched,next}
}

test('progress comes from matching native events; sparse season and episode numbers survive autoplay',async()=>{
 const {env,calls,watched,next}=player()
 const key=media.id+':0:5'
 env.settings.positions[key]={position:42,duration:900}
 env.settings.buffer='large'
 env.settings.cache=0
 const opening=env.startPlayback(request)
 env.event('ready',{position:42.75,duration:900,paused:false})
 await opening
 const [method,args]=calls[0]
 assert.equal(method,'play.open')
 assert.equal(args.start,42)
 assert.equal(args.options.buffer,'large')
 assert.equal(args.options.cache,'0')
 assert.equal(env.playing.pos,42.75)
 assert.equal(env.playing.loading,false)
 env.event('state',{session:'stale',position:701})
 env.seek(10)
 assert.equal(calls.at(-1)[1].position,52.75)
 assert.equal(env.playing.pos,42.75)
 env.event('state',{position:53,paused:true})
 assert.equal(env.settings.positions[key].position,53)
 env.event('ended',{position:899})
 env.event('ended')
 env.saveProgress()
 assert.equal(env.settings.positions[key],undefined)
 assert.deepEqual(watched,[[media.id,5,0,true]])
 assert.deepEqual(next,[[media.id,'play',8,3,false,true]])
})

test('cancelled source switch keeps the previous decoder and discards a late open reply',async()=>{
 const {env,calls,cancelled}=player()
 await env.startPlayback(request)
 env.event('ready',{position:127,duration:580})
 let finish
 const rpc=env.rpc
 env.rpc=(method,params)=>{
  if(method!=='play.open')return rpc(method,params)
  assert.equal(params.start,127)
  return new Promise(resolve=>{finish=resolve})
 }
 const switching=env.startPlayback({...request,source:{...source,ticket:'other'}})
 env.pvDismiss()
 finish({session:'cancelled'})
 assert.equal(await switching,false)
 assert.deepEqual(cancelled,['play.open'])
 assert.equal(env.playing.session,'one')
 assert.equal(env.playing.pos,127)
 assert.deepEqual(calls.slice(1).map(([,p])=>[p.session,p.action,p.paused]),[
  ['one','pause',true],['one','pause',false],['cancelled','stop',undefined]
 ])
})

test('only real chapter boundaries trigger skipping; unseekable streams do not seek',async()=>{
 const {env,calls}=player()
 env.settings.skipIntro=true
 await env.startPlayback({...request,episode:2,resume:false})
 assert.equal(env.playing.next.e,5)
 assert.equal(calls[0][1].start,0)
 env.event('ready',{position:0,duration:500})
 assert.equal(calls.length,1)
 env.event('state',{seekable:false,chapters:[{title:'Opening',time:0},{title:'正文',time:44.5}]})
 assert.equal(calls.length,1)
 env.event('state',{seekable:true})
 env.event('state',{position:44.5})
 assert.deepEqual(calls[1],['play.control',{session:'one',action:'seek',position:44.5}])
 assert.equal(calls.length,2)
})

test('service playback stays internal and cannot trigger catalog selection',async()=>{
 const {env,calls,next}=player()
 const service={media:{id:'service_1',name:'本地媒体服务器',tv:true,serviceId:'svc_1'},
  source:{provider:'service',ticket:'svc_2'}}
 assert.equal(await env.startPlayback({...service,external:true}),false)
 assert.equal(calls.length,0)
 assert.ok(env.playing.error)
 await env.startPlayback(service)
 env.event('ready',{position:20,duration:120})
 assert.equal(env.playing.next,null)
 env.pvChange()
 env.event('ended')
 assert.deepEqual(next,[])
 assert.equal(env.settings.activity.length,0)
})

test('load failure hides private URLs and does not save a guessed position',async()=>{
 const {env}=player()
 env.rpc=async()=>{throw Error('https://invalid.example/file?token=secret')}
 assert.equal(await env.startPlayback(request),false)
 assert.doesNotMatch(env.playing.error,/https|secret/)
 env.exitPlayer()
 assert.equal(env.playing,null)
 assert.equal(env.settings.activity.length,0)
})

test('subtitle sync applies absolute seconds and ignores responses after a track change',async()=>{
 const {env,calls}=player()
 await env.startPlayback(request)
 env.event('ready',{position:9,duration:40,subtitleTicket:'track1',options:{subDelay:.4}})
 const rpc=env.rpc
 env.rpc=async(method,params)=>{
  if(method!=='sub.align')return rpc(method,params)
  assert.equal(params.delay,.4)
  assert.equal(params.sourceName,source.name)
  return {delay:-.375,undo:'undo-key'}
 }
 env.pvAutoAlign()
 await turn()
 assert.deepEqual(calls[1],['play.control',{session:'one',action:'option',key:'subDelay',value:-.375}])
 assert.equal(env.playing.subUndo,'undo-key')
 env.pvAutoAlign()
 env.event('state',{subtitleTicket:'track2'})
 await turn()
 assert.equal(calls.length,2)
 assert.equal(env.playing.subUndo,null)
})

test('colon-separated ratios reach the native player intact without consuming unrelated app actions',async()=>{
 const {env,calls}=player()
 await env.startPlayback(request)
 env.event('ready',{position:5,duration:120})
 assert.equal(env.handlePlayer('restart:'+media.id),false)
 assert.equal(env.handlePlayer('pv:aspect:4:3'),true)
 assert.equal(env.settings.aspect,'4:3')
 assert.deepEqual(calls.at(-1),['play.control',{session:'one',action:'option',key:'aspect',value:'4:3'}])
})

test('closing the subtitle menu cancels downloads without replacing the active track',async()=>{
 const {env,calls,cancelled}=player()
 await env.startPlayback(request)
 env.event('ready',{position:15,duration:80,subtitleTicket:'original'})
 env.playing.online={items:[{id:'new-subtitle'}]}
 const rpc=env.rpc
 let complete
 env.rpc=(method,args)=>method==='sub.download'?new Promise(resolve=>{complete=resolve}):rpc(method,args)
 env.pvDownloadSubtitle(0)
 env.onPlayerMenuClose()
 complete({ticket:'ignored'})
 await turn()
 assert.deepEqual(cancelled,['sub.download'])
 assert.equal(calls.length,1)
 assert.equal(env.playing.subtitleTicket,'original')
})

test('external network playback requests mpv explicitly and never opens an in-app session',async()=>{
 const {env}=player()
 let params
 env.rpc=async(method,args)=>{
  assert.equal(method,'play.open')
  params=args
  return {session:'out',external:true}
 }
 assert.equal(await env.startPlayback({...request,external:true}),true)
 assert.equal(params.externalPlayer,'mpv')
 assert.equal(env.playing,null)
})
