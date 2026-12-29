'use strict'
// RPC is only available to the bundled document. The login window has no web channel.
const pending = new Map()
let api, serial=0
function connectDesktop(){
 return new Promise(resolve=>new QWebChannel(qt.webChannelTransport,channel=>{
  api=channel.objects.desktop
  api.reply.connect(raw=>{
   const result=JSON.parse(raw), request=pending.get(result.id)
   if(!request)return
   if(result.progress){request.progress?.(result.progress);return}
   pending.delete(result.id)
   if(result.error)request.reject(Object.assign(new Error(result.error),{code:result.code}))
   else request.resolve(result.value)
  })
  api.playerEvent.connect(raw=>onPlayerEvent(JSON.parse(raw)))
  resolve()
 }))
}
function rpc(method,params={},progress){
 return new Promise((resolve,reject)=>{
  const id=String(++serial),text=JSON.stringify({id,method,params})
  pending.set(id,{method,resolve,reject,progress})
  api.send(text)
 })
}
function cancelRpc(prefix){
 for(const [id,item] of pending)if(item.method.startsWith(prefix)){
  pending.delete(id)
  api.send(JSON.stringify({id:'',method:'cancel',params:{id}}))
  item.reject(Object.assign(new Error('已取消'),{name:'AbortError',code:'cancelled'}))
 }
}
