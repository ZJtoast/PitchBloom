'use strict'
// Piano-like struck strings. Schedule the hammer and dampers on the audio clock.
let piano
async function playPiano(bar){
 const hz=440*2**((Math.round(midi(bar.hz))-69)/12)
 const length=bar.end-bar.start
 if(!Number.isFinite(hz)||!(length>0))return
 if(!piano||piano.state==='closed')piano=new AudioContext()
 if(piano.state!=='running')await piano.resume()
 const ctx=piano,start=ctx.currentTime+.006,end=start+length
 const damper=ctx.createGain()
 damper.connect(ctx.destination)
 damper.gain.setValueAtTime(0,start)
 damper.gain.linearRampToValueAtTime(.205,start+Math.min(.006,length*.14))
 damper.gain.setValueAtTime(.205,end)
 damper.gain.exponentialRampToValueAtTime(.0001,end+.095)
 const harmonics=[1,.58,.29,.24,.13,.085,.045,.027,.015,.008]
 for(let i=0;i<harmonics.length;i++){
  const n=i+1,f=hz*n*Math.sqrt(1+.00018*(n*n-1))
  if(f>ctx.sampleRate*.44)break
  const tone=ctx.createOscillator(),level=ctx.createGain()
  tone.frequency.value=f
  const amplitude=harmonics[i]
  level.gain.setValueAtTime(amplitude,start)
  level.gain.setTargetAtTime(0,start+.006,1.9/(n**1.42)*(440/hz)**.32)
  tone.connect(level).connect(damper)
  tone.start(start);tone.stop(end+.10)
  if(i===0)tone.onended=()=>damper.disconnect()
 }
}
