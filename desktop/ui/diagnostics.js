'use strict'
let lastStreamTest
function observeStream(p,data){
 if(pvFile(p.source)||!Number.isFinite(data.inputRate))return
 // libmpv exposes its measured rate while filling the demuxer. Zero means idle or unavailable.
 const report=p.transport??={samples:0,peak:0,mean:0}
 report.seconds=data.cachedSeconds??report.seconds??0
 report.current=data.inputRate
 if(report.current>0){
  report.peak=Math.max(report.peak,report.current)
  report.mean+=(report.current-report.mean)/++report.samples
 }
 if(report.samples)lastStreamTest=report
}
const netRate=n=>n>=1048576?(n/1048576).toFixed(2)+' MB/s':Math.round(n/1024)+' KB/s'
function diagnosticSettings(){
 return prefGroup('网络与存储',
  prefRow('diag:network','gauge','海报加载测速','从当前首页的海报服务读取最多 4 MB，测量实际加载速度')+
  prefRow('diag:stream','activity','片源读取速度','查看最近一次网络播放中播放器的读取速度',lastStreamTest?netRate(lastStreamTest.mean):'待播放')+
  prefRow('diag:images','trash-2','清除图片缓存','保留个人资料、观看进度和下载文件'))+
  prefGroup('反馈',prefRow('diag:report','message-square','生成问题报告','查看并复制本机诊断信息，不会自动上传'))
}
function diagStream(){
 const t=lastStreamTest
 sheet('片源读取速度',t?`<p class="hint">最近一次网络播放 · 缓冲时采样 ${t.samples} 次</p>
   <p class="hint">平均读取　${netRate(t.mean)}<br>峰值　${netRate(t.peak)}<br>最后一次缓冲　${Number(t.seconds).toFixed(1)} 秒</p>
   <p class="hint">包含本机代理和缓存的影响。播放器缓冲充足时会暂停读取。</p>`:
   '<p class="hint">请先用内置播放器打开网络视频。读取速度由播放器提供，不会额外下载影片。</p>','small')
}
async function diagRun(task){
 if(task==='stream')return diagStream()
 if(task==='images'){
  sheet('清除图片缓存','<p class="hint">此电脑上所有个人资料的海报和剧照缓存将被清除，下次打开时会重新加载。</p>'+row('close','x','取消')+row('diag:clear','trash-2','确认清除'),'small')
  return
 }
 if(task==='clear'){
  hideSheet()
  await rpc('system.clearImages')
  note('已开始清除图片缓存')
  return
 }
 if(task==='report'){
  const data=await rpc('system.diagnostic')
  const lines=['CloudTV '+data.version,data.system,'Qt '+data.qt,'OpenGL '+data.gl,
   '内置播放器　'+(data.mpv?'已加载':'未加载'),'查源程序　'+(data.indexer?'可用':'缺失'),
   '硬件解码　'+(prefs.hw?'已开启':'已关闭'),'片源平均读取　'+(lastStreamTest?netRate(lastStreamTest.mean):'暂无数据'),
   '下载失败任务　'+dlItems().filter(i=>i.status==='failed').length,'','遇到的问题','复现步骤']
  sheet('问题报告','<p class="hint">请补充复现步骤后选择并复制。报告仅保留在此窗口，请勿填写账号、分享链接或授权码。</p><textarea class="report" aria-label="问题报告">'+esc(lines.join('\n'))+'</textarea>'+row('diag:select','copy','选中报告文字'),'small','textarea')
  return
 }
 if(task==='select'){$('.report',overlay)?.select();return}
 if(task!=='network')return
 const images=Array.from(new Set(heroes.map(id=>byId[id].bg).filter(Boolean))).slice(0,4)
 sheet('海报加载测速','<div class="loadingLine"></div><p class="hint">正在读取首页图片…</p>'+row('close','x','取消'),'diag-network small')
 const current=modal
 try{
  const data=await rpc('system.measure',{images})
  if(current!==modal)return
  sheet('海报加载测速',`<p class="hint">TMDB 图片服务<br>首次响应　${data.latency} 毫秒<br>平均加载　${netRate(data.rate)}<br>实际读取　${(data.bytes/1048576).toFixed(2)} MB</p>`+row('diag:network','refresh-cw','重新测试'),'small')
 }catch(error){
  if(current===modal)sheet('测速失败','<p class="hint">'+esc(error.message)+'</p>'+row('diag:network','refresh-cw','重新测试'),'small')
 }
}
