const {Pitch,correct,notesFrom,cents}=require('../web/pitch')
const assert=require('node:assert/strict')
let worst=0
for(const rate of [16000,44100,48000]){
 const p=new Pitch(rate)
 for(const freq of [65.4,110,196,261.63,440,880,1046.5]){
  const pcm=Float32Array.from({length:rate*.1},(_,i)=>.5*Math.sin(2*Math.PI*i*freq/rate))
  for(const deep of [true,false]){
   const error=Math.abs(cents(p.read(pcm,Math.round(rate*.05),deep)[0],freq))
   worst=Math.max(worst,error)
   assert(error<2)
  }
 }
 const overtone=Float32Array.from({length:rate*.1},(_,i)=>.05*Math.sin(2*Math.PI*i*220/rate)+.5*Math.sin(2*Math.PI*i*440/rate))
 assert(Math.abs(cents(p.read(overtone,rate*.05,true)[0],220))<3)
 const audio=Float32Array.from({length:rate*2},(_,i)=>{
  const t=i/rate
  const f=t>=.2&&t<.6?220:t>=.69&&t<1.07?330:t>=1.1&&t<1.8?440:0
  return .3*Math.sin(t*f*2*Math.PI)+.2*Math.sin(t*f*4*Math.PI)
 })
 const frames=Array.from({length:200},(_,i)=>p.read(audio,Math.round(i*rate/100),true))
 const notes=notesFrom(frames.map((_,i)=>correct(frames,i)))
 assert.equal(notes.length,3)
 notes.forEach((n,i)=>{
  assert(Math.abs(n.start-[.2,.69,1.1][i])<.011)
  assert(Math.abs(n.end-[.6,1.07,1.8][i])<.011)
 })
}
console.log('Maximum absolute sine error in cents',worst)
