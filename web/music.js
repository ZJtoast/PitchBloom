'use strict'
// Only move boundaries close to an observed beat or its subdivisions.
// Keep the source timestamps untouched so turning alignment off is lossless.
function alignToBeats(track,beats){
 if(!track||!beats||beats.length<3)return track
 function snap(time){
  let lo=0,hi=beats.length
  while(lo<hi){const mid=(lo+hi)>>1;if(beats[mid]<=time)lo=mid+1;else hi=mid}
  const i=Math.min(beats.length-2,Math.max(0,lo-1))
  const step=beats[i+1]-beats[i]
  if(step<=0||time<beats[0]-.055||time>beats.at(-1)+.055)return time
  const point=beats[i]+Math.round((time-beats[i])*4/step)*step/4
  return Math.abs(point-time)<=Math.min(.055,step*.09)?Math.max(0,point):time
 }
 function align(items){
  const moved=items.map(item=>({...item,start:snap(item.start),end:snap(item.end)}))
  for(let i=0;i<moved.length;i++){
   const old=items[i],item=moved[i]
   if(item.end-item.start<Math.min(.045,(old.end-old.start)*.55)){
    item.start=old.start;item.end=old.end
   }
  }
  for(let i=1;i<moved.length;i++){
   const a=moved[i-1],b=moved[i]
   if(a.end>b.start&&items[i-1].end<=items[i].start){
    a.end=items[i-1].end;b.start=items[i].start
   }
  }
  return moved
 }
 return {...track,notes:align(track.notes),words:align(track.words||[])}
}

if(typeof module!=='undefined')module.exports={alignToBeats}
else{
 const results=new Map()
 const key=row=>row.local?row.id:row.name+'@'+row.date
 let queue=Promise.resolve()
 const rate=12000
 async function analyzeMusic(row,chords,beats,preview){
  const track=row.tracks.includes(2)?'2':'0'
  const query=new URLSearchParams({name:row.name,track})
  if(row.plain)query.set('plain','1')
  if(preview!=null)query.set('preview',preview)
  const source=row.local?(await storage('get',row.id))?.blob:await fetch('audio?'+query)
  if(!source||source.ok===false)throw Error('找不到录音')
  const decoder=new OfflineAudioContext(1,1,rate)
  const buffer=await decoder.decodeAudioData(await source.arrayBuffer())
  const pcm=buffer.getChannelData(0).slice()
  if(buffer.numberOfChannels>1){
   const right=buffer.getChannelData(1)
   for(let i=0;i<pcm.length;i++)pcm[i]=(pcm[i]+right[i])*.5
  }
  const worker=new Worker('analysis.js')
  try{
   return await new Promise((resolve,reject)=>{
    worker.onmessage=e=>resolve(e.data)
    worker.onerror=e=>reject(Error(e.message))
    worker.postMessage({pcm,rate,chords,beats},[pcm.buffer])
   })
  }finally{worker.terminate()}
 }
 function previewChords(row,data,t){
  if(!audioPreview||row.local||data.chords||row.duration<=14)return
  const covers=part=>part&&t>=part.start&&(t<part.start+12||part.start+14>=row.duration)
  if(covers(data.preview)||covers(data.loading))return
  const start=Math.max(0,Math.floor(t)-1)
  const request=data.loading={start}
  analyzeMusic(row,true,false,start).then(value=>{
   if(data.chords||data.loading!==request)return
   data.preview={start,chords:value.chords}
   data.loading=null
   dirty=true
  }).catch(()=>{ /* Keep the current preview while full analysis finishes. */ })
 }
 function prepare(row,time){
  if(!row)return
  const id=key(row),data=results.get(id)||{}
  const chords=pressed('chords')&&!data.chords,beats=pressed('beats')&&!data.beats
  if(chords&&time!=null)previewChords(row,data,time)
  if(data.pending||(!beats&&!chords))return
  results.set(id,data);data.pending=true;data.error=''
  queue=queue.then(async()=>{
   try{
    const value=await analyzeMusic(row,chords,beats)
    Object.assign(data,value)
    if(value.chords)data.preview=data.loading=null
   }catch(error){
    data.error=error.message
    if(selected&&key(selected)===id)notify('音乐分析失败 · '+error.message)
   }finally{
    data.pending=false
    if(!data.error)prepare(row)
    if(selected&&key(selected)===id){relayout();update()}
   }
  })
 }
 function currentResult(){return selected&&results.get(key(selected))}
 window.prepareMusic=prepare
 window.musicTimeline=track=>{
  const data=currentResult()
  if(!track||!pressed('beats')||!data?.beats?.length)return track
  if(data.source!==track){
   data.source=track
   data.aligned=alignToBeats(track,data.beats)
  }
  return data.aligned
 }
 window.showMusic=t=>{
  const data=currentResult()
  const display=!live()&&!!song
  $('harmony').hidden=!display||!pressed('chords')
  $('tempo').hidden=!display||!pressed('beats')
  if(!display)return
  const wait=data?.error?'分析失败':'分析中…'
  if(!$('harmony').hidden){
   if(data?.pending&&!data.chords&&!audio.paused)previewChords(selected,data,t)
   const preview=data?.preview
   const at=data?.chords?t:t-(preview?.start||0)
   const chords=data?.chords||(at>=0&&at<14?preview?.chords:null)
   const c=chords?.[upper(chords,at)-1]
   put('harmony',!chords?'和弦 '+wait:c&&at<c.end?'和弦 '+c.name+'（'+c.tones.join(' · ')+'）':'和弦 —')
  }
  if(!$('tempo').hidden)put('tempo',data?.bpm?data.bpm+' BPM':data?.beats?'未找到稳定节拍':'节拍 '+wait)
 }
 for(const id of ['chords','beats']){
  $(id).onclick=()=>{
   $(id).setAttribute('aria-pressed',!pressed(id))
   if(!live()&&song)prepare(selected,audio.currentTime)
   if(id==='beats')relayout()
   dirty=true
  }
 }
}
