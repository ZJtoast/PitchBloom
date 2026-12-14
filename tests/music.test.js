const assert=require('node:assert/strict')
const {detectChords,detectBeats}=require('../web/analysis')
const {alignToBeats}=require('../web/music')
const rate=12000,clip=new Float32Array(rate*12)
assert.deepEqual(detectBeats(clip,rate).beats,[])
assert.deepEqual(detectChords(clip,rate),[])
for(const bpm of [60,72,90,96,100,120,135,145,160,180]){
 for(let i=0;i<clip.length;i++){
  const phase=(i/rate)%(60/bpm)
  clip[i]=Math.sin(2*Math.PI*130*phase)*Math.exp(-80*phase)
 }
 const result=detectBeats(clip,rate)
 console.log('BPM',bpm,result.bpm)
 assert(Math.abs(bpm-result.bpm)<=1)
 assert(result.beats.length>=Math.floor(12*bpm/60)-1)
}
const progression=[[60,64,67],[57,60,64],[62,65,69],[55,59,62,65]]
for(let i=0;i<clip.length;i++){
 const t=i/rate
 clip[i]=0
 for(const k of progression[Math.floor(t/3)])clip[i]+=.15*Math.sin(2*Math.PI*440*2**((k-69)/12)*t)
}
const chords=detectChords(clip,rate)
assert.deepEqual(chords.map(c=>c.name),['C','Am','Dm','G7'])
assert.deepEqual(chords[3].tones,['G','B','D','F'])
const track={notes:[{start:.47,end:.73,hz:440},{start:.73,end:.75,hz:220}],words:[{text:'啊',start:.47,end:1.03}],groups:[]}
const aligned=alignToBeats(track,[0,.5,1,1.5])
assert.equal(aligned.notes[0].start,.5)
assert.equal(aligned.words[0].start,.5)
assert.equal(aligned.words[0].end,1)
assert(aligned.notes[0].end<=aligned.notes[1].start&&aligned.notes[1].end>aligned.notes[1].start)
assert.equal(track.notes[0].start,.47)
assert.equal(alignToBeats(track,[]),track)
console.log('Harmony and beat alignment passed')
