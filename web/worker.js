importScripts('pitch.js')
let engine,pcm,received=0,next=0,old=0,tail=[]
onmessage=({data})=>{
  const {rate,block,clip,refine}=data
  if(clip){
    const detector=new Pitch(rate), frames=[], count=Math.ceil(100*clip.length/rate)
    const hz=new Float32Array(count), draft=new Float32Array(count)
    for(let i=0;i<count;i++){
      const center=Math.round(i*rate/100)
      draft[i]=detector.read(clip,center)[0]
      frames.push(detector.read(clip,center,true))
      if(i%500===0) postMessage({progress:i/count})
    }
    for(let i=0;i<count;i++) hz[i]=correct(frames,i)
    postMessage({hz,draft,notes:notesFrom(hz),rawNotes:notesFrom(draft)},[hz.buffer,draft.buffer])
    return
  }
  if(!engine){engine=new Pitch(rate);pcm=new Float32Array(Math.round(rate*.2))}
  pcm.copyWithin(0,block.length)
  pcm.set(block,pcm.length-block.length)
  received+=block.length
  const rows=[]
  while(Math.round(next*rate/100)+rate*.021<=received){
    const center=pcm.length-received+Math.round(next*rate/100)
    rows.push([next++,engine.read(pcm,center)[0],false])
  }
  while(Math.round(old*rate/100)+rate*.038<=received){
    const center=pcm.length-received+Math.round(old*rate/100)
    if(refine){
      tail.push(engine.read(pcm,center,true))
      if(tail.length>=3){
        rows.push([old-1,correct(tail,1),true])
        tail.shift()
      }
    } else tail=[]
    old++
  }
  if(rows.length) postMessage({rows})
}
