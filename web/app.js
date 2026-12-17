'use strict'
const audio=$('audio'), coverAudio=$('coverAudio'), live=()=>$('mode').value==='live', system=()=>live()&&$('source').value==='system'
const prefs=['theme','octave','tolerance','span','language','speed','quality','takeQuality']
let stem='0', covers=[], activeCoverId='', coverPlayOn=true, coverRecording=false, coverRec=null, coverSegments=[], coverSeg=null, coverStartMs=0, coverLoadedKey=''
let audioPreview=false,ready=false,desktop=false, library=[], selected=null, song=null, busy=false, recording=false
let input=null, running=false, cursor=0, liveEnd=0, lastPoll=0, sourceURL=''
let raw=[],clean=[],compare=[],recordStart=0,worker,recorder,pieces=[],native=false
let alertId,dirty=true,previous=0,follow=true,version=0
let nativeMic=false,hasNativeMic=false,micEnd=0,micPitch=0,bars=[],quiet=false,systemReady=false
let micBusy=false,committed=0,musicAge=0
async function desktopMic(active){
 if(nativeMic===active)return
 await api('mic',{active})
 nativeMic=active;micEnd=0;micPitch=0;compare=[]
}
function syncMic(data){
 if(!nativeMic||!data?.hz)return
 micEnd=data.start+data.hz.length
 const shift=Math.round(((live()?musicAge:0)-(data.age||0))*100)
 const now=live()?liveEnd+shift:Math.round(audio.currentTime*100+shift*audio.playbackRate)
 micPitch=data.quiet?0:data.hz.at(-1)||0
 if(live()||!audio.paused){
  const step=live()?1:audio.playbackRate
  data.hz.slice(-30).reverse().forEach((pitch,j)=>{
   const i=now-Math.round((j+1)*step)
   if(i>=0)compare[i]=data.quiet?0:pitch
  })
 }
 dirty=true
}
setInterval(async()=>{
 if(!nativeMic||native||micBusy)return
 micBusy=true
 try{syncMic(await api('micFrames',{since:micEnd}))}
 catch(e){fail(e);await desktopMic(false);$('compare').value='off';update()}
 finally{micBusy=false}
},52)
function notify(msg){
 clearTimeout(alertId)
 $('toast').hidden=false;put('toast',String(msg))
 alertId=setTimeout(()=>$('toast').hidden=true,5200)
}
async function api(action,body={}){
 const r=await fetch('api/'+action,{method:'POST',headers:{'X-Yinyu':'1'},body:JSON.stringify(body)})
 if(!r.headers.get('Content-Type')?.includes('application/json'))throw Error('桌面服务不可用')
 const result=await r.json()
 if(!r.ok)throw Error(result.error)
 return result
}
function fail(err){
 notify(err.name==='NotAllowedError'?'未获得麦克风或音频共享权限':err.message||err)
}
function displayName(name){
 return name.replace(/^rec_(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)(\d\d)$/,'录音 $4:$5:$6')
  .replace(/^录音 \d{4}-\d\d-\d\d (\d\d)-(\d\d)-(\d\d) [a-f0-9]{4,8}$/,'录音 $1:$2:$3')
}
function update(){
 const isLive=live(),local=selected?.local
 $('source').hidden=!isLive||systemReady;
 document.querySelector('.rail').hidden=isLive
 $('back').hidden=$('next').hidden=isLive
 $('stems').hidden=isLive||!selected||!selected.tracks?.some(id=>id>0)
 for(const el of $('stems').children){
  el.disabled=busy||!song||!selected?.tracks?.includes(+el.dataset.stem)
  el.setAttribute('aria-pressed',el.dataset.stem===stem)
 }
 $('rec').hidden=!isLive?(!desktop||!selected||!!selected.local):false
 $('speed').hidden=isLive
 $('asr').hidden=isLive||!desktop||!selected||!!local||!!selected.plain
 $('mode').disabled=busy||recording||coverRecording
 $('source').disabled=busy||recording
 $('quality').hidden=!isLive
 $('takeQuality').hidden=isLive
 $('quality').disabled=$('takeQuality').disabled=busy
 document.querySelector('.tools').classList.toggle('live',isLive)
 $('speed').disabled=busy
 $('rec').disabled=busy||(!isLive&&!song)
 $('add').disabled=busy||recording||coverRecording
 $('go').hidden=isLive
 $('listen').hidden=!ready||!isLive||systemReady||running||busy
 $('go').disabled=busy||(!isLive&&!song)
 $('asr').disabled=busy
 $('restart').disabled=busy||!song
 $('compare').disabled=busy||recording||(!isLive&&!song)
 $('compare').hidden=isLive&&!system()
 $('vocal').hidden=(!input&&!nativeMic)||isLive&&!system()
 $('restart').hidden=isLive
 $('hint').hidden=isLive?!systemReady||busy||running||liveEnd>0:!!song
 put('hint',isLive?'等待系统音乐':busy?'正在加载录音…':'从录音库选择一首歌，或导入音频')
 put('title',isLive?'实时模式':displayName(selected?.name||'重放模式'))
 put('context',isLive?system()?'系统音乐':$('source').selectedOptions[0].textContent:local?'本机音频':'录音库')
 if(!isLive)button($('go'),audio.paused?'play':'pause',audio.paused?'播放':'暂停')
 if(isLive)button($('rec'),recording?'stop':'record',recording?'停止':systemReady?'内录':'录音')
 else button($('rec'),coverRecording?'stop':'record',coverRecording?'停止录跟唱':'录跟唱')
 renderCovers()
 button($('latest'),running&&follow?'stop':'end',running&&follow?'结束':'回到最新')
 $('latest').hidden=!isLive||(systemReady&&follow)
 $('latest').disabled=busy||recording||!running
 $('back').disabled=$('next').disabled=$('seek').disabled=busy||(isLive?!running:!song)
 dirty=true
}
async function task(fn){
 if(busy)return
 busy=true;update()
 try{await fn()}
 catch(e){fail(e)}
 finally{busy=false;update()}
}
const db=new Promise((resolve,reject)=>{
 const req=indexedDB.open('yinyu',1)
 req.onupgradeneeded=()=>req.result.createObjectStore('takes',{keyPath:'id'})
 req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error)
})
async function storage(method,arg){
 const d=await db
 return new Promise((resolve,reject)=>{
  const tx=d.transaction('takes',method==='put'||method==='delete'?'readwrite':'readonly')
  const store=tx.objectStore('takes'),r=method==='getAll'?store.getAll():store[method](arg)
  tx.oncomplete=()=>resolve(r.result)
  tx.onabort=()=>reject(tx.error)
 })
}
function list(){
 $('list').replaceChildren()
 put('count',library.length)
 const query=$('search').value.toLowerCase()
 for(const row of library){
  if(!(row.name+' '+displayName(row.name)).toLowerCase().includes(query))continue
  const item=document.createElement('div'),pick=document.createElement('button'),edit=document.createElement('button')
  item.className='item'+(row===selected?' current':'')
  pick.className='pick'
  pick.innerHTML='<span class="cover"></span><span class="info"><span></span><small></small></span>'
  pick.firstChild.append(icon('wave'))
  pick.title=row.name
  pick.lastChild.firstChild.textContent=displayName(row.name)
  pick.lastChild.lastChild.textContent=new Date(row.date*1000).toLocaleDateString('zh-CN')+'　·　'+clock(row.duration)
  pick.onclick=()=>{if(!recording&&!busy)task(()=>openTake(row))}
  edit.title='重命名';edit.setAttribute('aria-label','重命名 '+row.name)
  button(edit,'edit')
  edit.onclick=()=>{
   if(busy||recording)return
   $('newName').value=row.name;put('nameErr','')
   $('rename').showModal();$('newName').select()
   $('rename').querySelector('form').onsubmit=async e=>{
    e.preventDefault()
    const name=$('newName').value.trim(),old=row.name,active=row===selected
    if(!name||library.some(r=>r!==row&&r.name.toLowerCase()===name.toLowerCase()))return put('nameErr','名称为空或已存在')
    const pos=audio.currentTime,playing=!audio.paused
    if(active&&!row.local){audio.pause();audio.removeAttribute('src');audio.load()}
    try{
     if(row.local)await storage('put',{...await storage('get',row.id),name})
     else await api('rename',{name:old,new:name,plain:!!row.plain})
     row.name=name
     if(active&&!live())prepareMusic(row)
     $('rename').close();list();update()
    }catch(e){put('nameErr',e.message)}
    finally{if(active&&!row.local)setAudio(pos,playing)}
   }
  }
  const del=document.createElement('button')
  del.title='删除录音';del.setAttribute('aria-label','删除 '+row.name)
  button(del,'close')
  del.onclick=()=>{
   if(recording||busy||!confirm('删除录音「'+row.name+'」？'))return
   task(async()=>{
    const active=row===selected
    const position=audio.currentTime,playing=!audio.paused
    if(active){audio.pause();audio.removeAttribute('src');audio.load()}
    try{
     if(row.local)await storage('delete',row.id)
     else await api('discard',{name:row.name,plain:!!row.plain})
    }catch(e){
     if(active)setAudio(position,playing)
     if(e.message==='请先开启内录')throw Error('旧版后台不支持删除，请关闭旧窗口后重新启动软件')
     throw e
    }
    if(active){
     if(coverRecording)await stopCoverRecording(true)
     covers=[];activeCoverId='';coverLoadedKey='';coverAudio.pause();coverAudio.removeAttribute('src');coverAudio.load()
     if(sourceURL){URL.revokeObjectURL(sourceURL);sourceURL=''}
     selected=song=null
     if(!live()){
      await endLive()
      stem='0';compare=[];relayout()
     }
    }
    await refresh()
   })
  }
  item.append(pick,edit,del);$('list').append(item)
 }
 if(!$('list').children.length){
  const p=document.createElement('p')
  p.textContent=query?'没有找到录音':'录音和导入的音频会保存在这里'
  $('list').append(p)
 }
}
async function refresh(){
 const remote=desktop?await api('list'):[]
 const files=await storage('getAll').catch(()=>[])
 library=remote.concat(files.map(({blob,...info})=>info)).sort((a,b)=>b.date-a.date)
 if(selected)selected=library.find(row=>row.local===selected.local&&(row.local?row.id===selected.id:row.name===selected.name&&!!row.plain===!!selected.plain))||selected
 list()
}
function setAudio(pos=0,play=false){
 const url=selected.local?sourceURL:'audio?'+new URLSearchParams({name:selected.name,track:stem,...(selected.plain?{plain:1}:{})})
 audio.src=url
 audio.playbackRate=parseFloat($('speed').value)
 audio.currentTime=pos
 if(play)audio.play().catch(e=>{if(e.name!=='AbortError')fail(e)})
}
function timeline(){return musicTimeline($('takeQuality').value==='off'?song?.raw:song?.final)}
function relayout(){
 const track=live()?null:timeline()
 layoutLyrics(track)
 japaneseTranslation.load(track,song?.lang)
 dirty=true
}
async function playReplay(){
 if(desktop)await api('pauseMusic').catch(()=>{})
 await audio.play()
}
async function openTake(row){
 document.querySelector('aside').classList.remove('open')
 if(coverRecording)await stopCoverRecording(true)
 coverAudio.pause();coverAudio.removeAttribute('src');coverAudio.load();covers=[];activeCoverId='';coverLoadedKey=''
 await endLive()
 $('mode').value='replay'
 audio.pause();selected=row;song=null;compare=[]
 prepareMusic(row,0)
 if(sourceURL)URL.revokeObjectURL(sourceURL)
 stem='0'
 list();update();relayout();put('status','加载录音…')
 if(row.local){
  const {blob}=await storage('get',row.id)
  sourceURL=URL.createObjectURL(blob)
  setAudio()
  song=await analyze(blob)
 }else{
  setAudio()
  song=row.plain?await analyze(await (await fetch(audio.src)).blob()):await api('open',{name:row.name})
 }
 viewport.load(timeline().notes)
 put('status',row.local?'本机分析':'就绪')
 await loadCovers(row)
 relayout();update()
 if(!row.local)await playReplay().catch(()=>{})
 if($('compare').value==='on')await enableMic().catch(fail)
}
async function analyze(blob,background=false){
 const ac=new AudioContext({sampleRate:16000})
 let buffer
 try{buffer=await ac.decodeAudioData(await blob.arrayBuffer())}finally{await ac.close()}
 const clip=buffer.getChannelData(0).slice()
 return new Promise((resolve,reject)=>{
  const w=new Worker('worker.js')
  w.onerror=e=>{w.terminate();reject(Error(e.message))}
  w.onmessage=({data})=>{
   if(data.progress!=null){if(!background)put('status','分析 '+Math.round(100*data.progress)+'%');return}
   w.terminate()
   resolve({hz:data.hz,draft:data.draft,final:{notes:data.notes},raw:{notes:data.rawNotes}})
  }
  w.postMessage({rate:buffer.sampleRate,clip},[clip.buffer])
 })
}
async function addTake(blob,name){
 const id=crypto.randomUUID(),date=Date.now()/1000
 const data=await analyze(blob)
 const row={id,name,date,local:true,duration:data.hz.length/100,tracks:[0]}
 await storage('put',{...row,blob})
 await endLive()
 audio.pause();$('mode').value='replay'
 if(sourceURL)URL.revokeObjectURL(sourceURL)
 selected=row;song=data;prepareMusic(row);viewport.load(timeline().notes);sourceURL=URL.createObjectURL(blob)
 stem='0'
 setAudio();await refresh();relayout();put('status','已保存在本机')
 if($('compare').value==='on')await enableMic().catch(fail)
}
function append(i,f,final){
 if(!final)raw[i]=f
 clean[i]=f
 liveEnd=Math.max(liveEnd,i+1)
}
async function enableMic(){
 if(hasNativeMic&&(!live()||system())){
  try{await desktopMic(true);return}
  catch(e){notify('系统麦克风不可用，改用浏览器麦克风')}
 }
 if(input)return
 if(!navigator.mediaDevices?.getUserMedia)throw Error('麦克风需要 HTTPS 或本机地址')
 const share=live()&&$('source').value==='share'
 const ac=new AudioContext()
 try{
  await ac.resume()
  const stream=share?await navigator.mediaDevices.getDisplayMedia({audio:true,video:true}):
    await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}})
  input={ac,stream}
  if(!stream.getAudioTracks().length)throw Error('请选择带声音的标签页，并开启共享音频')
  await ac.audioWorklet.addModule('capture.js')
  const node=new AudioWorkletNode(ac,'capture',{channelCount:1,channelCountMode:'explicit'})
  const src=ac.createMediaStreamSource(stream)
  worker=new Worker('worker.js')
  worker.onerror=e=>fail(Error(e.message))
  node.port.onmessage=({data:block})=>{if(input?.ac===ac)worker.postMessage({rate:ac.sampleRate,block,refine:live()&&!system()&&$('quality').value!=='off'},[block.buffer])}
  worker.onmessage=({data})=>{
   if(input?.ac!==ac)return
   if(live()&&!system()){
    for(const [i,f,final] of data.rows)append(i,f,final)
   }else{
    const now=live()?liveEnd:Math.round(audio.currentTime*100)
    const latest=data.rows.findLast(r=>!r[2])?.[0]
    if(latest!=null)for(const [i,f] of data.rows){
     const k=now-Math.round((latest-i+3)*(live()?1:audio.playbackRate))
     if(k>=0)compare[k]=f
     if(i===latest)input.pitch=f
    }
   }
   dirty=true
  }
  src.connect(node);node.connect(ac.destination)
  input.node=node;input.src=src
  stream.getAudioTracks()[0].onended=()=>task(async()=>{
    if(recording)await stopRecording()
    else if(live())await endLive()
    else closeMic()
  })
 }catch(e){if(input)closeMic();else await ac.close();throw e}
}
function closeMic(){
 if(!input)return
 input.stream.getTracks().forEach(t=>t.stop())
 input.ac.close();input=null;worker?.terminate();compare=[]
}
async function endLive(){
 running=false;version++;closeMic();put('status','就绪')
 if(native){native=false;await api('stop')}
 if(nativeMic)await desktopMic(false)
 follow=true
}
async function begin(){
 raw=[];clean=[];bars=[];quiet=false;liveEnd=0;cursor=0;compare=[];follow=true
 put('status','正在连接…')
 if(system()){
  committed=0
  await api('start',{refine:$('quality').value})
  native=true
  poll(++version)
  if($('compare').value==='on')await enableMic().catch(e=>{$('compare').value='off';fail(e)})
 }else await enableMic()
 running=true;put('status','监听中')
}
async function poll(v){
 if(!native||version!==v)return
 try{
  const result=await api('frames',{since:liveEnd,micSince:micEnd,committed})
  if(version!==v)return
  const prior=liveEnd
  result.hz.forEach((f,j)=>{
   const i=result.start+j
   raw[i]=result.draft[j];append(i,f,true)
  })
  if(result.notes){
   bars=bars.filter(n=>n.end<=result.from && n.end>liveEnd/100-60).concat(result.notes)
  }
  committed=result.committed;musicAge=result.age||0
  if(result.micError){
   await desktopMic(false);$('compare').value='off';notify(result.micError);update()
  }
  quiet=result.quiet
  syncMic(result.mic)
  if(prior!==liveEnd)lastPoll=performance.now()
  // While recording, only the elapsed timer owns this label.
  if(!recording){
   if(quiet)put('status','等待系统声音')
   else if(result.warning)put('status','上下文修正')
   else if(result.committed)put('status','已修正至 '+clock(result.committed/100))
   else put('status','监听中')
  }
  dirty=true
  setTimeout(()=>poll(v),30)
 }catch(e){if(version===v){fail(e);await endLive();update()}}
}
async function startRecording(){
 if(!live()){
  audio.pause();await endLive()
  $('mode').value='live';relayout()
  await begin()
 }
 if(!running)await begin()
 if(native)await api('record')
 else{
  pieces=[]
  recorder=new MediaRecorder(new MediaStream(input.stream.getAudioTracks()))
  recorder.ondataavailable=e=>{if(e.data.size)pieces.push(e.data)}
  recorder.start(1000)
 }
 recordStart=performance.now();recording=true
 put('status','录音 '+clock(0))
}
let processingTimer,localSaves=0,desktopSaves=0
function showProcessing(){
 const count=desktopSaves+localSaves
 $('processing').hidden=!count
 put('processing',count?'后台处理中 · '+count+' 条':'')
}
async function checkSaves(){
 clearTimeout(processingTimer)
 try{
  const result=await api('processing')
  desktopSaves=result.pending.length
  showProcessing()
  if(result.done.length){
   await refresh()
   notify('已保存到录音库 · '+result.done.map(displayName).join('、'))
   for(const name of result.done){
    const row=library.find(r=>!r.local&&r.name===name)
    if(row)prepareMusic(row)
   }
  }
  if(result.errors.length)notify(result.errors.join(' / '))
 }catch(e){fail(e)}
 if(desktopSaves)processingTimer=setTimeout(checkSaves,1000)
}
async function saveLocal(blob){
 const date=Date.now()/1000
 const name='练唱 '+new Date().toLocaleString('zh-CN')
 localSaves++;showProcessing()
 try{
  const data=await analyze(blob,true)
  const row={id:crypto.randomUUID(),name,date,local:true,duration:data.hz.length/100,tracks:[0]}
  await storage('put',{...row,blob})
  await refresh()
  prepareMusic(row)
  notify('已保存到录音库 · '+name)
 }finally{localSaves--;showProcessing()}
}
async function stopRecording(){
 recording=false;put('status','正在保存…')
 if(native){
  const result=await api('save',{language:$('language').value})
  if(result.background){
   desktopSaves++;showProcessing()
   checkSaves()
  }else{
   await endLive()
   await refresh()
   notify('已保存到录音库')
   await begin()
  }
 }else{
  const blob=await new Promise(resolve=>{
   recorder.onstop=()=>resolve(new Blob(pieces,{type:recorder.mimeType}))
   recorder.stop()
  })
  await endLive()
  saveLocal(blob).catch(fail)
 }
}
function seek(value){
 if(live()){
  cursor=Math.max(0,liveEnd-5500,Math.min(liveEnd-1,Math.round(value*100)))
  follow=cursor>=liveEnd-2
 }else if(song){
  if(coverRecording)cutCoverSegment()
  audio.currentTime=Math.max(0,Math.min(selected.duration,value))
 }
 update()
}
$('go').onclick=()=>{
 if(!live()){
   if(audio.paused)playReplay().catch(fail);else audio.pause()
 }
}
$('listen').onclick=()=>task(begin)
audio.onplay=()=>{syncCoverAudio(true);update()}
audio.onpause=()=>{if(coverRecording)cutCoverSegment();syncCoverAudio();update()}
audio.onseeking=()=>{if(coverRecording)cutCoverSegment()}
audio.onended=()=>{if(coverRecording)task(()=>stopCoverRecording(false));syncCoverAudio();update()}
audio.onseeked=()=>{
 if(coverRecording)cutCoverSegment()
 if(!live()&&selected&&song)prepareMusic(selected,audio.currentTime)
 syncCoverAudio(true)
 update()
}
audio.onloadedmetadata=()=>{audio.playbackRate=parseFloat($('speed').value);dirty=true}
audio.onerror=()=>{if(audio.hasAttribute('src'))notify('音频打开失败，请检查文件格式')}
$('restart').onclick=()=>{compare=[];seek(0);playReplay().catch(fail)}
$('latest').onclick=()=>{if(follow)task(endLive);else{follow=true;update()}}
$('next').onclick=()=>seek(viewTime+3)
$('back').onclick=()=>seek(viewTime-3)
$('seek').oninput=()=>seek(+$('seek').value)
$('stems').onclick=e=>{
 const target=e.target.closest('button[data-stem]')
 if(!target||target.disabled||target.dataset.stem===stem||!song||live())return
 stem=target.dataset.stem
 setAudio(audio.currentTime,!audio.paused)
 update()
}
const modeEl=$('mode')
let modeVal='live'
Object.defineProperty(modeEl,'value',{
 get:()=>modeVal,
 set:v=>{modeVal=v==='replay'?'replay':'live';for(const b of modeEl.querySelectorAll('button[data-mode]'))b.setAttribute('aria-pressed',b.dataset.mode===modeVal)}
})
Object.defineProperty(modeEl,'disabled',{
 get:()=>!!modeEl.querySelector('button[data-mode]')?.disabled,
 set:v=>{for(const b of modeEl.querySelectorAll('button[data-mode]'))b.disabled=!!v}
})
modeEl.onclick=e=>{
 const target=e.target.closest('button[data-mode]')
 if(!target||target.disabled||target.dataset.mode===modeEl.value)return
 modeEl.value=target.dataset.mode
 modeEl.onchange?.()
}
$('mode').onchange=()=>task(async()=>{
 if(coverRecording)await stopCoverRecording(false)
 audio.pause();coverAudio.pause();await endLive()
 if(!live()){
  // Switching views leaves playback paused. Only picking a take starts playback.
  compare=[]
  if(song){prepareMusic(selected);viewport.load(timeline().notes)}
  relayout()
  if(song&&$('compare').value==='on')await enableMic().catch(fail)
 }else{
  liveEnd=0;raw=[];clean=[];bars=[];put('status','就绪');relayout()
  if(system())await begin()
 }
})
$('source').onchange=()=>task(async()=>{
 await endLive();liveEnd=0;bars=[];raw=[];clean=[]
 await begin()
})
const compareEl=$('compare')
let compareVal='on'
Object.defineProperty(compareEl,'value',{
 get:()=>compareVal,
 set:v=>{
  compareVal=v==='on'?'on':'off'
  compareEl.textContent=compareVal==='on'?'跟唱开':'跟唱关'
  compareEl.setAttribute('aria-pressed',compareVal==='on')
 }
})
compareEl.onclick=()=>{
 if(compareEl.disabled)return
 compareEl.value=compareEl.value==='on'?'off':'on'
 compareEl.onchange?.()
}
$('compare').onchange=()=>task(async()=>{
 compare=[]
 if(system()||!live()){
  if($('compare').value==='on')await enableMic().catch(e=>{$('compare').value='off';throw e})
  else{closeMic();if(nativeMic)await desktopMic(false)}
  localStorage.setItem('micEnabled',$('compare').value)
 }
})
$('asr').onclick=()=>task(async()=>{
 audio.pause();put('status','正在识词…')
 try{
  song=await api('transcribe',{name:selected.name,language:$('language').value})
  await refresh();prepareMusic(selected);relayout()
 }finally{put('status','就绪')}
})
$('rec').onclick=()=>task(async()=>{
 if(coverRecording)await stopCoverRecording(false)
 else if(recording)await stopRecording()
 else if(!live())await startCoverRecording()
 else await startRecording()
})
function activeCover(){return covers.find(c=>c.id===activeCoverId)||covers[0]||null}
function renderCovers(){
 const bar=$('coverBar')
 if(!bar)return
 const show=!live()&&!!song&&covers.length>0
 bar.hidden=!show
 if(!show)return
 const cov=activeCover()
 activeCoverId=cov?.id||''
 const sel=$('coverSelect')
 const sig=covers.map(c=>c.id+':'+c.name).join('|')
 if(sel.dataset.sig!==sig){
  sel.replaceChildren(...covers.map(c=>new Option(c.name+' ('+clock(c.offset)+' · '+clock(c.duration)+')',c.id)))
  sel.dataset.sig=sig
 }
 sel.value=activeCoverId
 sel.disabled=busy||coverRecording
 $('coverPlay').setAttribute('aria-pressed',coverPlayOn)
 $('coverPlay').disabled=busy||coverRecording
 $('coverRename').disabled=$('coverDelete').disabled=busy||coverRecording||!cov
 const key=cov&&selected?selected.name+'::'+cov.id:''
 if(key&&key!==coverLoadedKey){
  coverLoadedKey=key
  coverAudio.src='audio-cover?'+new URLSearchParams({take:selected.name,id:cov.id})
  coverAudio.playbackRate=parseFloat($('speed').value)
 }
}
async function loadCovers(row){
 if(!desktop||!row||row.local){covers=[];activeCoverId='';coverLoadedKey='';renderCovers();return}
 try{
  covers=await api('covers-list',{take:row.name})
  if(!covers.some(c=>c.id===activeCoverId))activeCoverId=covers[0]?.id||''
 }catch{covers=[];activeCoverId=''}
 coverLoadedKey=''
 renderCovers()
}
function syncCoverAudio(forceSeek=false){
 const cov=activeCover()
 if(live()||!song||!coverPlayOn||coverRecording||!cov||audio.paused||!coverAudio.hasAttribute('src')){
  if(!coverAudio.paused)coverAudio.pause()
  return
 }
 const target=audio.currentTime-(cov.offset||0)
 if(target<0||(cov.duration>0&&target>cov.duration+0.15)){
  if(!coverAudio.paused)coverAudio.pause()
  return
 }
 if(coverAudio.playbackRate!==audio.playbackRate)coverAudio.playbackRate=audio.playbackRate
 if(forceSeek||Math.abs(coverAudio.currentTime-target)>0.18){
  try{coverAudio.currentTime=Math.max(0,target)}catch{}
 }
 if(coverAudio.paused)coverAudio.play().catch(()=>{})
}
function blobToBase64(blob){
 return new Promise((resolve,reject)=>{
  const reader=new FileReader()
  reader.onload=()=>resolve(String(reader.result||'').split(',')[1]||'')
  reader.onerror=()=>reject(Error('读取录音失败'))
  reader.readAsDataURL(blob)
 })
}
function cutCoverSegment(){coverSeg=null}
function buildCoverWav(segments,inRate,outRate=24000){
 const valid=segments.filter(s=>s.len>0)
 if(!valid.length)return null
 const minStart=Math.min(...valid.map(s=>s.start))
 const maxEnd=Math.max(...valid.map(s=>s.start+s.len/inRate))
 const totalSamples=Math.max(1,Math.ceil((maxEnd-minStart)*outRate))
 const pcm=new Int16Array(totalSamples)
 const ratio=inRate/outRate
 for(const seg of valid){
  const flat=new Float32Array(seg.len)
  let pos=0
  for(const chunk of seg.chunks){flat.set(chunk,pos);pos+=chunk.length}
  const dstStart=Math.max(0,Math.round((seg.start-minStart)*outRate))
  const outLen=Math.floor(seg.len/ratio)
  for(let i=0;i<outLen&&dstStart+i<totalSamples;i++){
   const src=i*ratio,idx=Math.floor(src),frac=src-idx
   const a=flat[idx]||0,b=flat[Math.min(idx+1,seg.len-1)]||a
   const v=Math.max(-1,Math.min(1,a+(b-a)*frac))
   pcm[dstStart+i]=v<0?Math.round(v*32768):Math.round(v*32767)
  }
 }
 const buf=new ArrayBuffer(44+pcm.byteLength)
 const view=new DataView(buf)
 const writeStr=(off,s)=>{for(let i=0;i<s.length;i++)view.setUint8(off+i,s.charCodeAt(i))}
 writeStr(0,'RIFF');view.setUint32(4,36+pcm.byteLength,true);writeStr(8,'WAVE')
 writeStr(12,'fmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,1,true)
 view.setUint32(24,outRate,true);view.setUint32(28,outRate*2,true);view.setUint16(32,2,true);view.setUint16(34,16,true)
 writeStr(36,'data');view.setUint32(40,pcm.byteLength,true)
 new Uint8Array(buf,44).set(new Uint8Array(pcm.buffer))
 return {blob:new Blob([buf],{type:'audio/wav'}),offset:minStart,duration:totalSamples/outRate}
}
async function startCoverRecording(){
 if(!desktop||!selected||!song||selected.local)return
 coverAudio.pause()
 const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}})
 const ac=new AudioContext()
 try{
  await ac.resume()
  await ac.audioWorklet.addModule('capture.js')
  const node=new AudioWorkletNode(ac,'capture',{channelCount:1,channelCountMode:'explicit'})
  const src=ac.createMediaStreamSource(stream)
  coverSegments=[];coverSeg=null
  const rate=ac.sampleRate
  node.port.onmessage=({data:block})=>{
   if(!coverRecording||audio.paused||audio.seeking){coverSeg=null;return}
   const nowT=audio.currentTime
   if(coverSeg){
    const expected=coverSeg.start+coverSeg.len/rate
    if(Math.abs(nowT-expected)>0.35)coverSeg=null
   }
   if(!coverSeg){
    coverSeg={start:nowT,chunks:[],len:0}
    coverSegments.push(coverSeg)
   }
   coverSeg.chunks.push(block)
   coverSeg.len+=block.length
  }
  src.connect(node)
  coverRec={ac,stream,node,src,rate}
  if(audio.paused)await playReplay()
  coverStartMs=performance.now()
  coverRecording=true
  put('status','录跟唱 '+clock(0))
 }catch(e){
  stream.getTracks().forEach(t=>t.stop())
  await ac.close().catch(()=>{})
  throw e
 }
}
async function stopCoverRecording(discard=false){
 if(!coverRecording)return
 coverRecording=false
 const rec=coverRec,segs=coverSegments,takeName=selected?.name
 coverRec=null;coverSeg=null;coverSegments=[]
 if(rec){
  try{rec.node.port.onmessage=null;rec.src.disconnect();rec.node.disconnect()}catch{}
  rec.stream.getTracks().forEach(t=>t.stop())
  await rec.ac.close().catch(()=>{})
 }
 if(discard||!rec||!takeName){put('status','就绪');return}
 const built=buildCoverWav(segs,rec.rate)
 if(!built){put('status','就绪');notify('未录到有效跟唱片段');return}
 put('status','正在保存跟唱…')
 const data=await blobToBase64(built.blob)
 const res=await api('covers-save',{take:takeName,offset:built.offset,duration:built.duration,mime:'audio/wav',data})
 covers=res.items
 activeCoverId=res.item.id
 coverPlayOn=true
 coverLoadedKey=''
 renderCovers()
 put('status','就绪')
 notify('已保存跟唱 · '+res.item.name)
}
$('coverPlay').onclick=()=>{
 coverPlayOn=!coverPlayOn
 renderCovers()
 syncCoverAudio(true)
}
$('coverSelect').onchange=()=>{
 activeCoverId=$('coverSelect').value
 coverLoadedKey=''
 renderCovers()
 syncCoverAudio(true)
}
$('coverRename').onclick=()=>{
 const cov=activeCover()
 if(!cov||busy||coverRecording)return
 $('newName').value=cov.name;put('nameErr','')
 $('rename').showModal();$('newName').select()
 $('rename').querySelector('form').onsubmit=async e=>{
  e.preventDefault()
  const name=$('newName').value.trim()
  if(!name)return put('nameErr','名称不能为空')
  try{
   const res=await api('covers-rename',{take:selected.name,id:cov.id,name})
   covers=res.items
   $('rename').close()
   renderCovers()
  }catch(err){put('nameErr',err.message)}
 }
}
$('coverDelete').onclick=()=>{
 const cov=activeCover()
 if(!cov||busy||coverRecording||!confirm('删除跟唱「'+cov.name+'」？'))return
 task(async()=>{
  coverAudio.pause();coverAudio.removeAttribute('src');coverAudio.load();coverLoadedKey=''
  const res=await api('covers-delete',{take:selected.name,id:cov.id})
  covers=res.items
  if(!covers.some(c=>c.id===activeCoverId))activeCoverId=covers[0]?.id||''
  renderCovers()
  notify('已删除跟唱 · '+cov.name)
 })
}
$('add').onclick=()=>$('file').click()
$('file').onchange=()=>{
 const f=$('file').files[0];$('file').value=''
 if(f)task(async()=>{audio.pause();await endLive();await addTake(f,f.name.replace(/\.[^.]+$/,''))})
}
$('search').oninput=list
$('openLib').onclick=()=>document.querySelector('aside').classList.add('open')
$('closeLib').onclick=()=>document.querySelector('aside').classList.remove('open')
$('refresh').onclick=()=>task(refresh)
$('cancel').onclick=()=>$('rename').close()
$('settings').onclick=()=>$('prefs').showModal()
$('openHelp').onclick=()=>{
 if(systemReady)put('guideCapture','实时模式会听电脑里正在放的歌。点中间的「内录」开始录，再点「停止」保存，音高和歌词会在后台自己算。麦克风只拿来比对你的跟唱，不会录进歌里。')
 $('help').showModal()
}
const scheme=matchMedia('(prefers-color-scheme:dark)')
function style(){
 document.documentElement.classList.toggle('dark',$('theme').value==='dark'||$('theme').value==='auto'&&scheme.matches)
 colors();dirty=true
}
scheme.onchange=style
for(const id of prefs){
 const el=$(id),saved=localStorage.getItem('yinyu.'+id)
 if(Array.from(el.options).some(o=>o.value===saved))el.value=saved
 el.onchange=()=>{
  localStorage.setItem(id==='quality'&&system()?'yinyu.liveQuality':'yinyu.'+id,el.value)
  if(id==='quality'&&system()&&native)api('quality',{refine:el.value}).catch(fail)
  if(id==='speed'){audio.playbackRate=parseFloat(el.value);syncCoverAudio()}
  if(id==='theme')style()
  if(id==='takeQuality')relayout()
  update()
 }
}
let drag
function zoom(factor){
 const select=$('span'),value=Math.max(1.5,Math.min(16,+select.value*factor)).toFixed(2)
 let option=select.querySelector('[data-zoom]')
 if(!option){option=new Option();option.dataset.zoom='1';select.add(option)}
 option.value=value;option.textContent=+value+' 秒';select.value=value;dirty=true
}
$('plus').onclick=()=>zoom(.78)
$('minus').onclick=()=>zoom(1.28)
$('graph').onwheel=e=>{
 e.preventDefault()
 zoom(e.deltaY<0?.85:1.18)
}
$('pitchScroll').oninput=e=>{
 viewport.manual(+e.target.value,performance.now()/1000)
 dirty=true
}
function graphPoint(e){
 const canvas=$('graph'),box=canvas.getBoundingClientRect()
 return [(e.clientX-box.left)*canvas.clientWidth/box.width,(e.clientY-box.top)*canvas.clientHeight/box.height]
}
$('graph').onpointerdown=e=>{
 if(busy||(!running&&live())||!e.isPrimary||e.button!==0)return
 const [x,y]=graphPoint(e)
 drag={x,y,center:viewport.center,t:viewTime,note:noteAt(x,y),moved:false}
 $('graph').setPointerCapture(e.pointerId)
}
$('graph').onpointermove=e=>{
 if(!drag||!e.isPrimary)return
 const [x,y]=graphPoint(e)
 if(!drag.moved){
  if(Math.hypot(x-drag.x,y-drag.y)<5)return
  drag.moved=true;drag.resume=!live()&&!audio.paused
  if(drag.resume)audio.pause()
 }
 if(Math.abs(y-drag.y)>3)viewport.manual(drag.center+(y-drag.y)/pitchStep(),performance.now()/1000)
 if(Math.abs(drag.x-x)>3)seek(drag.t+(drag.x-x)*viewSpan/($('graph').clientWidth-graphMargin()))
 dirty=true
}
function finishGesture(e){
 if(!drag||!e.isPrimary)return
 const current=drag
 drag=null
 if(current.resume)audio.play().catch(fail)
 if(e.type==='pointerup'&&!current.moved&&current.note){
  playPiano(current.note).catch(fail)
 }
}
$('graph').onpointerup=$('graph').onpointercancel=$('graph').onlostpointercapture=finishGesture
document.onkeydown=e=>{
 if(document.querySelector('dialog[open]')||['INPUT','SELECT'].includes(e.target.tagName))return
 if(e.key.toLowerCase()==='m'&&!$('compare').disabled&&!$('compare').hidden){
  $('compare').value=$('compare').value==='on'?'off':'on';$('compare').onchange()
 }
 if(e.code==='Space'&&!$('go').hidden&&e.target.tagName!=='BUTTON'){e.preventDefault();$('go').click()}
 if(e.key==='ArrowLeft')$('back').click()
 if(e.key==='ArrowRight')$('next').click()
}
new ResizeObserver(relayout).observe($('plot'))
function loop(now){
 requestAnimationFrame(loop)
 if((!dirty&&audio.paused&&!running&&!viewport.duration&&now/1000>viewport.until+1.2)||now-previous<16)return
 previous=now;dirty=false
 const onAir=live(), total=onAir?liveEnd/100:selected?.duration||0
 let t=onAir?Math.max(0,(follow?liveEnd-1:cursor)/100):audio.currentTime
 const simple=$(onAir?'quality':'takeQuality').value==='off'
 // Display a context-complete frame in refined mode, not the fresh draft.
 if(onAir&&follow&&running&&!simple){
  const advance=native?Math.min(.054,(now-lastPoll)/1000):0
  t=Math.max(0,t-(native?.055:.035)+advance)
 }
 const base=onAir?Math.max(0,Math.floor(t*100)-1800):0
 let hz,notes
 if(onAir){
   hz=(simple?raw:clean).slice(base,base+3400)
   notes=system()&&bars.length?bars:notesFrom(hz,base)
   if(running&&native&&now-lastPoll>750&&follow)t=total
 }else{
   hz=(simple&&song?.draft||song?.hz)||[]
   notes=timeline()?.notes||[]
   let volume=1
   if(stem==='1'){
    const gap=song?.gaps?.find(([a,b])=>a<=t&&t<b)
    if(gap)volume=1-.94*Math.min(1,(t-gap[0])*5,(gap[1]-t)*5)
   }
   if(Math.abs(audio.volume-volume)>.005)audio.volume=volume
 }
 if(recording)put('status','录音 '+clock(Math.max(0,now-recordStart)/1000))
 if(coverRecording)put('status','录跟唱 '+clock(Math.max(0,now-coverStartMs)/1000))
 if(!onAir)syncCoverAudio()
 $('seek').max=total||1;$('seek').value=t
 put('elapsed',clock(t));put('duration',clock(total))
 showMusic(t)
 japaneseTranslation.show(t)
 const currentMic=nativeMic?micPitch:input?.pitch||0
 const aligned=onAir||!audio.paused?compare[Math.round(t*100)]:undefined
 paint({t,base,hz,notes,mic:aligned??currentMic,compare,live:onAir,standalone:onAir&&!system(),micOnly:onAir&&$('source').value==='mic',moving:onAir?running&&follow:!audio.paused})
}
function pressed(id){return $(id).getAttribute('aria-pressed')==='true'}
const savedSub=localStorage.getItem('yinyu.sub')||'both'
for(const [id,mode] of [['subtitleBar','bar'],['trackText','line']]){
 const el=$(id)
 el.setAttribute('aria-pressed',savedSub==='both'||savedSub===mode)
 el.onclick=()=>{
  el.setAttribute('aria-pressed',!pressed(id))
  const bar=pressed('subtitleBar'),line=pressed('trackText')
  localStorage.setItem('yinyu.sub',bar?(line?'both':'bar'):(line?'line':'off'))
  if(id==='subtitleBar')relayout()
  dirty=true
 }
}
const jaModeEl=$('jaMode')
if(jaModeEl){
 const savedJa=localStorage.getItem('yinyu.jaMode')||'soramimi'
 for(const btn of jaModeEl.querySelectorAll('button[data-ja]')){
  btn.setAttribute('aria-pressed',btn.dataset.ja===savedJa)
 }
 jaModeEl.onclick=e=>{
  const target=e.target.closest('button[data-ja]')
  if(!target)return
  for(const btn of jaModeEl.querySelectorAll('button[data-ja]'))
   btn.setAttribute('aria-pressed',btn===target)
  localStorage.setItem('yinyu.jaMode',target.dataset.ja)
  relayout()
  dirty=true
 }
}
const languageHome=$('language').closest('label')
function placeSwitches(){
 const wide=window.innerWidth>=1100
 const barHome=wide?$('switches'):$('subtitleHome')
 if($('subtitleButtons').parentNode===barHome)return
 const analysisHome=wide?$('switches'):$('analysisHome')
 analysisHome.append($('analysisButtons'))
 barHome.append($('subtitleButtons'))
 languageHome.hidden=wide
 $('language').title='识词语言'
 const languageParent=wide?$('switches'):languageHome
 languageParent.append($('language'))
}
window.addEventListener('resize',placeSwitches)
async function init(){
 placeSwitches()
 style();update();requestAnimationFrame(loop)
 const flags=await api('ping')
 if(!flags.windows||!flags.engine||flags.missing?.length)throw Error('模型或分析组件不可用，请重新启动检查')
 desktop=true;audioPreview=!!flags.audioPreview
 if(flags.background)checkSaves()
 systemReady=true;hasNativeMic=flags.nativeMic
 $('compare').value=localStorage.getItem('micEnabled')||'on'
 $('source').replaceChildren(new Option('系统音乐','system'))
 $('quality').add(new Option('深度修正','deep'))
 const saved=localStorage.getItem('yinyu.liveQuality')
 $('quality').value=['on','off','deep'].includes(saved)?saved:'on'
 $('source').value='system'
 await refresh();ready=true;update()
 await task(begin)
}
init().catch(fail)
